# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Il nucleo: una sessione di Janice, uguale per ogni interfaccia.

Architettura unica: le interfacce (terminale, voce, e quelle che verranno)
fanno solo ingresso e uscita. Chi parla, con quale certezza, la conversazione, la memoria, i comandi e la chiusura
stanno qui, una volta sola, così una regola nuova vale per tutte le interfacce insieme.

    s = Sessione("voce", stampa=print)
    r = s.richiesta("che tempo fa domani a Roma?", lingua="it")
    for frase in s.rispondi(r): ...
    s.ricorda(r, frasi_dette)
    s.chiudi()
"""
from __future__ import annotations

import os
import time

from . import casa, cronometro, identita, modelli
from . import strumenti as S
from .memoria.ricordi import RISERVA_RISPOSTA, Ricordi, _token
from .messaggi import CanaliEventi, Richiesta, nuovo_id
from .orchestratore import Conversazione

# Comandi validi per ogni interfaccia: al terminale si scrivono con «/», alla voce si scrivono alla tastiera.
# Quanti caratteri di ricordi nuovi al massimo in fondo alle istruzioni (architettura, blocco 3). Costo noto: oltre
# circa 600 token Gemma rilegge quasi tutto da capo, circa 1 s in più a turno (misurato il 14/12/2026).
CODA_RICORDI = 2400

COMANDI = [("nuova", "nuova conversazione"), ("spesa", "la lista della spesa"), ("promemoria", "i tuoi promemoria"),
           ("eventi", "cosa è successo"), ("aiuto", "questo elenco"), ("esci", "chiudi")]


class Sessione:
    def __init__(self, canale: str, ospite: bool = False, stanza: str | None = None, stampa=lambda *x, **k: None):
        self.canale, self.stanza, self.stampa = canale, stanza, stampa
        self.persona, self.spazio, self.certezza, self.avviso = identita.per_canale(canale, ospite)
        self.solo_ospite = ospite
        # Chi scrive alla tastiera del PC è riconosciuto dalla macchina, anche dentro l'interfaccia della voce.
        self.dalla_tastiera = identita.per_canale("app", ospite)[:3]
        self.punteggi: dict = {}          # alla voce: quanto la voce dell'ultimo turno somiglia a ogni impronta
        self.voce_di: str | None = None   # di chi era la voce dell'ultimo turno riconosciuto con certezza
        self.finita = False               # la conversazione è finita (fine_episodio) e non è ancora ripresa
        self.canali = CanaliEventi(stampa=stampa)
        self.conv = Conversazione(self.canali, stampa=stampa)
        self.ricordi: Ricordi | None = None
        self.conversazione = nuovo_id()
        self.ultima = time.monotonic()    # ultima richiesta: la rilettura notturna aspetta che Janice sia quieta
        self.notte = None

    # ------------------------------------------------------------ memoria

    def apri_ricordi(self, notte: bool = False) -> Ricordi:
        """notte: questa sessione rilegge da sola, di notte, le conversazioni messe da parte (la usa la voce, che
        resta accesa, al posto di un'attività pianificata di Windows)."""
        self.ricordi = Ricordi(stampa=self.stampa)
        if notte:
            from .memoria.rileggi import Notte
            self.notte = Notte(self.ricordi, lambda: self.ultima, stampa=self.stampa).avvia()
        # segno che Janice è accesa: la rilettura notturna non parte finché c'è (python -m janice rileggi)
        try:
            os.makedirs(casa.percorso("registri", "sessioni"), exist_ok=True)
            open(casa.percorso("registri", "sessioni", str(os.getpid())), "w").close()
        except OSError:
            pass
        return self.ricordi

    @property
    def nome(self) -> str:
        return self.persona.capitalize() if self.persona != "ospite" else "Ospite"

    # ------------------------------------------------------------ una richiesta

    def richiesta(self, testo: str, lingua: str = "it", canale: str | None = None, audio=None,
                  parlato: float | None = None) -> Richiesta:
        """audio: alla voce, il parlato del turno (16 kHz, mono). Se ci sono le impronte, chi parla lo dice la voce,
        turno per turno (identita.dalla_voce); parlato è quanti secondi di voce vera contiene."""
        canale = canale or self.canale
        self.ultima = time.monotonic()
        if canale == "voce" and audio is not None and not self.solo_ospite and identita.riconoscitore():
            prima = self.voce_di if self.certezza == "certo" else None
            persona, spazio, certezza, self.punteggi = identita.dalla_voce(audio, parlato, prima)
            self.voce_di = max(self.punteggi, key=self.punteggi.get) if certezza == "certo" and self.punteggi else None
            self._chi_parla(persona, spazio, certezza)
        elif canale == "app" and self.canale == "voce":
            self._chi_parla(*self.dalla_tastiera)
        self.finita = False
        return Richiesta(testo=testo, lingua=lingua if lingua in ("it", "en") else "it", canale=canale,
                         stanza=self.stanza if canale == "voce" else None, persona=self.persona,
                         spazio=self.spazio, certezza=self.certezza, provenienza="persona", conversazione=self.conversazione)

    def _chi_parla(self, persona: str, spazio: str, certezza: str):
        """Cambia chi parla. Conversazione a più voci: se la conversazione è in corso continua, con il nome di chi parla a ogni frase, e
        l'orchestratore nasconde a ciascuno gli strumenti usati negli spazi personali degli altri.
        Se la conversazione era finita (finestra chiusa) e ora parla un altro,
        si ricomincia da capo, perché chi arriva non ha sentito ciò che è stato detto prima."""
        cambia = (persona, spazio) != (self.persona, self.spazio)
        self.persona, self.spazio, self.certezza = persona, spazio, certezza
        if cambia and self.finita and self.conv.storia:
            self.stampa(f"   · ora parla: {self.nome} ({certezza}), a conversazione finita: ricomincio da capo")
            self.nuova()
        elif cambia:
            self.stampa(f"   · ora parla: {self.nome} ({certezza})")

    def rispondi(self, r: Richiesta, annullata=lambda: False):
        """Le frasi di Janice, una alla volta. Prima porta nella conversazione ciò che ricorda e c'entra."""
        if self.ricordi is not None:
            # quanti ricordi: secondo lo spazio che resta nel modello dopo personalità, istruzioni e conversazione
            occupato = len(casa.personalita()) + 1800 + sum(len(str(m.get("content") or "")) for m in self.conv.storia)
            trovati = self.ricordi.contesto(r.testo, r.spazio, occupato=occupato)
            # Ricordi fissi per conversazione : quelli cercati alla
            # prima frase restano in testa alle istruzioni, così Gemma non li rilegge a ogni turno; a ogni frase dopo si
            # cerca di nuovo e i ricordi nuovi che c'entrano vanno in fondo, solo per quel turno, fino a CODA_RICORDI.
            fissi = self.conv.ricordi_fissi.get(r.spazio)
            if fissi is not None and _token(occupato + sum(map(len, fissi)) + CODA_RICORDI) + RISERVA_RISPOSTA \
                    > modelli.contesto("conversa"):
                fissi = None        # la conversazione è cresciuta: i fissi si ricalcolano sullo spazio che resta (una rilettura)
            self.conv.ricordi_cercati = fissi is None     # per le righe [misura]: i fissi sono appena stati cercati
            if fissi is None:
                self.conv.ricordi_fissi[r.spazio] = trovati
                self.conv.ricordi = []
            else:
                visti, coda, n = set(fissi), [], 0
                for t in trovati:
                    if t not in visti and n + len(t) <= CODA_RICORDI:
                        coda.append(t)
                        n += len(t)
                self.conv.ricordi = coda
            cronometro.attuale().nota(ricordi_fissi=len(self.conv.ricordi_fissi.get(r.spazio) or []),
                                      ricordi_nuovi=len(self.conv.ricordi))
        cronometro.attuale().segna("ricordi")
        yield from self.conv.rispondi(r, annullata=annullata)

    def ricorda(self, r: Richiesta, dette: list[str], interrotta: bool = False):
        """La battuta di chi parla e la risposta di Janice entrano nell'episodio in corso."""
        if self.ricordi is None:
            return
        chi = r.persona.capitalize() if r.persona != "ospite" else "Ospite"
        self.ricordi.battuta(chi, r.testo, r.spazio, r.persona, r.certezza, canale=r.canale, lingua=r.lingua)
        if dette:
            self.ricordi.battuta("Janice", " ".join(dette) + (" [interrotta]" if interrotta else ""),
                                 r.spazio, r.persona, r.certezza, canale=r.canale)

    # ------------------------------------------------------------ comandi

    def fine_episodio(self):
        """La conversazione è finita (alla voce: silenzio fuori dalla finestra d'ascolto): l'episodio si chiude,
        i fatti si estraggono a parte, e la prossima frase apre un episodio nuovo. Il filo del discorso resta."""
        if self.ricordi is not None:
            self.ricordi.chiudi()
        self.conv.ricordi_fissi.clear()          # la prossima conversazione cerca di nuovo i suoi ricordi
        self.conversazione = nuovo_id()
        self.finita = True

    def nuova(self):
        """Ricomincia da capo: come fine_episodio, e in più Janice dimentica il filo del discorso."""
        self.fine_episodio()
        self.conv.nuova()

    def spesa(self) -> list[str]:
        return S.spesa()

    def promemoria(self) -> list[dict]:
        return S.promemoria(self.spazio) if self.spazio != "ospiti" else []

    def eventi(self) -> list:
        ev = self.canali.storico[self.spazio] + (self.canali.storico["comune"] if self.spazio != "ospiti" else [])
        return sorted(ev, key=lambda e: e.ora)

    @staticmethod
    def sa_fare() -> str:
        return S.SA_FARE

    # ------------------------------------------------------------ chiusura

    def chiudi(self):
        if self.notte is not None:
            self.notte.chiudi()
        if self.ricordi is not None:
            self.ricordi.chiudi(aspetta=True)
            try:
                os.remove(casa.percorso("registri", "sessioni", str(os.getpid())))
            except OSError:
                pass
        modelli.conversazione(False)
