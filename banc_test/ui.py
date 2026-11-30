"""Utilitaires d'affichage terminal ANSI, animations ASCII et saisie clavier (macOS / Windows / Linux)."""

from __future__ import annotations

import argparse
import os
import select
import sys

if os.name == "nt":
    import msvcrt
else:
    import termios
    import tty

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
BLUE = "\033[34m"
CLEAR_LINE = "\r\033[K"


class PlainArgumentParser(argparse.ArgumentParser):
    """`ArgumentParser` sans couleur : Python >= 3.14 colore l'aide (`-h`) et les erreurs par défaut.

    Les sous-commandes créées par `add_subparsers()` héritent de cette classe. Sur Python < 3.14 le paramètre
    `color` n'existe pas : il n'est passé que lorsqu'il est pris en charge.
    """

    def __init__(self, *args, **kwargs) -> None:
        if sys.version_info >= (3, 14):
            kwargs.setdefault("color", False)
        super().__init__(*args, **kwargs)


def init_console(no_color: bool = False) -> None:
    """Configure l'encodage UTF-8 (Windows) et active/désactive les séquences ANSI."""
    global RESET, BOLD, DIM, CYAN, GREEN, YELLOW, RED, BLUE, CLEAR_LINE

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    use_color = not (no_color or os.environ.get("NO_COLOR"))
    if os.name == "nt" and use_color:
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
            mode = ctypes.c_ulong()
            if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
                kernel32.SetConsoleMode(handle, mode.value | 0x0004)
        except Exception:
            use_color = False

    if not use_color:
        RESET = ""
        BOLD = ""
        DIM = ""
        CYAN = ""
        GREEN = ""
        YELLOW = ""
        RED = ""
        BLUE = ""
        CLEAR_LINE = "\r"
    else:
        RESET = "\033[0m"
        BOLD = "\033[1m"
        DIM = "\033[2m"
        CYAN = "\033[36m"
        GREEN = "\033[32m"
        YELLOW = "\033[33m"
        RED = "\033[31m"
        BLUE = "\033[34m"
        CLEAR_LINE = "\r\033[K"


def print_box_header(title: str, subtitle: str = "") -> None:
    """Affiche un encadré ANSI homogène pour tous les outils du banc."""
    width = max(58, len(title) + 6)
    bar = "─" * width
    padded = f"  {title}".ljust(width)
    print()
    print(f"{CYAN}╭{bar}╮{RESET}")
    print(f"{CYAN}│{RESET}{BOLD}{padded}{RESET}{CYAN}│{RESET}")
    print(f"{CYAN}╰{bar}╯{RESET}")
    if subtitle:
        print(f"  {subtitle}")


def print_mechanical_guide() -> None:
    """Affiche un schéma ASCII compact et la légende des pièces mécaniques du banc."""
    print()
    print(f"  {CYAN}┌─ Repères mécaniques du banc ──────────────────────────────────────┐{RESET}")
    print(f"  {CYAN}│{RESET}                                                                   {CYAN}│{RESET}")
    print(
        f"  {CYAN}│{RESET}  {DIM}[SERVO]{RESET}──{YELLOW}(palonnier){RESET}═══{BOLD}biellette{RESET}═══{GREEN}●{RESET}{BLUE}[CARTE]{RESET}═══►{BLUE}[LECTEUR]{RESET}         {CYAN}│{RESET}"
    )
    print(f"  {CYAN}│{RESET}                │             │      │                             {CYAN}│{RESET}")
    print(
        f"  {CYAN}│{RESET}                │             │      └─ {GREEN}goupille{RESET} : petite broche   {CYAN}│{RESET}"
    )
    print(
        f"  {CYAN}│{RESET}                │             │         qui verrouille la tige     {CYAN}│{RESET}"
    )
    print(
        f"  {CYAN}│{RESET}                │             │         sur la carte               {CYAN}│{RESET}"
    )
    print(
        f"  {CYAN}│{RESET}                │             └─ {BOLD}biellette{RESET} : tige de liaison       {CYAN}│{RESET}"
    )
    print(
        f"  {CYAN}│{RESET}                │                entre le bras et la carte         {CYAN}│{RESET}"
    )
    print(
        f"  {CYAN}│{RESET}                └─ {YELLOW}palonnier{RESET} : bras rotatif fixé sur le moteur     {CYAN}│{RESET}"
    )
    print(f"  {CYAN}│{RESET}                                                                   {CYAN}│{RESET}")
    print(f"  {CYAN}└───────────────────────────────────────────────────────────────────┘{RESET}")


def read_key() -> str:
    """Lit une touche clavier de manière normalisée (LEFT, RIGHT, UP, DOWN, ENTER)."""
    if not sys.stdin.isatty():
        sys.stdin.readline()
        return "ENTER"

    if os.name == "nt":
        while True:
            ch = msvcrt.getwch()  # type: ignore[attr-defined]
            if ch in ("\xe0", "\x00"):
                ext = msvcrt.getwch()  # type: ignore[attr-defined]
                mapping = {"K": "LEFT", "M": "RIGHT", "H": "UP", "P": "DOWN"}
                if ext in mapping:
                    return mapping[ext]
                continue
            if ch in ("+", "="):
                return "RIGHT"
            if ch == "-":
                return "LEFT"
            if ch in (" ", "\r", "\n"):
                return "ENTER"
            if ch == "\x03":
                raise KeyboardInterrupt
    else:
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            while True:
                b = os.read(fd, 1)
                if not b:
                    return "ENTER"
                if b == b"\x03":
                    raise KeyboardInterrupt
                if b in (b" ", b"\r", b"\n"):
                    return "ENTER"
                if b in (b"+", b"="):
                    return "RIGHT"
                if b == b"-":
                    return "LEFT"
                if b == b"\x1b":
                    ready, _, _ = select.select([fd], [], [], 0.05)
                    if not ready:
                        continue
                    nxt = os.read(fd, 1)
                    if nxt in (b"[", b"O"):
                        ready2, _, _ = select.select([fd], [], [], 0.05)
                        if not ready2:
                            continue
                        code = os.read(fd, 1)
                        mapping = {b"D": "LEFT", b"C": "RIGHT", b"A": "UP", b"B": "DOWN"}
                        if code in mapping:
                            return mapping[code]
                    continue
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def wait_for_space_or_enter(prompt: str) -> None:
    """Attend que l'utilisateur appuie sur Espace ou Entrée (compatible macOS, Linux et Windows)."""
    print(prompt, end="", flush=True)
    if not sys.stdin.isatty():
        sys.stdin.readline()
        print()
        return

    if os.name == "nt":
        while True:
            ch = msvcrt.getwch()  # type: ignore[attr-defined]
            if ch in (" ", "\r", "\n"):
                print("\r\n", end="", flush=True)
                return
            if ch == "\x03":
                raise KeyboardInterrupt
    else:
        fd = sys.stdin.fileno()
        old_settings = termios.tcgetattr(fd)
        try:
            tty.setraw(fd)
            while True:
                ch = sys.stdin.read(1)
                if ch in (" ", "\r", "\n"):
                    print("\r\n", end="", flush=True)
                    return
                if ch == "\x03":
                    raise KeyboardInterrupt
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)


def render_live_line(
    phase_label: str,
    angle: int,
    start: int,
    end: int,
    readable: bool,
    spinner_idx: int,
) -> None:
    """Affiche une ligne d'animation ASCII fluide (chevrons directionnels + carte)."""
    spinners = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
    spin = spinners[spinner_idx % len(spinners)]

    span = max(abs(end - start), 1)
    ratio = min(abs(angle - start) / span, 1.0)
    if phase_label.startswith("Retrait"):
        gap = int(round(ratio * 6))
    else:
        gap = int(round((1.0 - ratio) * 6))

    track = "═" * gap + " " * (6 - gap)
    if readable:
        status = f"{GREEN}{BOLD}● LISIBLE    {RESET}"
        card_art = f"{BLUE}[LECTEUR]{RESET}{DIM}{track[:gap]}{RESET}{GREEN}[CARTE]{RESET}{' ' * (6 - gap)}"
    else:
        status = f"{YELLOW}{BOLD}○ NON LISIBLE{RESET}"
        card_art = f"{BLUE}[LECTEUR]{RESET}{DIM}{track[:gap]}{RESET}{YELLOW}[CARTE]{RESET}{' ' * (6 - gap)}"

    flow_w = 10
    pos = spinner_idx % flow_w
    if phase_label.startswith("Retrait"):
        chars = ["·"] * flow_w
        for k in range(3):
            chars[(pos + k) % flow_w] = "›"
        chars[(pos + 2) % flow_w] = "»"
        flow = f"{YELLOW}{''.join(chars)}{RESET}"
    else:
        chars = ["·"] * flow_w
        rev_pos = (flow_w - 1) - pos
        for k in range(3):
            chars[(rev_pos - k) % flow_w] = "‹"
        chars[(rev_pos - 2) % flow_w] = "«"
        flow = f"{GREEN}{''.join(chars)}{RESET}"

    print(
        f"{CLEAR_LINE}  {CYAN}{spin}{RESET} {BOLD}{phase_label:<14}{RESET} │ {flow} {BOLD}{angle:3d}°{RESET} │ {card_art} │ {status}",
        end="",
        flush=True,
    )
