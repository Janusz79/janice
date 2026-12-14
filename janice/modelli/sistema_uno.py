# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""System One: «questa frase è rivolta a Janice?» senza modello linguistico, sul processore.

Un System One non LLM, che risponde sul processore in frazioni di secondo. Come funziona:
  1. multilingual-e5-small (lo stesso modello di significati della memoria, MIT) trasforma la frase in un vettore;
  2. una regressione logistica, allenata sulle frasi di esempi_rivolta.json, dà la probabilità che sia rivolta a Janice;
  3. se è sicura decide lei; se è incerta lascia il giudizio a Gemma (System Two).
Niente rete, niente GPU, nulla scritto su disco.
"""
from __future__ import annotations

import json
import os
import sys

import numpy as np

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(QUI, "..", "memoria"))

SICURO_SI, SICURO_NO = 0.75, 0.25        # in mezzo: incerto, decide Gemma


def _allena(X, y, giri=800, passo=0.5, l2=1e-3):
    """Regressione logistica con discesa del gradiente: niente librerie in più."""
    w, b = np.zeros(X.shape[1], np.float32), 0.0
    for _ in range(giri):
        p = 1 / (1 + np.exp(-(X @ w + b)))
        g = p - y
        w -= passo * (X.T @ g / len(y) + l2 * w)
        b -= passo * g.mean()
    return w, b


class Rivolta:
    def __init__(self, esempi=None, significati=None):
        if esempi is None:      # quelle della casa (frasi vere, private), se ci sono; se no quelle d'esempio del codice
            from .. import casa
            esempi = os.path.join(casa.CASA, "esempi_rivolta.json")
            if not os.path.exists(esempi):
                esempi = os.path.join(QUI, "esempi_rivolta.json")
        if significati is None:
            from ..memoria.memoria import modello_condiviso
            significati = modello_condiviso()
        self.sig = significati
        with open(esempi, encoding="utf-8") as f:
            d = json.load(f)
        self.allena(d["si"], d["no"])

    def allena(self, si, no):
        X = self.sig(si + no, domanda=True) * 10        # vettori normalizzati: si allargano per allenare più in fretta
        y = np.array([1.0] * len(si) + [0.0] * len(no), np.float32)
        self.w, self.b = _allena(X, y)

    def probabilita(self, frase: str) -> float:
        x = self.sig([frase], domanda=True)[0] * 10
        return float(1 / (1 + np.exp(-(x @ self.w + self.b))))

    def giudica(self, frase: str) -> str:
        """«si», «no» oppure «incerto» (allora decide Gemma)."""
        p = self.probabilita(frase)
        return "si" if p >= SICURO_SI else "no" if p <= SICURO_NO else "incerto"


# ---------------------------------------------------------------- quanto di una conversazione è finito nei ricordi
# Il System One giudica se una conversazione
# contiene più di quello che se ne è ricavato, e in quel caso la mette da parte per rileggerla di notte con calma.
# Tarato su una conversazione vera: le parti finite nei fatti stanno sopra 0,84 di somiglianza,
# quelle rimaste fuori intorno a 0,80.
COPERTA = 0.835          # somiglianza minima con un fatto perché un pezzo di frase sia «ricordato»
PAROLE_SCOPERTE = 60     # da queste parole rimaste fuori in su, la conversazione va riletta


def scoperte(frasi: list[str], fatti: list[str], significati) -> int:
    """Quante parole delle frasi di chi parla non somigliano a nessun fatto ricavato. Le frasi corte (meno di 8
    parole: saluti, sì, comandi) non contano; quelle lunghe si giudicano a pezzi di 25 parole."""
    pezzi = []
    for f in frasi:
        p = f.split()
        if len(p) >= 8:
            pezzi += [" ".join(p[i:i + 25]) for i in range(0, len(p), 25)]
    if not pezzi:
        return 0
    if not fatti:
        return sum(len(p.split()) for p in pezzi)
    somiglianza = (significati(pezzi, domanda=True) @ significati(fatti, domanda=True).T).max(1)
    return sum(len(p.split()) for p, s in zip(pezzi, somiglianza) if s < COPERTA)
