# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Approvazione dei piani del System 3 (modalità progetto). Il System 3 di notte prepara il piano,
al mattino un utente lo rivede e questo script parte solo dopo il suo sì.

Un piano è una cartella in piani\\AAAA-MM-GG-nome con:
  piano.md            il piano completo, da leggere
  presentazione.txt   il riassunto da dire a voce (leggi_piano.py), paragrafi separati da una riga vuota
  pacchetti.txt       i pacchetti, uno per riga: nome==versione --hash=sha256:... (può essere vuoto)

  python -m janice approva mostra <piano>                       mostra pacchetti e impronta del piano
  python -m janice approva esegui <piano> --impronta <impronta>  installa, solo se il piano è ancora quello mostrato

Regole:
  * parte solo il piano con l'impronta approvata: se un file cambia anche di un carattere, non parte;
  * i pacchetti vanno in un ambiente Python nuovo (ambiente-piani\\nome), mai in quelli di Janice;
  * pip installa solo versioni fisse con impronta (--require-hashes) e solo pacchetti già compilati
    (--only-binary): nessun codice d'installazione dei pacchetti gira sul PC;
  * ogni esecuzione aggiunge una riga a registro-installazioni.jsonl, che si allunga soltanto.
Per tornare indietro: cancellare la cartella ambiente-piani\\nome (e scartare il ramo del codice, se c'è).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import venv

from .. import casa

QUI = casa.percorso("sistema-tre", "x")[:-2]          # la cartella del System 3 nella casa
PIANI = os.path.join(QUI, "piani")
AMBIENTI = os.environ.get("JANICE_AMBIENTI_PIANI", os.path.join(QUI, "ambiente-piani"))
REGISTRO = os.environ.get("JANICE_REGISTRO_INSTALLAZIONI", os.path.join(QUI, "registro-installazioni.jsonl"))
FILE = ("piano.md", "presentazione.txt", "pacchetti.txt")
RIGA = re.compile(r"^[A-Za-z0-9._-]+(\[[A-Za-z0-9,._-]+\])?==[A-Za-z0-9.+!_-]+( --hash=sha256:[0-9a-f]{64})+$")


def cartella(piano: str) -> str:
    c = os.path.normpath(piano if os.path.isabs(piano) else os.path.join(PIANI, piano))
    if not os.path.isdir(c):
        sys.exit(f"Piano non trovato: {c}")
    mancano = [f for f in FILE if not os.path.isfile(os.path.join(c, f))]
    if mancano:
        sys.exit(f"Nel piano mancano: {', '.join(mancano)}")
    return c


def impronta(c: str) -> str:
    """Un'impronta sola per i tre file, in ordine fisso."""
    h = hashlib.sha256()
    for f in FILE:
        with open(os.path.join(c, f), "rb") as d:
            dati = d.read()
        h.update(f"{f}\n{len(dati)}\n".encode())
        h.update(dati)
    return h.hexdigest()


def pacchetti(c: str) -> list[str]:
    righe = []
    with open(os.path.join(c, "pacchetti.txt"), encoding="utf-8") as d:
        for n, riga in enumerate(d, 1):
            riga = riga.split("#")[0].strip()
            if not riga:
                continue
            if not RIGA.match(riga):
                sys.exit(f"pacchetti.txt, riga {n}: serve «nome==versione --hash=sha256:...», trovato «{riga}»")
            righe.append(riga)
    return righe


def registra(**k):
    k = {"ora": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), **k}
    with open(REGISTRO, "a", encoding="utf-8") as d:
        d.write(json.dumps(k, ensure_ascii=False) + "\n")


def mostra(c: str):
    p = pacchetti(c)
    print(f"Piano: {os.path.basename(c)}")
    print(f"Pacchetti ({len(p)}):" if p else "Pacchetti: nessuno")
    for r in p:
        print("  " + r.split(" ")[0])
    print(f"Ambiente: {os.path.join(AMBIENTI, os.path.basename(c))}")
    print(f"Impronta: {impronta(c)}")


def esegui(c: str, approvata: str):
    nome = os.path.basename(c)
    attuale = impronta(c)
    if attuale != approvata.strip().lower():
        registra(piano=nome, esito="rifiutato: impronta diversa", impronta=attuale)
        sys.exit("NON eseguito: l'impronta non è quella del piano. O il piano è cambiato dopo che l'hai visto, "
                 "o l'impronta è scritta male. Rivedilo con «mostra».")
    p = pacchetti(c)
    dove = os.path.join(AMBIENTI, nome)
    if os.path.exists(dove):
        registra(piano=nome, esito="rifiutato: ambiente già esistente", impronta=attuale)
        sys.exit(f"NON eseguito: l'ambiente esiste già ({dove}). Un piano si installa una volta sola.")
    venv.create(dove, with_pip=True)
    esito, coda = "fatto", ""
    if p:
        req = os.path.join(dove, "pacchetti-approvati.txt")
        with open(req, "w", encoding="utf-8") as d:
            d.write("\n".join(p) + "\n")
        python = os.path.join(dove, "Scripts" if os.name == "nt" else "bin", "python.exe" if os.name == "nt" else "python")
        r = subprocess.run([python, "-m", "pip", "install", "--require-hashes", "--only-binary=:all:", "--no-input",
                            "-r", req], capture_output=True, text=True)
        coda = (r.stdout + r.stderr)[-2000:]
        if r.returncode != 0:
            esito = f"errore di pip ({r.returncode})"
    registra(piano=nome, esito=esito, impronta=attuale, ambiente=dove, pacchetti=[x.split(" ")[0] for x in p], pip=coda)
    print(f"{esito}: {nome} in {dove}")
    if esito != "fatto":
        print(coda)
        sys.exit(1)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(description="Approvazione dei piani del System 3")
    a.add_argument("cosa", choices=["mostra", "esegui"])
    a.add_argument("piano", help="nome della cartella in piani\\ oppure percorso completo")
    a.add_argument("--impronta", help="quella data da «mostra», obbligatoria per «esegui»")
    x = a.parse_args()
    c = cartella(x.piano)
    if x.cosa == "mostra":
        mostra(c)
    elif not x.impronta:
        sys.exit("Per eseguire serve --impronta, quella data da «mostra».")
    else:
        esegui(c, x.impronta)


if __name__ == "__main__":
    main()
