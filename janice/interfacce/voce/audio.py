# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Microfono e casse nello stesso flusso, con la cancellazione dell'eco.

Janice deve sentire chi parla e non se stessa. Per questo la voce non suona più da un processo a
parte: suona da qui, nello stesso flusso del microfono. Così lo script sa esattamente cosa è uscito
dalle casse e quando, e può toglierlo da ciò che entra nel microfono (eco.py).

Il flusso gira a 48 kHz (lo accettano sia il microfono sia le casse); ciò che entra viene portato
a 16 kHz per il rilevatore e la trascrizione.
"""
from __future__ import annotations

import collections
import queue
import threading
import time

import numpy as np

from .eco import Eco

FREQ_FLUSSO = 48000
FREQ = 16000
BLOCCO = 512                    # 32 ms a 16 kHz
BLOCCO_FLUSSO = BLOCCO * 3      # gli stessi 32 ms a 48 kHz
RITARDO_INIZIALE = 0.36
# Prima di far partire una frase si aspetta di avere 0,6 s di voce pronta; se a metà frase la voce finisce
# (il processore genera più lento di quanto si parla) ci si ferma su un silenzio e si riparte con altri 0,6 s,
# invece di suonare pezzi spezzati, che si sentono come un balbettio.
import os  # noqa: E402
PRERIEMPI = float(os.environ.get("JANICE_PRERIEMPI", "0.6"))         # misurato il 12/12/2026 con il driver MME: casse → microfono 364 ms


def giu(a: np.ndarray) -> np.ndarray:
    """48 → 16 kHz: media di tre campioni (semplice, uguale per microfono e riferimento)."""
    return a[: len(a) // 3 * 3].reshape(-1, 3).mean(axis=1).astype(np.float32)


def su(a: np.ndarray, da: int) -> np.ndarray:
    """Da `da` Hz a 48 kHz, interpolazione lineare."""
    n = int(round(len(a) * FREQ_FLUSSO / da))
    return np.interp(np.arange(n) * da / FREQ_FLUSSO, np.arange(len(a)), a).astype(np.float32)


def segnale(volume=0.12) -> np.ndarray:
    """Due note brevi e morbide (do-mi), 0,25 s, a 48 kHz: Janice ascolta."""
    t = np.arange(int(FREQ_FLUSSO * 0.12)) / FREQ_FLUSSO
    inv = np.sin(np.pi * t / t[-1]) ** 2
    nota = lambda f: (volume * np.sin(2 * np.pi * f * t) * inv).astype(np.float32)
    return np.concatenate([nota(523.25), nota(659.25)])


class Audio:
    def __init__(self, ingresso=None, uscita=None):
        import sounddevice as sd
        self.coda: queue.Queue = queue.Queue()          # (ora, blocco 16 kHz pulito)
        self.da_suonare: collections.deque = collections.deque()
        self.lock = threading.Lock()
        self.ultimo_suono = 0.0                          # quando è uscito l'ultimo campione non muto
        self.aspetta_suono = False                       # cronometro: segna quando la voce esce davvero dalle casse
        self.t_suono: float | None = None
        self.ritardo = RITARDO_INIZIALE
        self.eco = Eco(partizioni=8, passo=0.8)
        self.rif_storia = np.zeros(int(FREQ * 1.0), np.float32)   # ultimo secondo di riferimento a 16 kHz
        self.misura = None                               # registrazione per misurare il ritardo
        self.guadagno_eco = 0.3                          # quanta voce delle casse arriva al microfono (si adatta)
        self.rapporto = 0.0
        self.in_frase = False                            # la voce sta ancora generando la frase in corso
        self.trattieni = False                           # si aspetta di avere abbastanza voce pronta
        self.pezzi_frase = 0                             # pezzi della frase in corso già arrivati
        self.dove: list = []                             # a che secondo della frase è rimasta senza voce
        self.suonato_frase = 0.0
        self.vuoti = 0                                   # quante volte la voce è rimasta senza audio a metà frase
        self.intoppi = 0                                 # quante volte la scheda audio non è stata servita in tempo
        self.flusso = sd.Stream(samplerate=FREQ_FLUSSO, blocksize=BLOCCO_FLUSSO, channels=(1, 1), dtype="float32",
                                device=(ingresso, uscita), callback=self._giro)
        dev = sd.query_devices(ingresso if ingresso is not None else sd.default.device[0])
        self.nome = dev["name"]

    # ---------------------------------------------------------------- flusso

    def _giro(self, indata, outdata, frames, tempo, stato):
        out = np.zeros(frames, np.float32)
        if stato and stato.output_underflow:
            self.intoppi += 1
        with self.lock:
            i = 0
            while i < frames:
                if self.trattieni:
                    pronto = sum(len(x) for x in self.da_suonare if x is not None) / FREQ_FLUSSO
                    if pronto >= PRERIEMPI or not self.in_frase:
                        self.trattieni = False
                    else:
                        break                                # silenzio: si aspetta altra voce
                if not self.da_suonare:
                    if self.in_frase and self.pezzi_frase:
                        self.vuoti += 1                      # finita la voce pronta a metà frase
                        self.dove.append(round(self.suonato_frase, 2))
                        self.trattieni = True
                    break
                pezzo = self.da_suonare[0]
                if pezzo is None:                            # inizio di una frase nuova: prima si riempie
                    self.suonato_frase = 0.0
                    self.da_suonare.popleft()
                    self.trattieni = True
                    continue
                k = min(frames - i, len(pezzo))
                out[i:i + k] = pezzo[:k]
                self.suonato_frase += k / FREQ_FLUSSO
                if k == len(pezzo):
                    self.da_suonare.popleft()
                else:
                    self.da_suonare[0] = pezzo[k:]
                i += k
        outdata[:, 0] = out
        if np.abs(out).max() > 1e-4:
            self.ultimo_suono = time.time()
            if self.aspetta_suono:
                self.aspetta_suono, self.t_suono = False, self.ultimo_suono
        self.coda_grezza.put((time.time(), indata[:, 0].copy(), out))

    def avvia(self):
        self.coda_grezza: queue.Queue = queue.Queue()
        threading.Thread(target=self._pulisci, daemon=True).start()
        self.flusso.start()

    def ferma(self):
        self.flusso.stop()
        self.flusso.close()

    def _pulisci(self):
        """Porta tutto a 16 kHz, allinea il riferimento al ritardo misurato, toglie l'eco."""
        while True:
            t, mic, out = self.coda_grezza.get()
            m, r = giu(mic), giu(out)
            if self.misura is not None:
                self.misura[0].append(m)
                self.misura[1].append(r)
            self.rif_storia = np.concatenate([self.rif_storia[len(r):], r])
            d = int(self.ritardo * FREQ)
            # il riferimento arriva al microfono con un po' di riverbero: si guarda una finestra di 300 ms
            rif = self.rif_storia[len(self.rif_storia) - d - BLOCCO: len(self.rif_storia) - d]
            largo = self.rif_storia[len(self.rif_storia) - d - BLOCCO: min(len(self.rif_storia), len(self.rif_storia) - d + 4800)]
            self.coda.put((t, self.eco(m, rif), self._sopra(m, largo)))

    def _sopra(self, m, rif) -> float:
        """Quanto il microfono è più forte di quanto sarebbe con la sola eco di Janice.
        Circa 1 = solo eco; molto di più = qualcuno parla sopra di lei. 0 = Janice non sta suonando."""
        e_m = float(np.dot(m, m)) / len(m)
        e_r = float(np.dot(rif, rif)) / max(1, len(rif))
        if e_r < 1e-6:
            return 99.0                              # dalle casse non arriva niente: tutto ciò che si sente è di qualcun altro
        r = e_m / (self.guadagno_eco * e_r + 1e-9)
        if r < 3:                                    # sembra solo eco: impara quanto le casse arrivano al microfono
            self.guadagno_eco = 0.97 * self.guadagno_eco + 0.03 * (e_m / e_r)
        return r

    def blocco(self, attesa=0.5):
        t, a, self.rapporto = self.coda.get(timeout=attesa)
        return t, a

    # ---------------------------------------------------------------- voce

    def suona(self, a: np.ndarray, freq: int):
        b = su(a, freq) if freq != FREQ_FLUSSO else a.astype(np.float32)
        with self.lock:
            self.da_suonare.append(b)
            self.pezzi_frase += 1

    def inizia_frase(self):
        with self.lock:
            self.in_frase = True
            self.pezzi_frase = 0
            self.da_suonare.append(None)                 # segna dove comincia la frase

    def fine_frase(self):
        self.in_frase = False

    def zitta(self):
        with self.lock:
            self.da_suonare.clear()
            self.in_frase = False
            self.trattieni = False
            self.aspetta_suono = False

    def in_coda(self) -> float:
        with self.lock:
            return sum(len(x) for x in self.da_suonare if x is not None) / FREQ_FLUSSO

    def parla(self) -> bool:
        """Vero finché c'è voce da suonare, e ancora per il tempo che l'eco ci mette a spegnersi."""
        return self.in_coda() > 0 or time.time() - self.ultimo_suono < self.ritardo + 0.5

    def segnale(self):
        self.suona(segnale(), FREQ_FLUSSO)

    def misura_ritardo(self) -> float | None:
        """Suona il segnale d'avvio e trova dopo quanto torna nel microfono. Se non lo trova, tiene il valore di prima."""
        self.misura = ([], [])
        time.sleep(0.3)
        self.suona(segnale(0.2), FREQ_FLUSSO)
        time.sleep(1.4)
        m, r = np.concatenate(self.misura[0]), np.concatenate(self.misura[1])
        self.misura = None
        if np.abs(r).max() < 1e-3 or np.abs(m).max() < 1e-3:
            return None
        n = len(m)
        c = np.fft.irfft(np.fft.rfft(m, 2 * n) * np.conj(np.fft.rfft(r, 2 * n)))[:n]
        lag = int(np.argmax(np.abs(c)))
        forza = np.abs(c[lag]) / (np.sqrt(np.dot(m, m) * np.dot(r, r)) + 1e-9)
        if forza < 0.2 or lag / FREQ > 0.9:
            return None
        self.ritardo = max(0.0, lag / FREQ - 0.004)
        self.eco.azzera()
        return self.ritardo
