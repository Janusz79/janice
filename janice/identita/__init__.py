# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 2 · Identità. Per ora c'è solo il terminale.

Al terminale vale il riconoscimento della macchina: chi ha aperto la sessione di Windows del PC di casa è
riconosciuto con certezza. Quale utente Windows corrisponde a quale persona lo dice identita.json nella cartella
di casa, per esempio {"windows": {"Anna": "anna"}}; le persone sono quelle di persone.json (casa.py).
Chi non è in elenco è un ospite.

Alla voce, chi parla lo dice la voce stessa (voce.py), turno per turno: se le impronte ci sono, vale la regola dei
principi «chi non è riconosciuto con certezza è un ospite». Se non c'è nessuna impronta, resta la regola provvisoria
di prima (chi ha aperto Janice, «non_verificata»).
"""
from __future__ import annotations

import getpass
import threading

from .. import casa

PERSONE = casa.PERSONE


def dal_terminale() -> tuple[str, str, str]:
    """(persona, spazio, certezza) per chi usa il terminale, dall'utente Windows."""
    utenti = {k.lower(): v for k, v in casa.leggi_json("identita.json", {}).get("windows", {}).items()}
    n = utenti.get(getpass.getuser().lower())
    if n in PERSONE:
        return n, n, "certo"
    return "ospite", "ospiti", "sconosciuto"


OSPITE = ("ospite", "ospiti", "sconosciuto")


def per_canale(canale: str, ospite: bool = False) -> tuple[str, str, str, str | None]:
    """(persona, spazio, certezza, avviso) per una sessione, con tutte le regole in un posto solo (nucleo.py).

    * Al terminale (canale «app») vale il riconoscimento della macchina: certo.
    * Alla voce, se ci sono le impronte, si parte da ospite e chi parla lo dice la voce a ogni turno (dalla_voce).
      Senza impronte resta la regola provvisoria: chi ha aperto Janice sul PC, ma «non_verificata», che il blocco 7
      tratta come incerta (contratto 1.0).
    * chi non ha ancora deciso le regole del suo spazio (spazio_attivo false in persone.json) entra come ospite.
    * ospite=True: si entra come ospite anche dal proprio utente Windows.
    avviso: una frase da mostrare a chi entra, o None.
    """
    if ospite:
        return (*OSPITE, None)
    if canale == "voce" and riconoscitore():
        return (*OSPITE, None)            # finché la voce non dice chi parla (dalla_voce, al primo turno)
    persona, spazio, certezza = dal_terminale()
    if persona in PERSONE and persona not in casa.ATTIVE:
        return (*OSPITE, f"lo spazio di {casa.nome(persona)} si attiva quando avrà deciso le sue regole: per ora entri come ospite")
    if persona != "ospite" and canale == "voce":
        certezza = "non_verificata"
    return persona, spazio, certezza, None


# ------------------------------------------------------------------ alla voce

_riconoscitore = None
_lock = threading.Lock()


def riconoscitore():
    """Il riconoscitore della voce, caricato una volta sola; None se manca il modello o non c'è nessuna impronta."""
    global _riconoscitore
    with _lock:
        if _riconoscitore is None:
            try:
                from .voce import Riconoscitore
                _riconoscitore = Riconoscitore(PERSONE)
            except FileNotFoundError:
                _riconoscitore = False
        return _riconoscitore or None


def ricarica():
    """Dopo aver fatto o cancellato un'impronta: il riconoscitore si ricarica alla prossima richiesta."""
    global _riconoscitore
    with _lock:
        _riconoscitore = None


def dalla_voce(audio, parlato: float | None = None, prima: str | None = None) -> tuple[str, str, str, dict]:
    """(persona, spazio, certezza, punteggi) per un turno detto a voce. Le regole:

    * riconosciuto con certezza (voce.SOGLIE): la persona, nel suo spazio;
    * continuità: una frase troppo corta per dare «certo»
      (un «sì», un «no», un «grazie») resta di chi parlava prima (prima, riconosciuto con certezza) se la voce non lo
      contraddice: la persona di prima è la più simile e supera la soglia «incerto». Senza questa regola ogni «sì» di
      conferma diventerebbe un ospite e la conversazione ricomincerebbe. Sotto mezzo secondo non vale;
    * incerto o sconosciuto: ospite, nello spazio ospiti (principi, punto 4 e 5);
    * chi è riconosciuto con certezza ma non ha ancora deciso le regole del suo spazio entra comunque come ospite,
      come al terminale (stessa regola di per_canale; i punteggi dicono comunque che la voce l'ha riconosciuta).
    """
    r = riconoscitore()
    if r is None:
        return (*OSPITE, {})
    persona, certezza, punteggi = r.chi(audio, parlato)
    from .voce import FREQ, SOGLIE
    durata = len(audio) / FREQ if parlato is None else parlato
    if (certezza != "certo" and prima in punteggi and durata < SOGLIE["parlato_minimo"]
            and punteggi[prima] >= SOGLIE["incerto"] and punteggi[prima] == max(punteggi.values())):
        persona, certezza = prima, "certo"
    if certezza != "certo":
        return "ospite", "ospiti", certezza, punteggi
    if persona not in casa.ATTIVE:
        return (*OSPITE, punteggi)
    return persona, persona, "certo", punteggi
