# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""L'aspetto del terminale: colori ANSI, riquadri e un'attesa animata. Solo la libreria standard.

Con NO_COLOR impostato, o se l'uscita non è un terminale, niente colori né animazioni.
"""
from __future__ import annotations

import os
import shutil
import sys
import threading
import time
import unicodedata

COLORI = (sys.stdout.isatty() or bool(os.environ.get("FORCE_COLOR"))) and not os.environ.get("NO_COLOR")
if COLORI and os.name == "nt":
    os.system("")                      # accende le sequenze ANSI nella console di Windows

# Tavolozza (256 colori): tenue e calda, Janice in lavanda, chi scrive in sabbia.
LAVANDA, SABBIA, SALVIA, CORALLO, GRIGIO, SCURO = 147, 223, 108, 210, 245, 239


def c(testo, colore=None, grassetto=False, tenue=False, corsivo=False) -> str:
    if not COLORI:
        return testo
    s = ""
    if grassetto:
        s += "\033[1m"
    if tenue:
        s += "\033[2m"
    if corsivo:
        s += "\033[3m"
    if colore is not None:
        s += f"\033[38;5;{colore}m"
    return f"{s}{testo}\033[0m"


def larghezza() -> int:
    return max(40, min(shutil.get_terminal_size((80, 20)).columns, 92))


def _lungo(t: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in t)


def riquadro(righe: list[str], colore=SCURO, titolo: str = "") -> str:
    """Un riquadro con angoli arrotondati. Le righe possono contenere colori: la misura usa il testo semplice."""
    import re
    w = larghezza() - 2
    via = lambda t: re.sub(r"\033\[[0-9;]*m", "", t)
    alto = "╭─" + (f" {titolo} " if titolo else "") + "─" * (w - 2 - (_lungo(titolo) + 2 if titolo else 0)) + "╮"
    out = [c(alto, colore)]
    for r in righe:
        out.append(c("│ ", colore) + r + " " * max(0, w - 3 - _lungo(via(r))) + c(" │", colore))
    out.append(c("╰" + "─" * (w - 1) + "╯", colore))
    return "\n".join(out)


def a_capo(testo: str, rientro: int) -> list[str]:
    """Spezza il testo sulla larghezza del terminale, con il rientro sulle righe dopo la prima."""
    w = larghezza() - rientro - 1
    righe, riga = [], ""
    for parola in testo.split():
        if riga and _lungo(riga) + 1 + _lungo(parola) > w:
            righe.append(riga)
            riga = parola
        else:
            riga = f"{riga} {parola}" if riga else parola
    return righe + ([riga] if riga else [])


class Attesa:
    """Puntini che respirano mentre Janice pensa. Si ferma da sola alla prima parola."""

    FASI = ["·  ", "·· ", "···", " ··", "  ·", "   "]

    def __init__(self, etichetta="sta pensando"):
        self.etichetta = etichetta
        self._via = threading.Event()
        self._t = None

    def __enter__(self):
        if COLORI:
            self._t = threading.Thread(target=self._gira, daemon=True)
            self._t.start()
        return self

    def _gira(self):
        i = 0
        while not self._via.wait(0.12):
            sys.stdout.write("\r" + c("  Janice ", LAVANDA, grassetto=True) + c(f"{self.etichetta} {self.FASI[i % len(self.FASI)]}", GRIGIO, corsivo=True))
            sys.stdout.flush()
            i += 1

    def ferma(self):
        if self._t and not self._via.is_set():
            self._via.set()
            self._t.join()
            sys.stdout.write("\r\033[2K")
            sys.stdout.flush()

    def __exit__(self, *_):
        self.ferma()


def scrivi_piano(testo: str, colore, ritardo=0.008):
    """Scrive il testo un carattere alla volta, appena appena: dà l'idea della voce senza rallentare."""
    if not COLORI:
        sys.stdout.write(testo)
        return
    sys.stdout.write(f"\033[38;5;{colore}m")
    for ch in testo:
        sys.stdout.write(ch)
        sys.stdout.flush()
        time.sleep(ritardo)
    sys.stdout.write("\033[0m")
    sys.stdout.flush()
