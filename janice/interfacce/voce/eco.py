# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Cancellazione dell'eco: toglie dal microfono la voce di Janice che esce dalle casse.

Lo script sa esattamente cosa sta suonando (il «riferimento»). Un filtro adattivo impara come
quel suono arriva al microfono (ritardo, stanza, casse) e lo sottrae. Ciò che resta è la voce di
chi parla. È un filtro NLMS a blocchi nel dominio della frequenza (PBFDAF), scritto da zero.

Blocchi da 512 campioni a 16 kHz (32 ms). Con 16 partizioni copre 512 ms di ritardo più riverbero.
"""
from __future__ import annotations

import numpy as np


class Eco:
    def __init__(self, n=512, partizioni=16, passo=0.4):
        self.n, self.p, self.mu = n, partizioni, passo
        self.W = np.zeros((partizioni, n + 1), np.complex128)      # il filtro: come il suono arriva al microfono
        self.X = np.zeros((partizioni, n + 1), np.complex128)      # spettri degli ultimi blocchi di riferimento
        self.prec = np.zeros(n)                                     # blocco di riferimento precedente
        self.potenza = np.full(n + 1, 1e-6)                         # potenza media del riferimento per frequenza
        self.ultimo_ritorno = 0.0                                   # quanta eco è stata stimata nell'ultimo blocco
        self.finestra = np.hanning(n)
        self.Y = np.zeros(n // 2 + 1, np.complex128)
        self.E = np.zeros(n // 2 + 1, np.complex128)
        self.guadagno = np.ones(n // 2 + 1)

    def azzera(self):
        self.__init__(self.n, self.p, self.mu)

    def __call__(self, mic: np.ndarray, rif: np.ndarray) -> np.ndarray:
        """mic e rif: blocchi da n campioni, allineati nel tempo. Restituisce il microfono senza eco."""
        n = self.n
        x = np.concatenate([self.prec, rif.astype(np.float64)])
        self.prec = rif.astype(np.float64)
        Xb = np.fft.rfft(x)
        self.X = np.roll(self.X, 1, axis=0)
        self.X[0] = Xb
        y = np.fft.irfft((self.W * self.X).sum(axis=0))[n:]       # eco stimata
        e = mic.astype(np.float64) - y
        energia_rif = float(np.dot(rif, rif))
        self.ultimo_ritorno = float(np.dot(y, y))
        if energia_rif > 1e-6 * n:                                  # impara solo quando Janice suona davvero
            self.potenza = 0.9 * self.potenza + 0.1 * (np.abs(Xb) ** 2)
            E = np.fft.rfft(np.concatenate([np.zeros(n), e]))
            norm = self.mu / (self.potenza * self.p + 1e-3)
            for k in range(self.p):
                g = np.fft.irfft(np.conj(self.X[k]) * E * norm)
                g[n:] = 0                                           # vincolo: filtro causale, lungo n
                self.W[k] += np.fft.rfft(g)
        # Spettri per il post-filtro: quanta eco resta, frequenza per frequenza.
        self.Y = np.fft.rfft(y * self.finestra)
        self.E = np.fft.rfft(e * self.finestra)
        return e.astype(np.float32)

    def senza_residuo(self, e: np.ndarray, quanto=3.0) -> np.ndarray:
        """Post-filtro: il filtro lineare toglie circa 10 dB, il resto dell'eco si abbassa dove l'eco stimata
        è forte rispetto a ciò che resta. Serve per decidere se qualcuno parla, non per trascrivere."""
        g = 1 - quanto * (np.abs(self.Y) ** 2) / (np.abs(self.E) ** 2 + 1e-9)
        g = np.clip(g, 0.05, 1.0)
        self.guadagno = 0.6 * self.guadagno + 0.4 * g
        return np.fft.irfft(np.fft.rfft(e) * self.guadagno, n=self.n).astype(np.float32)
