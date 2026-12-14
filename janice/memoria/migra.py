# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Porta la memoria di prima (SQLite + sqlite-vec, dati\\memoria.db) in Postgres, senza perdere niente.

  python -m janice postgres migra            copia, controlla, poi mette da parte memoria.db
  python -m janice postgres migra --prova    copia e controlla, ma lascia memoria.db dov'è

Si copia tutto con i numeri originali: ciò che esiste, episodi (con riassunto, coda della notte, rilettura),
partecipanti, battute, testimonianze (anche superate, con chi le ha superate, e delicate), riflessioni con le loro
fonti, tratti con i loro motivi. I significati non si ricalcolano: si copiano i vettori così come sono.
Lo spazio ospiti va nella sua base, con i numeri spostati di postgres.OSPITI_DA (episodio 5 -> 1000000005).

Prima di scrivere: le basi di arrivo devono essere vuote. Dopo: si confrontano, tabella per tabella e riga per riga,
la memoria di prima e quella nuova. Se qualcosa non torna non si mette da parte niente.

Per tornare indietro: memoria.db resta intero, rinominato in memoria.db.migrata-a-postgres-<ora>; basta ridargli il
nome memoria.db e usare la versione del codice di prima della migrazione.
"""
from __future__ import annotations

import argparse
import datetime
import os
import sqlite3
import sys

import numpy as np

from .. import casa
from . import postgres
from .memoria import vettore

ORIGINE = casa.dati("memoria.db")

# tabella -> colonne copiate così come sono (i numeri si spostano per gli ospiti)
COLONNE = {
    "esistenti": ("id", "spazio", "tipo", "nome", "descrizione", "creato"),
    "episodi": ("id", "spazio", "inizio", "fine", "canale", "stanza", "riassunto", "da_rileggere", "riletto"),
    "partecipanti": ("episodio", "esistente", "certezza"),
    "battute": ("id", "episodio", "n", "chi", "ora", "testo", "lingua"),
    "testimonianze": ("id", "spazio", "tipo", "autore", "soggetto", "testo", "episodio", "battuta", "valida_da",
                      "superata_da", "superata_per", "delicato"),
    "fonti_riflessione": ("riflessione", "fonte"),
    "tratti": ("id", "spazio", "persona", "testo", "origine", "valida_da", "superata_da"),
    "motivi_tratto": ("tratto", "testimonianza"),
}
NUMERI = {"id", "episodio", "esistente", "chi", "autore", "soggetto", "battuta", "superata_per", "riflessione", "fonte",
          "persona", "tratto", "testimonianza"}
ORDINE = tuple(COLONNE)          # l'ordine rispetta i collegamenti


def _apri_origine(percorso):
    import sqlite_vec
    s = sqlite3.connect(f"file:{percorso}?mode=ro", uri=True)
    s.row_factory = sqlite3.Row
    s.enable_load_extension(True)
    sqlite_vec.load(s)
    s.enable_load_extension(False)
    return s


def _colonne_sqlite(s, t):
    return {r[1] for r in s.execute(f"PRAGMA table_info({t})")}


def leggi_origine(s) -> dict[str, list[dict]]:
    """Tutte le righe della memoria di prima, con i vettori."""
    righe = {}
    for t, cols in COLONNE.items():
        presenti = _colonne_sqlite(s, t)
        sel = ", ".join(c if c in presenti else f"NULL AS {c}" for c in cols)
        righe[t] = [dict(r) for r in s.execute(f"SELECT {sel} FROM {t} ORDER BY 1")]
    for r in righe["testimonianze"]:
        r["delicato"] = bool(r["delicato"])
    vt = {r[0]: np.frombuffer(r[1], np.float32) for r in s.execute("SELECT rowid, embedding FROM significati_testimonianze")}
    ve = {r[0]: np.frombuffer(r[1], np.float32) for r in s.execute("SELECT rowid, embedding FROM significati_episodi")}
    for r in righe["testimonianze"]:
        r["significato"] = vt.get(r["id"])
    for r in righe["episodi"]:
        r["significato"] = ve.get(r["id"])
    return righe


def dividi(righe) -> tuple[dict, dict]:
    """(principale, ospiti): ogni riga nella base del suo spazio; quelle degli ospiti con i numeri spostati."""
    sp = lambda t: {r["id"]: r["spazio"] for r in righe[t]}
    spazio_di = {"esistenti": sp("esistenti"), "episodi": sp("episodi"), "testimonianze": sp("testimonianze"),
                 "tratti": sp("tratti")}
    spazio_di["battute"] = {r["id"]: spazio_di["episodi"][r["episodio"]] for r in righe["battute"]}
    dove = {   # tabella -> come si trova lo spazio di una riga
        "esistenti": lambda r: r["spazio"], "episodi": lambda r: r["spazio"], "testimonianze": lambda r: r["spazio"],
        "tratti": lambda r: r["spazio"], "battute": lambda r: spazio_di["episodi"][r["episodio"]],
        "partecipanti": lambda r: spazio_di["episodi"][r["episodio"]],
        "fonti_riflessione": lambda r: spazio_di["testimonianze"][r["riflessione"]],
        "motivi_tratto": lambda r: spazio_di["tratti"][r["tratto"]],
    }
    # a quale tabella punta ogni colonna numerata, per controllare che nessun collegamento attraversi le basi
    punta = {"episodio": "episodi", "esistente": "esistenti", "chi": "esistenti", "autore": "esistenti",
             "soggetto": "esistenti", "battuta": "battute", "superata_per": "testimonianze", "riflessione": "testimonianze",
             "fonte": "testimonianze", "persona": "esistenti", "tratto": "tratti", "testimonianza": "testimonianze"}
    casa_, ospiti = {t: [] for t in ORDINE}, {t: [] for t in ORDINE}
    for t in ORDINE:
        for r in righe[t]:
            o = dove[t](r) == "ospiti"
            for c, v in r.items():
                if c in punta and v is not None and (spazio_di[punta[c]][v] == "ospiti") != o:
                    raise SystemExit(f"{t} {r.get('id', '')}: {c}={v} collega gli ospiti a un altro spazio. Non migro.")
            if o:
                r = {c: (v + postgres.OSPITI_DA if c in NUMERI and v is not None else v) for c, v in r.items()}
            (ospiti if o else casa_)[t].append(r)
    return casa_, ospiti


def scrivi(db, righe: dict, ospiti: bool):
    with db.transaction():
        for t in ORDINE:
            cols = list(COLONNE[t]) + (["significato"] if t in ("episodi", "testimonianze") else [])
            dopo = t == "testimonianze"          # superata_per punta a testimonianze: si scrive dopo
            for r in righe[t]:
                valori = [r[c] for c in COLONNE[t]]
                if dopo:
                    valori[COLONNE[t].index("superata_per")] = None
                if "significato" in cols:
                    valori.append(None if r["significato"] is None else vettore(r["significato"]))
                segni = ", ".join(["%s"] * len(COLONNE[t]) + (["%s::vector"] if "significato" in cols else []))
                db.execute(f"INSERT INTO {t} ({', '.join(cols)}) OVERRIDING SYSTEM VALUE VALUES ({segni})"
                           if "id" in cols else f"INSERT INTO {t} ({', '.join(cols)}) VALUES ({segni})", valori)
            if dopo:
                for r in righe[t]:
                    if r["superata_per"] is not None:
                        db.execute("UPDATE testimonianze SET superata_per=%s WHERE id=%s", (r["superata_per"], r["id"]))
        postgres.riallinea_numeri(db, ospiti)


def leggi_postgres(db) -> dict[str, list[dict]]:
    righe = {}
    for t, cols in COLONNE.items():
        extra = ", significato::text AS significato" if t in ("episodi", "testimonianze") else ""
        righe[t] = db.execute(f"SELECT {', '.join(cols)}{extra} FROM {t} ORDER BY 1, 2").fetchall()
        for r in righe[t]:
            if "significato" in r and r["significato"] is not None:
                r["significato"] = np.array([float(x) for x in r["significato"].strip("[]").split(",")], np.float32)
    return righe


def confronta(attese: dict, trovate: dict, nome: str) -> list[str]:
    """Riga per riga, colonna per colonna; i vettori numero per numero."""
    errori = []
    for t in ORDINE:
        a, b = attese[t], trovate[t]
        chiave = lambda r: tuple(r[c] for c in COLONNE[t][:2])
        a, b = sorted(a, key=chiave), sorted(b, key=chiave)
        if len(a) != len(b):
            errori.append(f"{nome}.{t}: {len(a)} righe attese, {len(b)} trovate")
            continue
        for x, y in zip(a, b):
            for c in x:
                vx, vy = x[c], y[c]
                if c == "significato":
                    if (vx is None) != (vy is None) or (vx is not None and not np.array_equal(vx, vy)):
                        errori.append(f"{nome}.{t} {x.get('id')}: significato diverso")
                elif vx != vy:
                    errori.append(f"{nome}.{t} {x.get('id')}: {c} {vx!r} -> {vy!r}")
    return errori


def conta(righe) -> dict:
    return {t: len(v) for t, v in righe.items()}


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="python -m janice postgres migra")
    ap.add_argument("--prova", action="store_true", help="non mette da parte memoria.db")
    ap.add_argument("--origine", default=ORIGINE)
    ap.add_argument("--base", default=None, help="nome della base principale (per il collaudo)")
    a = ap.parse_args(argv)
    if not os.path.exists(a.origine):
        print(f"Niente da migrare: {a.origine} non c'è.")
        return 0
    postgres.avvia()
    principale, nome_ospiti = postgres.nomi_basi(a.base)
    dbc, dbo = postgres.connetti(principale), postgres.connetti(nome_ospiti, ospiti=True)
    for db, n in ((dbc, principale), (dbo, nome_ospiti)):
        piene = [t for t in ORDINE if db.execute(f"SELECT EXISTS (SELECT 1 FROM {t}) AS e").fetchone()["e"]]
        if piene:
            print(f"La base {n} non è vuota ({', '.join(piene)}): non migro sopra a dati che ci sono già.")
            return 1
    s = _apri_origine(a.origine)
    tutte = leggi_origine(s)
    s.close()
    print("Memoria di prima:", conta(tutte))
    casa_, ospiti = dividi(tutte)
    scrivi(dbc, casa_, False)
    scrivi(dbo, ospiti, True)
    print(f"Scritto in {principale}:", conta(casa_))
    print(f"Scritto in {nome_ospiti}:", conta(ospiti))

    # Controllo: si rilegge l'origine da capo e si confronta con ciò che c'è ora in Postgres.
    s = _apri_origine(a.origine)
    attese_c, attese_o = dividi(leggi_origine(s))
    s.close()
    errori = confronta(attese_c, leggi_postgres(dbc), principale) + confronta(attese_o, leggi_postgres(dbo), nome_ospiti)
    dbc.close(), dbo.close()
    if errori:
        print(f"{len(errori)} differenze: memoria.db resta dov'è.")
        for e in errori[:30]:
            print("  ", e)
        return 1
    print("Controllo riga per riga: tutto uguale, vettori compresi.")
    if not a.prova:
        dest = f"{a.origine}.migrata-a-postgres-{datetime.datetime.now():%Y-%m-%dT%H%M%S}"
        os.replace(a.origine, dest)
        print(f"memoria.db messa da parte: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
