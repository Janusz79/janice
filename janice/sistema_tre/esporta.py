# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 8 provvisorio per il System 3: esporta le «cose da migliorare», pseudonimizzate, e lo scrive nel registro.

Il System 3 è un modello esterno (oggi Claude Code), finché non c'è il blocco 8 vero. Regole di questa esportazione:
  * escono solo le testimonianze «[da migliorare, ...]» ancora valide, degli spazi personali attivi e del comune;
    gli spazi di chi non ha ancora deciso le regole dei suoi dati restano fuori; la memoria intera e i registri non
    escono mai;
  * i nomi delle persone (presi dalla memoria stessa) diventano «persona A», «persona B»...; Janice resta Janice;
  * escono solo quelle nuove rispetto all'ultima esportazione;
  * ogni esportazione aggiunge una riga a registro-uscite.jsonl (cosa, quando, per chi, quante, impronta del file).
    Il registro resta in casa e si allunga soltanto.
La memoria si legge in sola lettura. Avvio: python -m janice esporta
Quando il resoconto della notte è scritto: python -m janice esporta --lavorata AAAA-MM-GG
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sys

from .. import casa

QUI = casa.percorso("sistema-tre", "x")[:-2]          # la cartella del System 3 nella casa
USCITE = os.path.join(QUI, "uscite")
RESOCONTI = os.path.join(QUI, "resoconti")
REGISTRO = os.path.join(QUI, "registro-uscite.jsonl")
SPAZI = (*casa.ATTIVE, "comune")                 # non gli spazi non ancora attivi, non «ospiti»
PER_CHI = "System 3 (attività notturna sul PC di casa)"
_LETTERE = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# Le persone di casa hanno sempre la stessa lettera, nell'ordine di persone.json; per chiave e per nome.
FISSI = {k: f"persona {_LETTERE[min(i, 25)]}" for i, p in enumerate(casa.PERSONE)
         for k in {p, casa.nome(p).strip().lower()}}


def _ultimo_id() -> int:
    """Fin dove le cose da migliorare sono già state lavorate. Conta solo un'esportazione seguita da un resoconto:
    se un giro notturno si interrompe a metà, le sue voci escono di nuovo la notte dopo (13/12/2026). Il giro segna
    la sua esportazione come lavorata solo alla fine (--lavorata AAAA-MM-GG)."""
    if not os.path.exists(REGISTRO):
        return 0
    ultimo = 0
    with open(REGISTRO, encoding="utf-8") as f:
        for riga in f:
            if riga.strip():
                d = json.loads(riga)
                if d.get("azzera"):                       # la memoria è cambiata: gli id ripartono
                    ultimo = 0
                elif d.get("lavorata") or d.get("quante", 0) == 0:
                    ultimo = max(ultimo, d.get("fino_a_id", 0))
    return ultimo


def _pseudonimi(conosciuti) -> dict:
    nomi = dict(FISSI)
    lettere = iter(_LETTERE[len(casa.PERSONE):])
    for nome in sorted(conosciuti):
        n = nome.strip().lower()
        if n and n != "janice" and n not in nomi:
            nomi[n] = f"persona {next(lettere, 'Z')}"
    return nomi


def pseudonimizza(testo: str, nomi: dict) -> str:
    for nome in sorted(nomi, key=len, reverse=True):
        testo = re.sub(rf"\b{re.escape(nome)}\b", nomi[nome], testo, flags=re.I)
    return testo


def segna_lavorata(giorno: str):
    """Il giro della notte ha finito: le voci di quell'esportazione non escono più."""
    with open(REGISTRO, "a", encoding="utf-8") as f:
        righe = [json.loads(r) for r in open(REGISTRO, encoding="utf-8") if r.strip()]
        fatte = [r for r in righe if os.path.basename(r.get("file", "")).startswith(giorno)]
        if fatte:
            f.write(json.dumps({**fatte[-1], "ora": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                                "lavorata": True}, ensure_ascii=False) + "\n")
    print(f"esportazione del {giorno} segnata come lavorata" if fatte else f"nessuna esportazione del {giorno}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) == 3 and sys.argv[1] == "--lavorata":
        return segna_lavorata(sys.argv[2])
    oggi = datetime.date.today().isoformat()
    voci = []
    da = _ultimo_id()
    fino_a = da
    from ..memoria import postgres
    from ..uscita import nomi_di_persone
    from psycopg.rows import tuple_row
    postgres.avvia()
    nomi = _pseudonimi(nomi_di_persone())                 # anche i nomi conosciuti solo come ospiti, per nasconderli
    # Le voci escono solo dalla base principale (gli ospiti non escono mai), letta in sola lettura.
    with postgres.connetti(postgres.nomi_basi()[0], sola_lettura=True) as db:
        db.row_factory = tuple_row
        righe = db.execute("""
            SELECT t.id, t.spazio, t.testo, t.valida_da, a.nome
            FROM testimonianze t JOIN esistenti a ON a.id = t.autore
            WHERE t.testo LIKE '[da migliorare%%' AND t.superata_da IS NULL AND t.id > %s
              AND t.spazio = ANY(%s)
            ORDER BY t.id""", (da, list(SPAZI))).fetchall()
    for i, spazio, testo, quando, autore in righe:
        voci.append({"n": len(voci) + 1, "quando": quando[:10], "spazio": "personale" if spazio != "comune" else "comune",
                     "detto_da": pseudonimizza(autore, nomi), "testo": pseudonimizza(testo, nomi)})
        fino_a = max(fino_a, i)
    os.makedirs(USCITE, exist_ok=True)
    file = os.path.join(USCITE, f"{oggi}.json")
    contenuto = json.dumps({"data": oggi, "voci": voci}, ensure_ascii=False, indent=2)
    with open(file, "w", encoding="utf-8") as f:
        f.write(contenuto)
    riga = {"ora": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "cosa": "cose da migliorare, pseudonimizzate",
            "per_chi": PER_CHI, "spazi": list(SPAZI), "quante": len(voci), "file": os.path.relpath(file, QUI),
            "impronta_sha256": hashlib.sha256(contenuto.encode()).hexdigest(), "da_id": da, "fino_a_id": fino_a}
    with open(REGISTRO, "a", encoding="utf-8") as f:
        f.write(json.dumps(riga, ensure_ascii=False) + "\n")
    print(f"esportate {len(voci)} cose da migliorare in {file}")


if __name__ == "__main__":
    main()
