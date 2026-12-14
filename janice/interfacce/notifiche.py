# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 1 · Interfacce: le notifiche, cioè le cose che Janice ha per qualcuno quando non la sta usando.

Il telefono riceve le notifiche su una
connessione propria dell'app dentro la VPN, senza Google; a schermo bloccato si vede solo «Janice ha qualcosa per te».
Per questo dal telefono, senza sblocco, si sa solo QUANTE novità ci sono (il campanello, /api/campanello nel server
web). Il contenuto si legge aprendo l'app, cioè dopo impronta, volto o PIN, come tutto il resto.

Chi vuole avvisare qualcuno chiama avvisa(persona, testo): qualunque processo di Janice (la voce, il System 3, la
rilettura notturna), perché le notifiche stanno in un file per persona nella casa (dati/notifiche-<persona>.jsonl),
che si allunga soltanto. Le notifiche di chi non ha ancora deciso le regole del suo spazio restano spente.

Uso di prova: python -m janice avvisa <persona> "testo"
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

from .. import casa

PERSONE = casa.ATTIVE          # solo chi ha già deciso le regole del suo spazio (persone.json)
_lock = threading.Lock()


def _file(persona: str) -> str:
    return casa.dati(f"notifiche-{persona}.jsonl")


def _leggi(persona: str) -> list[dict]:
    p = _file(persona)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return [json.loads(r) for r in f if r.strip()]


def avvisa(persona: str, testo: str, tipo: str = "avviso", da: str = "janice") -> int | None:
    """Aggiunge una notifica per persona. Restituisce il suo numero, o None se per quella persona sono spente."""
    if persona not in PERSONE or not testo.strip():
        return None
    with _lock:
        tutte = _leggi(persona)
        n = (tutte[-1]["n"] + 1) if tutte else 1
        voce = {"n": n, "ora": time.strftime("%Y-%m-%dT%H:%M:%S"), "tipo": tipo, "da": da, "testo": testo.strip()}
        with open(_file(persona), "a", encoding="utf-8") as f:
            f.write(json.dumps(voce, ensure_ascii=False) + "\n")
    return n


def ultimo(persona: str) -> int:
    tutte = _leggi(persona) if persona in PERSONE else []
    return tutte[-1]["n"] if tutte else 0


def non_lette(persona: str, quante: int = 20) -> list[dict]:
    """Le notifiche dopo l'ultima letta (al massimo «quante», le più recenti)."""
    if persona not in PERSONE:
        return []
    lette = casa.leggi_json(f"notifiche-{persona}-lette.json", {}).get("fino", 0)
    return [v for v in _leggi(persona) if v["n"] > lette][-quante:]


def segna_lette(persona: str, fino: int):
    if persona not in PERSONE:
        return
    with _lock:
        p = casa.dati(f"notifiche-{persona}-lette.json")
        prima = casa.leggi_json(f"notifiche-{persona}-lette.json", {}).get("fino", 0)
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"fino": max(prima, min(int(fino), ultimo(persona)))}, f)
        os.replace(p + ".tmp", p)


def aspetta(persona: str, visto: int, secondi: float = 50, ogni: float = 2) -> int:
    """Il campanello: torna appena c'è una notifica oltre «visto», o dopo «secondi». Restituisce l'ultimo numero."""
    fine = time.monotonic() + secondi
    p = _file(persona)
    prima = None
    while True:
        try:
            m = os.stat(p).st_mtime_ns
        except OSError:
            m = None
        if m != prima:
            prima = m
            u = ultimo(persona)
            if u > visto or u < visto:          # anche «indietro»: il file è stato rifatto, il telefono si riallinea
                return u
        if time.monotonic() >= fine:
            return ultimo(persona)
        time.sleep(ogni)


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:] if argv is None else argv
    if len(a) < 2:
        print("  uso: python -m janice avvisa <persona> <testo>")
        sys.exit(2)
    n = avvisa(a[0].lower(), " ".join(a[1:]), tipo="prova", da="riga di comando")
    print(f"  ◆ notifica {n} per {a[0]}" if n else f"  · per {a[0]} le notifiche sono spente")


if __name__ == "__main__":
    main()
