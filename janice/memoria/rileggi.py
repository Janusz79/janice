# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Rilettura con calma delle conversazioni messe da parte (python -m janice rileggi).

Di giorno Janice
ricava i fatti in fretta; il System One mette da parte le conversazioni dove è rimasto fuori molto; di notte, con la
scheda video libera, il modello locale le rilegge a pezzi più piccoli e aggiunge fatti mancanti e riassunto.

  python -m janice rileggi              le conversazioni in coda (di notte)
  python -m janice rileggi --tutti      tutte quelle mai rilette (una volta, per le conversazioni già salvate)
  python -m janice rileggi --episodio 15

Di solito non serve lanciarlo: lo fa Janice da sola, di notte, se è accesa (Notte, qui sotto, al posto di un'attività
pianificata di Windows). Se di notte era spenta, la coda resta e la rilegge la
notte dopo. Da comando non parte se Janice è accesa, perché ci pensa lei.

Tutto in casa, col modello locale: non è il System 3. Non stampa il contenuto dei ricordi, solo quanti sono.
Prima di scrivere fa una copia di sicurezza della memoria (tiene le ultime 7). Lo spazio di chi non ha ancora deciso
le regole dei suoi dati (spazio_attivo false in persone.json) non si rilegge.
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys
import threading
import time

from .. import casa

# Spazi che non si rileggono: le persone che non hanno ancora deciso le regole dei loro dati.
ESCLUSI = set(casa.PERSONE) - set(casa.ATTIVE)


def _vivo(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        codice = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(codice))
        ctypes.windll.kernel32.CloseHandle(h)
        return codice.value == 259                                        # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def janice_accesa() -> bool:
    cartella = casa.percorso("registri", "sessioni")
    if not os.path.isdir(cartella):
        return False
    accesa = False
    for f in os.listdir(cartella):
        if f.isdigit() and _vivo(int(f)):
            accesa = True
        elif f.isdigit():
            os.remove(os.path.join(cartella, f))                            # resto di una sessione chiusa male
    return accesa


def copia_di_sicurezza(motivo="prima-rilettura", tieni=7) -> str:
    from . import postgres
    return ", ".join(postgres.copia(motivo, tieni))


def rileggi(r, episodi, stampa=print, smetti=lambda: False) -> int:
    """Rilegge gli episodi con calma. Si ferma se il modello cede il passo a una conversazione o se smetti() è vero:
    gli episodi non riletti restano in coda."""
    saltati = [e for e in episodi if e["spazio"] in ESCLUSI]
    episodi = [e for e in episodi if e["spazio"] not in ESCLUSI]
    if saltati:
        stampa(f"{len(saltati)} conversazioni non rilette: sono di spazi non ancora attivi (manca il consenso).")
    if not episodi:
        return 0
    stampa(f"Copia di sicurezza: {copia_di_sicurezza()}")
    totale = fatte = 0
    for e in episodi:
        if smetti():
            break
        persona = (r.m.persona_episodio(e["id"]) or e["spazio"]).lower()
        try:
            n = r.estrai(e["id"], e["spazio"], persona, rilettura=True)
        except OSError as x:
            stampa(f"Episodio {e['id']}: rilettura interrotta ({x}). Riprovo più tardi.")
            break
        r.m.segna_riletto(e["id"])
        totale += n or 0
        fatte += 1
        stampa(f"Episodio {e['id']} del {e['inizio'][:16].replace('T', ' ')} ({e['spazio']}): {n or 0} fatti nuovi.")
    stampa(f"Riletto: {totale} fatti nuovi in {fatte} conversazioni.")
    return totale


# Quando Janice rilegge da sola: di notte, e solo se da un po' nessuno le parla.
ORE_NOTTE = (2, 6)              # dalle 2 alle 6
QUIETE = 30 * 60                # secondi senza conversazioni prima di cominciare
OGNI = 10 * 60                  # ogni quanto controlla


class Notte:
    """Il pianificatore interno di Janice: un filo del processo principale che, di notte e quando è quieta, rilegge
    le conversazioni in coda. Se qualcuno parla, il modello cede il passo (priorità «sfondo») e la rilettura riprende
    al controllo dopo. Se Janice è spenta, non succede niente: la coda aspetta la notte dopo."""

    def __init__(self, ricordi, ultima_attivita, stampa=print):
        self.ricordi, self.ultima_attivita, self.stampa = ricordi, ultima_attivita, stampa
        self.ferma = threading.Event()
        self.filo = threading.Thread(target=self._giro, daemon=True, name="notte")

    def avvia(self):
        if self.ricordi.ok and hasattr(self.ricordi.m, "da_rileggere"):
            self.filo.start()
        return self

    def chiudi(self):
        self.ferma.set()

    def quieta(self) -> bool:
        return self.ricordi.episodio is None and time.monotonic() - self.ultima_attivita() > QUIETE

    def _posta_arretrata(self):
        """Di notte, quando Janice è quieta, copia a poco a poco la posta più vecchia di 12 mesi (proposta Google,
        scelta 3). Non usa la scheda video: solo la rete, dal blocco 8."""
        try:
            from ..strumenti import posta
            from ..uscita import google
            for spazio in google.SPAZI_GOOGLE:
                if "posta" in google.collegati(spazio) and posta.copiata(spazio):
                    posta.arretrata(spazio, smetti=lambda: self.ferma.is_set() or not self.quieta(),
                                    stampa=lambda x: self.stampa(f"   [notte] {x}"))
        except Exception as x:      # è un di più: Janice resta accesa comunque
            self.stampa(f"   [notte] posta arretrata non riuscita: {x}")

    def _giro(self):
        while not self.ferma.wait(OGNI):
            if not (ORE_NOTTE[0] <= datetime.datetime.now().hour < ORE_NOTTE[1]) or not self.quieta():
                continue
            self._posta_arretrata()
            coda = self.ricordi.m.da_rileggere()
            if not [e for e in coda if e["spazio"] not in ESCLUSI]:
                continue
            self.stampa(f"   [notte] rileggo {len(coda)} conversazioni messe da parte")
            mostra, self.ricordi.mostra = getattr(self.ricordi, "mostra", True), False
            try:
                rileggi(self.ricordi, coda, stampa=lambda x: self.stampa(f"   [notte] {x}"),
                        smetti=lambda: self.ferma.is_set() or not self.quieta())
            except Exception as x:      # la rilettura è un di più: Janice resta accesa comunque
                self.stampa(f"   [notte] rilettura non riuscita: {x}")
            finally:
                self.ricordi.mostra = mostra


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m janice rileggi")
    ap.add_argument("--tutti", action="store_true", help="tutte le conversazioni mai rilette")
    ap.add_argument("--episodio", type=int)
    ap.add_argument("--anche-se-accesa", action="store_true", help="solo per prove: non controlla se Janice è accesa")
    a = ap.parse_args(argv)
    if janice_accesa() and not a.anche_se_accesa:
        print("Janice è accesa: la rilettura la fa lei, di notte, quando nessuno le parla.")
        return 0
    from .ricordi import Ricordi
    r = Ricordi(stampa=print)
    if not r.ok or not hasattr(r.m, "da_rileggere"):
        print("La memoria non si apre: niente da rileggere.")
        return 1
    r.mostra = False
    episodi = r.m.da_rileggere(tutti=a.tutti or a.episodio is not None)
    if a.episodio is not None:
        episodi = [e for e in episodi if e["id"] == a.episodio]
    elif a.tutti:
        episodi = [e for e in episodi if not e["riletto"]]
    if not [e for e in episodi if e["spazio"] not in ESCLUSI]:
        print("Nessuna conversazione da rileggere.")
    rileggi(r, episodi)
    return 0


if __name__ == "__main__":
    sys.exit(main())
