# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Turni alla scheda video, con precedenza alla conversazione.

Idea presa da GLaDOS (spunto, nessun codice): chi parla con Janice
non aspetta mai un lavoro di sfondo.

Tre priorità:
  conversazione  passa davanti a tutti; se sta girando un lavoro di sfondo, gli chiede di cedere
  ordinaria      aspetta il suo turno (per esempio i ricordi da estrarre a fine conversazione)
  sfondo         parte solo se nessuno aspetta e non c'è una conversazione in corso; cede appena serve

Un lavoro che cede viene interrotto (la richiesta a Ollama si chiude) e torna a chi l'ha chiesto
con esito «ceduto»: lo rifà più tardi. Sul PC di prova la scheda è da 12 GB e quasi piena, quindi
sulla GPU lavora una cosa alla volta (provato il 12/12/2026: due insieme rallentano di molte volte).

La trascrizione (faster-whisper) gira nel processo della voce, non qui. Quel processo dice al
servizio quando una conversazione è in corso (`conversazione_in_corso`): da quel momento nessun
lavoro ordinario o di sfondo parte, e quello di sfondo in corso cede.
"""
from __future__ import annotations

import itertools
import threading
import time

PRIORITA = {"conversazione": 0, "ordinaria": 1, "sfondo": 2}
DURATA_CONVERSAZIONE = 60.0     # s: se il processo della voce non rinnova l'avviso, la conversazione si considera finita


class Ceduto(Exception):
    """Il lavoro ha lasciato la scheda a una conversazione."""


class Turno:
    def __init__(self, priorita: str, chi: str):
        self.priorita = priorita
        self.chi = chi
        self.cedi = threading.Event()       # il motore lo guarda mentre genera

    def controlla(self):
        if self.cedi.is_set():
            raise Ceduto(self.chi)


class Turni:
    def __init__(self, stampa=print):
        self._cond = threading.Condition()
        self._attesa: list[tuple[int, int, Turno]] = []
        self._ordine = itertools.count()
        self._occupato: Turno | None = None
        self._conversazione_fino = 0.0
        self.stampa = stampa

    # ------------------------------------------------ avviso dal processo della voce
    def conversazione_in_corso(self, attiva: bool, durata: float = DURATA_CONVERSAZIONE):
        with self._cond:
            self._conversazione_fino = time.monotonic() + durata if attiva else 0.0
            if attiva and self._occupato and self._occupato.priorita == "sfondo":
                self._occupato.cedi.set()
            self._cond.notify_all()

    def _conversazione(self) -> bool:
        return time.monotonic() < self._conversazione_fino

    # ------------------------------------------------ prendere e lasciare il turno
    def _tocca_a(self, t: Turno) -> bool:
        if self._occupato is not None:
            return False
        primo = min(self._attesa, key=lambda x: (x[0], x[1]))[2]
        if primo is not t:
            return False
        return t.priorita == "conversazione" or not self._conversazione()

    def prendi(self, priorita: str, chi: str = "", attesa_massima: float | None = None) -> Turno:
        t = Turno(priorita, chi)
        with self._cond:
            voce = (PRIORITA[priorita], next(self._ordine), t)
            self._attesa.append(voce)
            if priorita == "conversazione" and self._occupato and self._occupato.priorita == "sfondo":
                self._occupato.cedi.set()
                self.stampa(f"   [turni] {self._occupato.chi} cede la scheda a {chi}")
            limite = None if attesa_massima is None else time.monotonic() + attesa_massima
            while not self._tocca_a(t):
                resta = None if limite is None else limite - time.monotonic()
                if resta is not None and resta <= 0:
                    self._attesa.remove(voce)
                    self._cond.notify_all()
                    raise TimeoutError(f"nessun turno per {chi} entro {attesa_massima} s")
                self._cond.wait(timeout=0.5 if resta is None else min(resta, 0.5))
            self._attesa.remove(voce)
            self._occupato = t
            return t

    def lascia(self, t: Turno):
        with self._cond:
            if self._occupato is t:
                self._occupato = None
            self._cond.notify_all()

    def stato(self) -> dict:
        with self._cond:
            return {"occupato": self._occupato and {"chi": self._occupato.chi, "priorita": self._occupato.priorita},
                    "in_attesa": [{"chi": t.chi, "priorita": t.priorita} for _, _, t in sorted(self._attesa, key=lambda x: x[:2])],
                    "conversazione_in_corso": self._conversazione()}


class turno_di:
    """with turno_di(turni, "conversazione", "voce") as t: ..."""

    def __init__(self, turni: Turni, priorita: str, chi: str = "", attesa_massima: float | None = None):
        self.turni, self.priorita, self.chi, self.attesa = turni, priorita, chi, attesa_massima

    def __enter__(self) -> Turno:
        self.t = self.turni.prendi(self.priorita, self.chi, self.attesa)
        return self.t

    def __exit__(self, *_):
        self.turni.lascia(self.t)
        return False
