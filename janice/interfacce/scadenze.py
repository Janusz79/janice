# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 1 · Interfacce: i promemoria che arrivano all'ora giusta, come notifica sul telefono.

La prima cosa che Janice manda al telefono sono i promemoria,
all'ora in cui scadono. I promemoria li salva lo strumento «promemoria» (strumenti/__init__.py) con il «quando»
detto a parole; qui, ogni mezzo minuto, si traduce quel «quando» in un'ora precisa (strumenti/quando.py) e, quando
arriva, si manda una notifica (notifiche.py). Il file dei promemoria non si tocca: quelli già avvisati si segnano a
parte (dati/promemoria-avvisati.json).

  * Promemoria di uno spazio personale: alla sua persona. Dello spazio comune: a chi ha le notifiche accese (le
    persone con lo spazio attivo). Dello spazio ospiti: a nessuno.
  * Se il «quando» non si capisce, il promemoria resta solo nell'app, come prima.
  * Un promemoria scaduto da più di RITARDO_MASSIMO (per esempio perché Janice era spenta) non si manda più:
    arriverebbe fuori tempo. Si segna «saltato» e resta visibile nell'app.
Gira dentro l'interfaccia web (python -m janice web), che è accesa quando servono i telefoni.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time

from .. import casa
from ..strumenti.quando import scadenza
from . import notifiche

OGNI = 30
RITARDO_MASSIMO = dt.timedelta(minutes=30)
SPAZI = (*casa.ATTIVE, "comune")
_lock = threading.Lock()


def _leggi(nome, predefinito):
    p = casa.dati(nome)
    if not os.path.exists(p):
        return predefinito
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return predefinito


def _chiave(spazio: str, p: dict) -> str:
    return f"{spazio}|{p.get('creato', '')}|{p.get('cosa', '')}"


def a_chi(spazio: str) -> tuple[str, ...]:
    if spazio == "comune":
        return notifiche.PERSONE
    return (spazio,) if spazio in notifiche.PERSONE else ()


def controlla(adesso: dt.datetime | None = None, stampa=lambda *x: None) -> list[str]:
    """Manda le notifiche dei promemoria scaduti. Restituisce le chiavi avvisate (per il collaudo)."""
    adesso = adesso or dt.datetime.now().astimezone()
    fatti = []
    with _lock:
        segnati = _leggi("promemoria-avvisati.json", {})
        cambiato = False
        for spazio in SPAZI:
            for p in _leggi(f"promemoria-{spazio}.json", []):
                k = _chiave(spazio, p)
                if k in segnati:
                    continue
                try:
                    creato = dt.datetime.fromisoformat(p["creato"])
                except (KeyError, ValueError):
                    continue
                if creato.tzinfo is None:
                    creato = creato.astimezone()
                quando = scadenza(p.get("quando", ""), creato)
                if quando is None or quando > adesso:
                    continue
                if adesso - quando > RITARDO_MASSIMO:
                    segnati[k] = {"esito": "saltato", "scadeva": quando.isoformat(timespec="minutes")}
                else:
                    testo = f"Promemoria: {p.get('cosa', '').strip()}"
                    for persona in a_chi(spazio):
                        notifiche.avvisa(persona, testo, tipo="promemoria")
                    segnati[k] = {"esito": "avvisato", "scadeva": quando.isoformat(timespec="minutes"),
                                  "ora": adesso.isoformat(timespec="seconds")}
                    stampa(f"  · promemoria mandato al telefono: {p.get('cosa', '')}")
                    fatti.append(k)
                cambiato = True
        if cambiato:
            q = casa.dati("promemoria-avvisati.json")
            with open(q + ".tmp", "w", encoding="utf-8") as f:
                json.dump(segnati, f, ensure_ascii=False, indent=1)
            os.replace(q + ".tmp", q)
    return fatti


def avvia(stampa=print) -> threading.Thread:
    def giro():
        while True:
            try:
                controlla(stampa=stampa)
            except Exception as e:             # noqa: BLE001 — un promemoria storto non ferma gli altri
                stampa(f"  · promemoria: {type(e).__name__}: {e}")
            time.sleep(OGNI)

    t = threading.Thread(target=giro, daemon=True, name="scadenze")
    t.start()
    return t
