# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Porta nella memoria di Janice i ricordi di un'altra memoria con lo stesso schema (per esempio quella delle prove).

Si costruisce sopra ciò che c'è, senza distruggere.
Si copiano ciò che esiste, episodi, partecipanti, battute, testimonianze (anche quelle superate), riflessioni e tratti,
con le loro date originali. I significati si ricalcolano con il modello della casa. La memoria di partenza non si tocca.
Un episodio già importato (stesso spazio, inizio e canale) si salta: si può rilanciare senza doppioni.

  python -m janice importa-memoria <memoria.db da importare>
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys

from .memoria import FILE_DB, Memoria, adesso


def importa(sorgente: str, destinazione: str = FILE_DB, stampa=print) -> dict:
    if os.path.abspath(sorgente) == os.path.abspath(destinazione):
        raise SystemExit("La memoria da importare è la stessa di Janice.")
    if os.path.exists(destinazione):
        copia = destinazione + ".prima-importazione-" + adesso()[:19].replace(":", "")
        shutil.copy2(destinazione, copia)
        stampa(f"Copia di sicurezza: {copia}")
    s = sqlite3.connect(f"file:{sorgente}?mode=ro", uri=True)
    s.row_factory = sqlite3.Row
    m = Memoria(destinazione)
    d = m.db
    conta = dict(episodi=0, battute=0, testimonianze=0, tratti=0, saltati=0)

    esistenti = {}                                    # id vecchio -> id nuovo
    for r in s.execute("SELECT * FROM esistenti"):
        trovato = d.execute("SELECT id FROM esistenti WHERE spazio=? AND tipo=? AND nome=?",
                            (r["spazio"], r["tipo"], r["nome"])).fetchone()
        esistenti[r["id"]] = trovato[0] if trovato else d.execute(
            "INSERT INTO esistenti (spazio, tipo, nome, descrizione, creato) VALUES (?,?,?,?,?)",
            (r["spazio"], r["tipo"], r["nome"], r["descrizione"], r["creato"])).lastrowid

    episodi, battute = {}, {}
    for r in s.execute("SELECT * FROM episodi ORDER BY id"):
        if d.execute("SELECT 1 FROM episodi WHERE spazio=? AND inizio=? AND canale=?",
                     (r["spazio"], r["inizio"], r["canale"])).fetchone():
            conta["saltati"] += 1
            continue
        e = d.execute("INSERT INTO episodi (spazio, inizio, fine, canale, stanza) VALUES (?,?,?,?,?)",
                      (r["spazio"], r["inizio"], r["fine"], r["canale"], r["stanza"])).lastrowid
        episodi[r["id"]] = e
        conta["episodi"] += 1
        for p in s.execute("SELECT * FROM partecipanti WHERE episodio=?", (r["id"],)):
            d.execute("INSERT OR IGNORE INTO partecipanti VALUES (?,?,?)", (e, esistenti[p["esistente"]], p["certezza"]))
        for b in s.execute("SELECT * FROM battute WHERE episodio=? ORDER BY n", (r["id"],)):
            n = d.execute("INSERT INTO battute (episodio, n, chi, ora, testo, lingua) VALUES (?,?,?,?,?,?)",
                          (e, b["n"], esistenti[b["chi"]], b["ora"], b["testo"], b["lingua"])).lastrowid
            d.execute("INSERT INTO parole_battute (rowid, testo) VALUES (?,?)", (n, b["testo"]))
            battute[b["id"]] = n
            conta["battute"] += 1

    testimonianze = {}
    righe = [t for t in s.execute("SELECT * FROM testimonianze ORDER BY id")
             if (t["episodio"] is None or t["episodio"] in episodi) and not d.execute(
                 "SELECT 1 FROM testimonianze WHERE spazio=? AND testo=? AND valida_da=?",
                 (t["spazio"], t["testo"], t["valida_da"])).fetchone()]
    vettori = m.sig([t["testo"] for t in righe]) if righe else []
    for t, v in zip(righe, vettori):
        n = d.execute("""INSERT INTO testimonianze (spazio, tipo, autore, soggetto, testo, episodio, battuta, valida_da, superata_da)
                         VALUES (?,?,?,?,?,?,?,?,?)""",
                      (t["spazio"], t["tipo"], esistenti[t["autore"]], esistenti.get(t["soggetto"]), t["testo"],
                       episodi.get(t["episodio"]), battute.get(t["battuta"]), t["valida_da"], t["superata_da"])).lastrowid
        d.execute("INSERT INTO parole_testimonianze (rowid, testo) VALUES (?,?)", (n, t["testo"]))
        d.execute("INSERT INTO significati_testimonianze (rowid, embedding) VALUES (?,?)", (n, v.tobytes()))
        testimonianze[t["id"]] = n
        conta["testimonianze"] += 1
    for t in righe:                                   # chi ha superato chi, dopo che ci sono tutte
        if t["superata_per"] in testimonianze:
            d.execute("UPDATE testimonianze SET superata_per=? WHERE id=?", (testimonianze[t["superata_per"]], testimonianze[t["id"]]))
    for f in s.execute("SELECT * FROM fonti_riflessione"):
        if f["riflessione"] in testimonianze and f["fonte"] in testimonianze:
            d.execute("INSERT OR IGNORE INTO fonti_riflessione VALUES (?,?)", (testimonianze[f["riflessione"]], testimonianze[f["fonte"]]))

    for r in s.execute("SELECT * FROM tratti"):
        if d.execute("SELECT 1 FROM tratti WHERE spazio=? AND testo=? AND valida_da=?",
                     (r["spazio"], r["testo"], r["valida_da"])).fetchone():
            continue
        n =d.execute("INSERT INTO tratti (spazio, persona, testo, origine, valida_da, superata_da) VALUES (?,?,?,?,?,?)",
                      (r["spazio"], esistenti.get(r["persona"]), r["testo"], r["origine"], r["valida_da"], r["superata_da"])).lastrowid
        conta["tratti"] += 1
        for mt in s.execute("SELECT * FROM motivi_tratto WHERE tratto=?", (r["id"],)):
            if mt["testimonianza"] in testimonianze:
                d.execute("INSERT OR IGNORE INTO motivi_tratto VALUES (?,?)", (n, testimonianze[mt["testimonianza"]]))
    d.commit()
    s.close()
    return conta


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(importa(sys.argv[1]))
