# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Porta nella memoria di Janice i ricordi di un'altra memoria SQLite con lo schema di prima (per esempio quella
delle prove, o una copia di sicurezza di memoria.db).

Si costruisce sopra ciò che c'è, senza distruggere.
Si copiano ciò che esiste, episodi (con riassunto), partecipanti, battute, testimonianze (anche quelle superate, e
delicate), riflessioni e tratti, con le loro date originali, ognuno nella base del suo spazio. I significati si
ricalcolano con il modello della casa. La memoria di partenza non si tocca. Un episodio già importato (stesso spazio,
inizio e canale) si salta: si può rilanciare senza doppioni. Prima di scrivere si fa una copia di sicurezza.

Per la memoria di prima di Janice (dati\\memoria.db) non serve: c'è python -m janice postgres migra, che tiene i
numeri e i vettori così come sono.

  python -m janice importa-memoria <memoria.db da importare>
"""
from __future__ import annotations

import sqlite3
import sys

from . import postgres
from .memoria import Memoria, vettore


def importa(sorgente: str, m: Memoria | None = None, stampa=print) -> dict:
    s = sqlite3.connect(f"file:{sorgente}?mode=ro", uri=True)
    s.row_factory = sqlite3.Row
    colonne = lambda t: {r[1] for r in s.execute(f"PRAGMA table_info({t})")}
    m = m or Memoria()
    stampa(f"Copia di sicurezza: {', '.join(postgres.copia('prima-importazione'))}")
    conta = dict(episodi=0, battute=0, testimonianze=0, tratti=0, saltati=0)
    col_ep, col_te = colonne("episodi"), colonne("testimonianze")

    esistenti = {}                                    # id vecchio -> id nuovo
    for r in s.execute("SELECT * FROM esistenti"):
        d = m._per_spazio(r["spazio"])
        trovato = d.execute("SELECT id FROM esistenti WHERE spazio=%s AND tipo=%s AND nome=%s",
                            (r["spazio"], r["tipo"], r["nome"])).fetchone()
        esistenti[r["id"]] = trovato["id"] if trovato else d.execute(
            "INSERT INTO esistenti (spazio, tipo, nome, descrizione, creato) VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (r["spazio"], r["tipo"], r["nome"], r["descrizione"], r["creato"])).fetchone()["id"]

    episodi, battute = {}, {}
    for r in s.execute("SELECT * FROM episodi ORDER BY id"):
        d = m._per_spazio(r["spazio"])
        if d.execute("SELECT 1 FROM episodi WHERE spazio=%s AND inizio=%s AND canale=%s",
                     (r["spazio"], r["inizio"], r["canale"])).fetchone():
            conta["saltati"] += 1
            continue
        riassunto = r["riassunto"] if "riassunto" in col_ep else None
        e = d.execute("""INSERT INTO episodi (spazio, inizio, fine, canale, stanza, riassunto, significato)
                         VALUES (%s,%s,%s,%s,%s,%s,%s::vector) RETURNING id""",
                      (r["spazio"], r["inizio"], r["fine"], r["canale"], r["stanza"], riassunto,
                       vettore(m.sig([riassunto])[0]) if riassunto else None)).fetchone()["id"]
        episodi[r["id"]] = e
        conta["episodi"] += 1
        for p in s.execute("SELECT * FROM partecipanti WHERE episodio=?", (r["id"],)):
            d.execute("INSERT INTO partecipanti VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (e, esistenti[p["esistente"]], p["certezza"]))
        for b in s.execute("SELECT * FROM battute WHERE episodio=? ORDER BY n", (r["id"],)):
            battute[b["id"]] = d.execute("INSERT INTO battute (episodio, n, chi, ora, testo, lingua) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                                         (e, b["n"], esistenti[b["chi"]], b["ora"], b["testo"], b["lingua"])).fetchone()["id"]
            conta["battute"] += 1

    testimonianze = {}
    righe = [t for t in s.execute("SELECT * FROM testimonianze ORDER BY id")
             if (t["episodio"] is None or t["episodio"] in episodi) and not m._per_spazio(t["spazio"]).execute(
                 "SELECT 1 FROM testimonianze WHERE spazio=%s AND testo=%s AND valida_da=%s",
                 (t["spazio"], t["testo"], t["valida_da"])).fetchone()]
    vettori = m.sig([t["testo"] for t in righe]) if righe else []
    for t, v in zip(righe, vettori):
        testimonianze[t["id"]] = m._per_spazio(t["spazio"]).execute(
            """INSERT INTO testimonianze (spazio, tipo, autore, soggetto, testo, episodio, battuta, valida_da, superata_da,
                                          delicato, significato)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector) RETURNING id""",
            (t["spazio"], t["tipo"], esistenti[t["autore"]], esistenti.get(t["soggetto"]), t["testo"],
             episodi.get(t["episodio"]), battute.get(t["battuta"]), t["valida_da"], t["superata_da"],
             bool(t["delicato"]) if "delicato" in col_te else False, vettore(v))).fetchone()["id"]
        conta["testimonianze"] += 1
    for t in righe:                                   # chi ha superato chi, dopo che ci sono tutte
        if t["superata_per"] in testimonianze:
            m._per_spazio(t["spazio"]).execute("UPDATE testimonianze SET superata_per=%s WHERE id=%s",
                                               (testimonianze[t["superata_per"]], testimonianze[t["id"]]))
    spazio_t = {t["id"]: t["spazio"] for t in righe}
    for f in s.execute("SELECT * FROM fonti_riflessione"):
        if f["riflessione"] in testimonianze and f["fonte"] in testimonianze:
            m._per_spazio(spazio_t[f["riflessione"]]).execute("INSERT INTO fonti_riflessione VALUES (%s,%s) ON CONFLICT DO NOTHING",
                                                              (testimonianze[f["riflessione"]], testimonianze[f["fonte"]]))

    for r in s.execute("SELECT * FROM tratti"):
        d = m._per_spazio(r["spazio"])
        if d.execute("SELECT 1 FROM tratti WHERE spazio=%s AND testo=%s AND valida_da=%s",
                     (r["spazio"], r["testo"], r["valida_da"])).fetchone():
            continue
        n = d.execute("""INSERT INTO tratti (spazio, persona, testo, origine, valida_da, superata_da)
                         VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                      (r["spazio"], esistenti.get(r["persona"]), r["testo"], r["origine"], r["valida_da"], r["superata_da"])).fetchone()["id"]
        conta["tratti"] += 1
        for mt in s.execute("SELECT * FROM motivi_tratto WHERE tratto=?", (r["id"],)):
            if mt["testimonianza"] in testimonianze:
                d.execute("INSERT INTO motivi_tratto VALUES (%s,%s) ON CONFLICT DO NOTHING", (n, testimonianze[mt["testimonianza"]]))
    s.close()
    return conta


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(importa(sys.argv[1]))
