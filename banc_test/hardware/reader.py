"""Lecteur de cartes à puce PC/SC bi-fente (SESAM-Vitale / CPS)."""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
from typing import Any, Optional
from smartcard.System import readers
try:
    from smartcard.scard import (
        SCARD_S_SUCCESS,
        SCARD_SCOPE_USER,
        SCARD_STATE_PRESENT,
        SCARD_STATE_UNAWARE,
        SCardEstablishContext,
        SCardGetStatusChange,
        SCardReleaseContext,
    )
    _HAS_SCARD = True
except Exception:
    _HAS_SCARD = False


@dataclass(frozen=True)
class CardState:
    """État instantané d'une fente de lecteur PC/SC."""

    readable: bool
    atr: str = ""


NO_READER_HINT = (
    "Aucun lecteur n'est détecté : vérifiez le branchement USB du lecteur (débranchez puis rebranchez-le, "
    "essayez un autre port USB ou un autre câble, sans hub), attendez quelques secondes puis relancez."
)


def other_reader_hint(slot: int) -> str:
    """Quand des lecteurs sont détectés mais qu'aucun ne correspond à la fente demandée."""
    return (
        f"Des lecteurs sont détectés mais aucun ne correspond à la fente {slot} : vérifiez que c'est le bon lecteur "
        f"(la variable BANC_CV_READER_SLOT_{slot} permet d'imposer le nom exact du lecteur de cette fente)."
    )


class ReaderNotFoundError(RuntimeError):
    """Levée lorsque la fente PC/SC demandée n'est pas détectée sur le poste."""


class ReaderStatusError(RuntimeError):
    """Levée lorsque PC/SC ne permet pas de déterminer la présence de la carte (lecture non fiable)."""


def list_all_readers() -> list[Any]:
    """Retourne la liste des objets lecteurs PC/SC connectés."""
    return list(readers())


def read_pcsc_reader(pcsc_reader: Any) -> CardState:
    """Interroge un lecteur PC/SC et retourne `(readable, atr_hex)`."""
    try:
        conn = pcsc_reader.createConnection()
        conn.connect()
        atr = " ".join(f"{b:02X}" for b in conn.getATR())
        conn.disconnect()
        return CardState(readable=True, atr=atr)
    except Exception:
        return CardState(readable=False, atr="")


class SmartCardReader:
    """Encapsule une fente spécifique d'un lecteur bi-fente PC/SC."""

    def __init__(self, slot: int = 1, reader_prefix: Optional[str] = None) -> None:
        self.slot = slot
        slot_override = os.environ.get(f"BANC_CV_READER_SLOT_{slot}", "").strip()
        env_prefix = os.environ.get("BANC_CV_READER_PREFIX", "").strip()
        if slot_override:
            self.target_name = slot_override
            self._explicit_filter = True
        elif reader_prefix is not None or env_prefix:
            prefix = reader_prefix if reader_prefix is not None else env_prefix
            self.target_name = f"{prefix}({slot})"
            self._explicit_filter = True
        else:
            self.target_name = f"({slot})"
            self._explicit_filter = False
        self._reader: Optional[Any] = None

    def resolve(self, *, allow_positional_fallback: bool = True) -> Any:
        """Résout la fente PC/SC.

        `allow_positional_fallback=False` désactive le repli par position dans l'énumération
        (étape 3) : utilisé par `banc-cv sync`, qui écrit un état persistant dans l'UNO et ne doit
        jamais lire une autre fente que celle demandée.
        """
        if self._reader is not None:
            return self._reader
        available = list_all_readers()
        if self._explicit_filter:
            match = next((r for r in available if self.target_name in str(r)), None)
        else:
            # 1. Lecteur bi-fente exposant "(1)" / "(2)" dans son nom PC/SC
            match = next((r for r in available if f"({self.slot})" in str(r)), None)
            # 2. Lecteur Windows exposant un index base 0 en fin de chaîne (ex: "... 0" / "... 1")
            if match is None:
                win_idx = self.slot - 1
                pattern = re.compile(rf"(?:\b|_)0*{win_idx}\s*$")
                match = next((r for r in available if pattern.search(str(r))), None)
            # 3. Repli par position dans l'énumération PC/SC si le nombre de lecteurs couvre la fente
            if match is None and allow_positional_fallback and 1 <= self.slot <= len(available):
                match = available[self.slot - 1]

        if match is None:
            names = [str(r) for r in available]
            hint = NO_READER_HINT if not names else other_reader_hint(self.slot)
            raise ReaderNotFoundError(
                f"Lecteur PC/SC pour la fente {self.slot} ('{self.target_name}') introuvable. Détectés : {names}. {hint}"
            )
        self._reader = match
        return match

    @property
    def name(self) -> str:
        return str(self.resolve())

    def read_state(self) -> CardState:
        """Retourne l'état actuel de la carte dans la fente (`readable`, `atr`)."""
        return read_pcsc_reader(self.resolve())

    def is_card_present(self) -> bool:
        """Vérifie la présence physique via `SCardGetStatusChange` (< 1 ms, sans `SCardConnect`).

        Indispensable pendant un arrachage rapide (`tear`) pour éviter de bloquer le pilote
        PC/SC / CCID avec des tentatives de connexion ATR en plein mouvement mécanique.
        """
        reader_name = self.name
        if not _HAS_SCARD:
            return self.read_state().readable
        hctx = None
        try:
            hres, hctx = SCardEstablishContext(SCARD_SCOPE_USER)
            if hres != SCARD_S_SUCCESS:
                return self.read_state().readable
            hres, states = SCardGetStatusChange(hctx, 0, [(reader_name, SCARD_STATE_UNAWARE)])
            if hres != SCARD_S_SUCCESS or not states:
                return False
            _, event_state, _ = states[0]
            return bool(event_state & SCARD_STATE_PRESENT)
        except Exception:
            return self.read_state().readable
        finally:
            if hctx is not None:
                try:
                    SCardReleaseContext(hctx)
                except Exception:
                    pass

    def is_card_present_strict(self) -> bool:
        """Présence physique via `SCardGetStatusChange`, SANS repli et SANS `SCardConnect`.

        Contrairement à `is_card_present()`, toute impossibilité d'interroger PC/SC (module
        absent, service arrêté, erreur du pilote) lève `ReaderStatusError` au lieu de répondre
        « fente vide » : une réponse fausse ne doit jamais servir à réécrire l'état de l'UNO.
        La fente est résolue sans repli par position (`resolve(allow_positional_fallback=False)`).
        """
        reader_name = str(self.resolve(allow_positional_fallback=False))
        if not _HAS_SCARD:
            raise ReaderStatusError("Module PC/SC (smartcard.scard) indisponible : présence non vérifiable.")
        hctx = None
        try:
            hres, hctx = SCardEstablishContext(SCARD_SCOPE_USER)
            if hres != SCARD_S_SUCCESS:
                raise ReaderStatusError(f"SCardEstablishContext a échoué (code {hres}).")
            hres, states = SCardGetStatusChange(hctx, 0, [(reader_name, SCARD_STATE_UNAWARE)])
            if hres != SCARD_S_SUCCESS or not states:
                raise ReaderStatusError(f"SCardGetStatusChange a échoué pour '{reader_name}' (code {hres}).")
            _, event_state, _ = states[0]
            return bool(event_state & SCARD_STATE_PRESENT)
        finally:
            if hctx is not None:
                try:
                    SCardReleaseContext(hctx)
                except Exception:
                    pass

    def is_readable(self) -> tuple[bool, str]:
        """Tuple `(readable, atr)` pour compatibilité directe."""
        state = self.read_state()
        return state.readable, state.atr
