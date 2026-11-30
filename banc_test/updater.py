"""Vérification de nouvelle version de `banc-cv` (signalement uniquement, aucun téléchargement de binaire).

Politique réseau :

- Aucune requête n'est émise sans commande explicite (`banc-cv update --check`) ni rappel passif
  (voir `maybe_notify_update`, soumis à des conditions strictes).
- Le mode automate (`--machine` / `BANC_CV_MACHINE`) ne fait JAMAIS de réseau.
- Ce module ne télécharge, n'extrait ni n'exécute aucun binaire : il signale seulement qu'une
  version plus récente existe et indique où la récupérer.
- `calibration.json` n'est jamais lu ni modifié ; le cache du rappel vit dans `update_check.json`.

Vérifications effectuées sur la requête :

1. HTTPS uniquement, hôte exactement `api.github.com` (pas d'identifiants dans l'URL, port 443 seul).
2. Aucune redirection suivie (l'API `releases/latest` n'en a pas besoin) : toute redirection est une erreur.
3. Timeout court (10 s pour la commande explicite, 2 s pour le rappel passif).
4. Taille de la réponse JSON plafonnée (`MAX_RESPONSE_BYTES`).
5. Réponse validée : objet JSON avec un `tag_name` de forme `vX.Y.Z` ; pré-releases et brouillons ignorés.
6. L'URL des notes de version n'est affichée que si elle pointe vers `https://github.com/<dépôt>/releases/...`
   (sinon repli sur la page des releases du dépôt).
7. Aucun appel de sous-processus, aucun `shell=True`, aucune dépendance hors bibliothèque standard.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import ssl
import sys
import time
from typing import Any, Callable, Optional, TextIO
import urllib.error
import urllib.parse
import urllib.request

from banc_test import __version__
from banc_test.config import default_user_config_dir

REPO_SLUG = "thomasgiroire/BancDeTestCV"
API_HOST = "api.github.com"
LATEST_RELEASE_API_URL = f"https://{API_HOST}/repos/{REPO_SLUG}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{REPO_SLUG}/releases/latest"
MAX_RESPONSE_BYTES = 1024 * 1024  # 1 Mio : bien au-delà d'une réponse `releases/latest` normale
EXPLICIT_TIMEOUT_S = 10.0
PASSIVE_TIMEOUT_S = 2.0
PASSIVE_INTERVAL_S = 24 * 3600
PASSIVE_RETRY_AFTER_ERROR_S = 3600
CACHE_FILENAME = "update_check.json"

_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class UpdateCheckError(Exception):
    """Erreur lisible (réseau, réponse invalide, URL refusée) lors de la vérification de version."""


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------


def parse_version(text: str) -> tuple[int, int, int]:
    """Convertit `v1.2.3` / `1.2.3` en tuple comparable ; lève `ValueError` sinon (pré-releases comprises)."""
    match = _VERSION_RE.match(str(text).strip())
    if not match:
        raise ValueError(f"Version non reconnue : {text!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_newer(candidate: str, current: str) -> bool:
    """Vrai si `candidate` est strictement plus récente que `current` (comparaison numérique)."""
    return parse_version(candidate) > parse_version(current)


# ---------------------------------------------------------------------------
# Réseau (stdlib uniquement)
# ---------------------------------------------------------------------------


def validate_api_url(url: str) -> str:
    """Refuse toute URL autre que HTTPS vers `api.github.com`."""
    parts = urllib.parse.urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname != API_HOST
        or parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 443)
    ):
        raise UpdateCheckError(f"URL refusée (HTTPS vers {API_HOST} uniquement) : {url}")
    return url


# Magasins de certificats racines du système, utilisés seulement si celui du Python embarqué est vide.
_FALLBACK_CA_FILES: dict[str, tuple[str, ...]] = {
    "darwin": ("/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem"),
}
CA_BUNDLE_ENV = "BANC_CV_CA_BUNDLE"


def _loaded_ca_count(ctx: Any) -> int:
    try:
        return int(ctx.cert_store_stats().get("x509_ca", 0))
    except Exception:
        return 0


def build_ssl_context(
    *,
    platform: Optional[str] = None,
    create: Callable[[], Any] = ssl.create_default_context,
    isfile: Callable[[str], bool] = os.path.isfile,
    environ: Optional[dict[str, str]] = None,
) -> Any:
    """Contexte TLS strict (certificat ET nom d'hôte vérifiés) avec repli sur le magasin système.

    Le Python embarqué dans le binaire autonome (PyInstaller) n'a souvent AUCUN certificat racine :
    sans repli, `update --check` échoue en `CERTIFICATE_VERIFY_FAILED`. Si le magasin par défaut est vide,
    on charge le bundle système de la plateforme (macOS : `/etc/ssl/cert.pem` ; Windows : déjà fourni par
    `create_default_context`). `BANC_CV_CA_BUNDLE` ajoute un fichier PEM (autorité d'entreprise, proxy TLS).
    Le repli ne désactive jamais la vérification.
    """
    env = environ if environ is not None else os.environ
    ctx = create()
    custom = str(env.get(CA_BUNDLE_ENV, "")).strip()
    if custom:
        if not isfile(custom):
            raise UpdateCheckError(f"{CA_BUNDLE_ENV} pointe vers un fichier introuvable : {custom}")
        ctx.load_verify_locations(cafile=custom)
        return ctx
    if _loaded_ca_count(ctx) == 0:
        for path in _FALLBACK_CA_FILES.get(platform or sys.platform, ()):
            if isfile(path):
                ctx.load_verify_locations(cafile=path)
                break
    return ctx


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise UpdateCheckError(f"Redirection refusée vers {newurl}")


def http_get_json_bytes(url: str, timeout: float) -> bytes:
    """GET HTTPS borné en temps et en taille. Retourne le corps brut (au plus `MAX_RESPONSE_BYTES`)."""
    validate_api_url(url)
    try:
        ssl_context = build_ssl_context()
    except UpdateCheckError:
        raise
    except (ssl.SSLError, OSError) as exc:
        raise UpdateCheckError(f"Impossible de charger les certificats TLS ({exc}).") from exc
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=ssl_context))
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"banc-cv/{__version__}",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with opener.open(request, timeout=timeout) as resp:
            declared = resp.headers.get("Content-Length")
            if declared and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise UpdateCheckError("Réponse GitHub trop volumineuse.")
            body = resp.read(MAX_RESPONSE_BYTES + 1)
    except UpdateCheckError:
        raise
    except urllib.error.HTTPError as exc:
        raise UpdateCheckError(f"GitHub a répondu HTTP {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        hint = ""
        if "CERTIFICATE_VERIFY_FAILED" in str(reason):
            hint = f" Indiquez un fichier PEM de certificats racines avec {CA_BUNDLE_ENV} (ou SSL_CERT_FILE)."
        raise UpdateCheckError(f"Impossible de joindre GitHub ({reason}).{hint}") from exc
    if len(body) > MAX_RESPONSE_BYTES:
        raise UpdateCheckError("Réponse GitHub trop volumineuse.")
    return body


Fetcher = Callable[[str, float], bytes]


def detect_install_method(
    *,
    frozen: Optional[bool] = None,
    prefix: Optional[str] = None,
) -> str:
    """Comment `banc-cv` est installé : `binary` (binaire autonome), `pipx` ou `pip` (venv, sources, pip)."""
    if frozen if frozen is not None else bool(getattr(sys, "frozen", False)):
        return "binary"
    root = Path(prefix if prefix is not None else sys.prefix)
    # Signe fiable : chaque environnement géré par pipx contient `pipx_metadata.json` à sa racine, quel que
    # soit PIPX_HOME. Repli sur le chemin (`.../pipx/venvs/...`) si le fichier n'est pas lisible.
    if (root / "pipx_metadata.json").is_file() or ("pipx" in root.parts and "venvs" in root.parts):
        return "pipx"
    return "pip"


def upgrade_command(method: str, latest_version: str) -> Optional[str]:
    """Commande de mise à jour adaptée au mode d'installation (None pour le binaire : téléchargement manuel)."""
    spec = f"git+https://github.com/{REPO_SLUG}@v{latest_version}"
    if method == "pipx":
        return f'pipx install --force "{spec}"'
    if method == "pip":
        return f'python -m pip install --upgrade "{spec}"'
    return None


@dataclass
class UpdateStatus:
    """Résultat d'une vérification de version."""

    current_version: str
    latest_version: str
    update_available: bool
    release_url: str
    install_method: str = field(default_factory=detect_install_method)

    @property
    def upgrade_command(self) -> Optional[str]:
        """Commande à lancer pour mettre à jour (None si à jour, ou binaire : téléchargement manuel)."""
        if not self.update_available:
            return None
        return upgrade_command(self.install_method, self.latest_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": True,
            "action": "update_check",
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "update_available": self.update_available,
            "release_url": self.release_url,
            "install_method": self.install_method,
            "upgrade_command": self.upgrade_command,
        }


def _safe_release_url(candidate: Any) -> str:
    if isinstance(candidate, str):
        parts = urllib.parse.urlsplit(candidate)
        if (
            parts.scheme == "https"
            and parts.hostname == "github.com"
            and parts.username is None
            and parts.port in (None, 443)
            and parts.path.lower().startswith(f"/{REPO_SLUG.lower()}/releases")
        ):
            return candidate
    return RELEASES_PAGE_URL


def check_latest_version(
    *,
    current_version: str = __version__,
    timeout: float = EXPLICIT_TIMEOUT_S,
    fetch: Optional[Fetcher] = None,
) -> UpdateStatus:
    """Interroge GitHub et compare à `current_version`. Lève `UpdateCheckError` en cas d'échec."""
    getter = fetch or http_get_json_bytes
    raw = getter(LATEST_RELEASE_API_URL, timeout)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, AttributeError) as exc:
        raise UpdateCheckError("Réponse GitHub invalide (JSON illisible).") from exc
    if not isinstance(data, dict):
        raise UpdateCheckError("Réponse GitHub invalide (objet JSON attendu).")

    tag = data.get("tag_name")
    if not isinstance(tag, str):
        raise UpdateCheckError("Réponse GitHub invalide (`tag_name` absent).")

    release_url = _safe_release_url(data.get("html_url"))
    try:
        latest = parse_version(tag)
    except ValueError:
        if data.get("prerelease") or data.get("draft") or re.match(r"^v?\d+\.\d+\.\d+-", tag.strip()):
            # Pré-release / brouillon : ignoré, on considère le poste à jour.
            return UpdateStatus(current_version, current_version, False, RELEASES_PAGE_URL)
        raise UpdateCheckError(f"Réponse GitHub invalide (tag non reconnu : {tag!r}).")

    if data.get("prerelease") or data.get("draft"):
        return UpdateStatus(current_version, current_version, False, RELEASES_PAGE_URL)

    try:
        current = parse_version(current_version)
    except ValueError as exc:
        raise UpdateCheckError(f"Version locale non reconnue : {current_version!r}.") from exc

    latest_text = ".".join(str(n) for n in latest)
    return UpdateStatus(current_version, latest_text, latest > current, release_url)


# ---------------------------------------------------------------------------
# Rappel passif
# ---------------------------------------------------------------------------


def _flag(env: dict[str, str], name: str) -> bool:
    return env.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def passive_check_allowed(
    *,
    machine_mode: bool,
    as_json: bool,
    is_tty: bool,
    env: Optional[dict[str, str]] = None,
) -> bool:
    """Conditions du rappel passif : terminal interactif, pas d'automate, pas de désactivation explicite."""
    environ = env if env is not None else os.environ
    if machine_mode or as_json or not is_tty:
        return False
    if _flag(environ, "BANC_CV_MACHINE") or _flag(environ, "BANC_CV_NO_UPDATE_CHECK"):
        return False
    return True


def _read_cache(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_cache(path: Path, payload: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def format_notice(status: UpdateStatus) -> str:
    line = (
        f"Nouvelle version {status.latest_version} disponible (vous avez {status.current_version}) : "
        f"{RELEASES_PAGE_URL}"
    )
    command = status.upgrade_command
    return f"{line}\n  Mise à jour : {command}" if command else line


def maybe_notify_update(
    *,
    machine_mode: bool,
    as_json: bool,
    is_tty: Optional[bool] = None,
    env: Optional[dict[str, str]] = None,
    config_dir: Optional[Path] = None,
    now: Optional[float] = None,
    current_version: str = __version__,
    fetch: Optional[Fetcher] = None,
    stream: Optional[TextIO] = None,
) -> bool:
    """Affiche une ligne discrète tant qu'une version plus récente existe (à chaque commande interactive).

    La version la plus récente connue est mémorisée dans `update_check.json` : le rappel s'affiche donc
    à chaque commande, sans réseau. Le réseau n'est interrogé qu'au plus toutes les 24 h (1 h après un
    échec, pour ne pas ralentir chaque commande hors-ligne). À appeler APRÈS la commande demandée.
    N'échoue jamais : toute erreur est avalée. Retourne True si une ligne a été affichée.
    """
    try:
        tty = sys.stdout.isatty() if is_tty is None else is_tty
        if not passive_check_allowed(machine_mode=machine_mode, as_json=as_json, is_tty=tty, env=env):
            return False

        cache_path = (config_dir or default_user_config_dir(env=env)) / CACHE_FILENAME
        current_time = time.time() if now is None else now
        cache = _read_cache(cache_path)
        last = cache.get("last_check")
        age = current_time - last if isinstance(last, (int, float)) else None
        interval = PASSIVE_RETRY_AFTER_ERROR_S if cache.get("error") else PASSIVE_INTERVAL_S
        stale = age is None or age < 0 or age >= interval

        known = cache.get("latest_version")
        release_url = cache.get("release_url") if isinstance(cache.get("release_url"), str) else RELEASES_PAGE_URL
        status: Optional[UpdateStatus] = None
        if stale:
            entry: dict[str, Any] = {"last_check": current_time}
            try:
                status = check_latest_version(current_version=current_version, timeout=PASSIVE_TIMEOUT_S, fetch=fetch)
                entry["latest_version"] = status.latest_version
                entry["update_available"] = status.update_available
                entry["release_url"] = status.release_url
            except Exception:
                entry["error"] = True
                if isinstance(known, str):
                    entry["latest_version"] = known  # un échec réseau n'efface pas la version déjà connue
                    if isinstance(cache.get("release_url"), str):
                        entry["release_url"] = cache["release_url"]
            _write_cache(cache_path, entry)
        if status is None and isinstance(known, str) and is_newer(known, current_version):
            status = UpdateStatus(current_version, known, True, _safe_release_url(release_url))
        elif status is None and stale:
            return False

        if status is not None and status.update_available:
            print(format_notice(status), file=stream or sys.stderr)
            return True
    except Exception:
        return False
    return False
