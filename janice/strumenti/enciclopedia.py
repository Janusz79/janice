# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Enciclopedia: trova su Wikipedia il passaggio che risponde alla domanda, non solo l'inizio della voce.

Come funziona:
  1. la ricerca nel testo di Wikipedia (CirrusSearch, non solo i titoli) dà le voci che contengono le parole cercate;
  2. di ogni voce si scarica il testo intero (TextExtracts, testo semplice con i titoli delle sezioni);
  3. in casa il testo si divide in pezzi (sezione per sezione, qualche paragrafo per pezzo) e si conserva
     in dati/enciclopedia.db, con le parole indicizzate (FTS5);
  4. i pezzi si ordinano per parole (BM25) e per significato (multilingual-e5-small, lo stesso modello della
     memoria, sul processore), uniti per posizione; i vettori si calcolano solo per i pezzi candidati e restano
     nell'archivio, così la volta dopo sono già pronti;
  5. al modello arrivano i pezzi migliori, con voce e sezione, dentro la cornice del testo che viene da fuori.

L'archivio è una copia di casa: una ricerca già fatta e voci scaricate da meno di VALIDITA giorni non escono di nuovo.
Le richieste escono solo dal blocco 8 (uscita.esci), con il registro. La fonte è sostituibile: cerca_voci() e
testo_voce() sono i soli punti che sanno di Wikipedia in rete (un domani: un file Kiwix in locale).
"""
from __future__ import annotations

import datetime
import json
import re
import sqlite3
import threading
import urllib.parse

import numpy as np

from .. import casa, uscita

VALIDITA = 30                    # giorni prima di riscaricare una voce o rifare una ricerca
VOCI = 3                         # voci lette per domanda
PEZZO = 700                      # caratteri circa per pezzo
CANDIDATI = 40                   # pezzi scelti per parole, prima di guardare il significato
RISPOSTA = 3                     # pezzi che arrivano al modello
MASSIMO_TESTO = 2800             # caratteri al massimo dentro la cornice
# Sezioni senza contenuto utile per rispondere.
SALTA = {"note", "bibliografia", "voci correlate", "collegamenti esterni", "altri progetti", "fonti", "riferimenti",
         "filmografia essenziale", "references", "see also", "external links", "further reading",
         "notes", "bibliography", "sources", "citations", "footnotes"}
INIZIO = {"it": "Introduzione", "en": "Introduction"}
VUOTE = {"il", "lo", "la", "i", "gli", "le", "di", "a", "da", "in", "con", "su", "per", "tra", "fra", "e", "o", "che",
         "un", "una", "uno", "è", "mi", "ti", "si", "ci", "del", "della", "dei", "delle", "al", "alla", "non", "ma",
         "chi", "cosa", "come", "quando", "dove", "quanti", "quante", "quanto", "quale", "quali", "perché", "sono",
         "era", "fu", "ha", "dove", "anno", "anni", "hanno", "dello", "degli", "nel", "nella", "nei", "sul", "sulla", "dimmi", "sai",
         "the", "of", "and", "what", "who", "when", "where", "how", "many", "much", "is", "was", "are", "did", "does"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS voci (id INTEGER PRIMARY KEY, lingua TEXT NOT NULL, titolo TEXT NOT NULL,
    revisione INTEGER, scaricata TEXT NOT NULL, UNIQUE (lingua, titolo));
CREATE TABLE IF NOT EXISTS pezzi (id INTEGER PRIMARY KEY, voce INTEGER NOT NULL REFERENCES voci(id) ON DELETE CASCADE,
    ordine INTEGER NOT NULL, sezione TEXT NOT NULL, testo TEXT NOT NULL, vettore BLOB);
CREATE INDEX IF NOT EXISTS pezzi_voce ON pezzi (voce, ordine);
CREATE VIRTUAL TABLE IF NOT EXISTS parole_pezzi USING fts5 (sezione, testo, tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS ricerche (lingua TEXT NOT NULL, testo TEXT NOT NULL, titoli TEXT NOT NULL, fatta TEXT NOT NULL,
    PRIMARY KEY (lingua, testo));
"""

_sig = None          # il modello dei significati; il collaudo può metterne uno suo


def _significati():
    global _sig
    if _sig is None:
        from ..memoria.memoria import modello_condiviso
        _sig = modello_condiviso()
    return _sig


def _db() -> sqlite3.Connection:
    c = sqlite3.connect(casa.dati("enciclopedia.db"))
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.executescript(SCHEMA)
    return c


def _oggi() -> str:
    return datetime.date.today().isoformat()


def _fresca(data: str) -> bool:
    return (datetime.date.today() - datetime.date.fromisoformat(data[:10])).days < VALIDITA


def parole(testo: str) -> list[str]:
    return [p for p in re.findall(r"\w+", testo.lower()) if p not in VUOTE and len(p) > 1][:12]


# ---------------------------------------------------------------------- la fonte (Wikipedia in rete)

def _api(lingua: str, parametri: dict, *, spazio, domanda, causa) -> dict:
    url = f"https://{lingua}.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {**parametri, "format": "json", "formatversion": 2})
    return uscita.esci(url, spazio=spazio, strumento="cerca_enciclopedia", domanda=domanda, causa=causa)


def cerca_voci(testo: str, lingua: str, quante: int, **uscita_) -> list[str]:
    """I titoli delle voci che contengono le parole cercate, dalla ricerca nel testo di Wikipedia."""
    r = _api(lingua, {"action": "query", "list": "search", "srsearch": testo, "srlimit": quante + 2, "srprop": ""},
             domanda=testo, **uscita_)
    titoli = [x["title"] for x in (r.get("query") or {}).get("search") or []]
    return [t for t in titoli if "(disambigua)" not in t and "(disambiguation)" not in t][:quante]


def testo_voce(titolo: str, lingua: str, **uscita_) -> tuple[str, int | None, str]:
    """Il testo intero di una voce, in chiaro, con i titoli delle sezioni come == Titolo ==."""
    parametri = {"action": "query", "prop": "extracts|info|pageprops", "ppprop": "disambiguation", "explaintext": 1,
                 "exsectionformat": "wiki", "redirects": 1, "titles": titolo}
    try:
        r = _api(lingua, parametri, domanda=titolo, **uscita_)
    except uscita.UscitaRifiutata as e:
        if "troppo grande" not in str(e):
            raise
        # voce più lunga del limite del blocco 8 (uscita.json, massimi_kb): si legge solo l'inizio
        r = _api(lingua, {**parametri, "exintro": 1}, domanda=titolo, **uscita_)
    pagine = (r.get("query") or {}).get("pages") or []
    if not pagine or pagine[0].get("missing") or "disambiguation" in (pagine[0].get("pageprops") or {}):
        return "", None, titolo
    p = pagine[0]
    return p.get("extract") or "", p.get("lastrevid"), p.get("title", titolo)


# ---------------------------------------------------------------------- in casa

def dividi(testo: str, lingua: str = "it") -> list[tuple[str, str]]:
    """(sezione, testo) per ogni pezzo: qualche paragrafo della stessa sezione, attorno a PEZZO caratteri."""
    pezzi, titoli, buono, corrente = [], [INIZIO.get(lingua, INIZIO["it"])], True, ""

    def chiudi():
        nonlocal corrente
        if corrente.strip() and buono:
            pezzi.append((" › ".join(titoli), corrente.strip()))
        corrente = ""

    for riga in testo.splitlines():
        riga = riga.strip()
        if not riga:
            continue
        m = re.fullmatch(r"(={2,6})\s*(.+?)\s*\1", riga)
        if m:
            chiudi()
            livello = len(m.group(1)) - 1            # == è il livello 1
            titoli = titoli[:livello - 1]
            titoli.append(m.group(2))
            buono = titoli[0].lower() not in SALTA
            continue
        frasi = [riga] if len(riga) <= PEZZO * 1.3 else re.split(r"(?<=[.!?;])\s+", riga)
        for f in frasi:
            if corrente and len(corrente) + len(f) > PEZZO:
                chiudi()
            corrente += (" " if corrente else "") + f
    chiudi()
    return pezzi


def _salva_voce(db, lingua, titolo, revisione, testo) -> int:
    with db:
        vecchia = db.execute("SELECT id FROM voci WHERE lingua=? AND titolo=?", (lingua, titolo)).fetchone()
        if vecchia:
            for (i,) in db.execute("SELECT id FROM pezzi WHERE voce=?", (vecchia["id"],)).fetchall():
                db.execute("DELETE FROM parole_pezzi WHERE rowid=?", (i,))
            db.execute("DELETE FROM pezzi WHERE voce=?", (vecchia["id"],))
            db.execute("UPDATE voci SET revisione=?, scaricata=? WHERE id=?", (revisione, _oggi(), vecchia["id"]))
            voce = vecchia["id"]
        else:
            voce = db.execute("INSERT INTO voci (lingua, titolo, revisione, scaricata) VALUES (?,?,?,?)",
                              (lingua, titolo, revisione, _oggi())).lastrowid
        for n, (sezione, t) in enumerate(dividi(testo, lingua)):
            i = db.execute("INSERT INTO pezzi (voce, ordine, sezione, testo) VALUES (?,?,?,?)", (voce, n, sezione, t)).lastrowid
            db.execute("INSERT INTO parole_pezzi (rowid, sezione, testo) VALUES (?,?,?)", (i, sezione, t))
    return voce


def _voce(db, titolo, lingua, **uscita_) -> int | None:
    """L'id della voce nell'archivio; si scarica se manca o è vecchia."""
    r = db.execute("SELECT id, scaricata FROM voci WHERE lingua=? AND titolo=?", (lingua, titolo)).fetchone()
    if r and _fresca(r["scaricata"]):
        return r["id"]
    testo, revisione, titolo_vero = testo_voce(titolo, lingua, **uscita_)
    if not testo.strip():
        return None
    return _salva_voce(db, lingua, titolo_vero, revisione, testo)


def _consulta(db, testo, lingua, **uscita_) -> tuple[list[str], bool]:
    """I titoli per una ricerca: dall'archivio se è recente, se no da Wikipedia. Dice anche se è uscita."""
    chiave = " ".join(parole(testo)) or testo.lower().strip()
    r = db.execute("SELECT titoli, fatta FROM ricerche WHERE lingua=? AND testo=?", (lingua, chiave)).fetchone()
    if r and _fresca(r["fatta"]):
        return json.loads(r["titoli"]), False
    titoli = cerca_voci(testo, lingua, VOCI, **uscita_)
    with db:
        db.execute("INSERT OR REPLACE INTO ricerche VALUES (?,?,?,?)", (lingua, chiave, json.dumps(titoli, ensure_ascii=False), _oggi()))
    return titoli, True


def _esatta(db, argomento, lingua, **uscita_) -> tuple[list[str], bool]:
    """La voce che si chiama come l'argomento (anche attraverso un rinvio); se non c'è o è una disambigua, la prima
    trovata dalla ricerca. Il titolo vero si ricorda tra le ricerche, con la chiave «=argomento»."""
    chiave = "=" + argomento.lower().strip()
    r = db.execute("SELECT titoli, fatta FROM ricerche WHERE lingua=? AND testo=?", (lingua, chiave)).fetchone()
    if r and _fresca(r["fatta"]):
        return json.loads(r["titoli"]), False
    testo, revisione, titolo = testo_voce(argomento, lingua, **uscita_)
    if testo.strip():
        _salva_voce(db, lingua, titolo, revisione, testo)
        titoli = [titolo]
    else:
        titoli = cerca_voci(argomento, lingua, 1, **uscita_)
    with db:
        db.execute("INSERT OR REPLACE INTO ricerche VALUES (?,?,?,?)", (lingua, chiave, json.dumps(titoli, ensure_ascii=False), _oggi()))
    return titoli, True


def _fts(parole_: list[str]) -> str:
    """Le parole per FTS5, con un prefisso al posto della desinenza (abitanti → abitan*, morto → mor*: prende anche
    abitante, morì, morte). Grossolano, ma le parole scelgono solo i candidati: l'ordine lo dà il significato."""
    termini = []
    for p in parole_:
        p = re.sub(r"[^\w]", "", p)
        if not p:
            continue
        termini.append(f'"{p[:max(3, len(p) - 2)]}"*' if len(p) >= 5 else f'"{p}"')
    return " OR ".join(termini)


def migliori(db, voci: list[int], domanda: str, argomento: str = "", quante=RISPOSTA) -> list[dict]:
    """I pezzi delle voci indicate più adatti alla domanda: per parole e per significato, uniti per posizione."""
    if not voci:
        return []
    segnaposto = ",".join("?" * len(voci))
    candidati: dict[int, float] = {}
    # Le parole dell'argomento (Bologna) stanno in tutta la voce e non aiutano a scegliere il pezzo: contano le altre.
    chiave = [p for p in parole(domanda) if p not in set(parole(argomento))] or parole(domanda)
    q = _fts(chiave)
    if q:
        righe = db.execute(f"""SELECT p.id FROM parole_pezzi f JOIN pezzi p ON p.id = f.rowid
                               WHERE parole_pezzi MATCH ? AND p.voce IN ({segnaposto}) ORDER BY f.rank LIMIT ?""",
                           (q, *voci, CANDIDATI)).fetchall()
        for i, (pid,) in enumerate(righe):
            candidati[pid] = 1 / (10 + i)
    # l'inizio di ogni voce è sempre candidato: lì stanno le definizioni e i numeri principali; e lo sono i pezzi che
    # hanno già il vettore (calcolato per domande precedenti o dopo, con calma: completa())
    for v in voci:
        for (pid,) in db.execute("SELECT id FROM pezzi WHERE voce=? AND (ordine < 2 OR vettore IS NOT NULL)", (v,)):
            candidati.setdefault(pid, 0.0)
    if not candidati:
        return []
    ids = list(candidati)
    righe = {r["id"]: r for r in db.execute(
        f"""SELECT p.id, p.voce, p.ordine, p.sezione, p.testo, p.vettore, v.titolo FROM pezzi p JOIN voci v ON v.id = p.voce
            WHERE p.id IN ({",".join("?" * len(ids))})""", ids)}
    mancano = [i for i in ids if righe[i]["vettore"] is None]
    sig = _significati()
    vettori = {i: np.frombuffer(righe[i]["vettore"], np.float32) for i in ids if righe[i]["vettore"] is not None}
    if mancano:
        nuovi = sig([f"{righe[i]['titolo']}. {righe[i]['sezione']}. {righe[i]['testo']}" for i in mancano])
        with db:
            for i, v in zip(mancano, nuovi):
                vettori[i] = v
                db.execute("UPDATE pezzi SET vettore=? WHERE id=?", (v.tobytes(), i))
    d = sig([domanda], domanda=True)[0]
    vicini = sorted(ids, key=lambda i: -float(vettori[i] @ d))
    ordine_voce = {v: n for n, v in enumerate(voci)}
    # il significato pesa più delle parole: le parole scelgono i candidati, il significato li ordina
    punti = {i: candidati[i] + 1.5 / (10 + n) + 0.01 / (1 + ordine_voce[righe[i]["voce"]]) for n, i in enumerate(vicini)}
    scelti = sorted(ids, key=punti.get, reverse=True)[:quante]
    # e sempre l'inizio della voce principale: date di nascita e morte, abitanti, definizioni stanno quasi tutte lì,
    # e il modello dei significati piccolo non sempre lo mette avanti (misurato: «quando è morto Leonardo» → la madre)
    inizio = db.execute("SELECT id FROM pezzi WHERE voce=? ORDER BY ordine LIMIT 1", (voci[0],)).fetchone()
    if inizio and inizio[0] in righe and inizio[0] not in scelti:
        scelti.append(inizio[0])
    return [{"voce": righe[i]["titolo"], "sezione": righe[i]["sezione"], "testo": righe[i]["testo"],
             "somiglianza": round(float(vettori[i] @ d), 3)} for i in scelti]


def cerca(domanda: str, argomento: str = "", lingua: str = "it", *, spazio: str, causa: str | None = None) -> dict:
    """La ricerca intera. Restituisce {voci, pezzi, uscita}; solleva uscita.UscitaRifiutata se non si può uscire.

    Le voci: quella che si chiama come l'argomento (la voce di cui si parla); se non c'è, le prime VOCI trovate
    cercando nel testo di Wikipedia le parole della domanda («qual è il fiume più lungo d'Italia» → Italia)."""
    argomento = (argomento or "").strip()
    uscita_ = dict(spazio=spazio, causa=causa)
    db = _db()
    try:
        uscito = False
        titoli = []
        if argomento:
            titoli, uscito = _esatta(db, argomento, lingua, **uscita_)
        if not titoli:      # nessuna voce con quel nome: si cerca nel testo con tutte le parole della domanda
            altri, u = _consulta(db, " ".join(dict.fromkeys(parole(argomento) + parole(domanda))) or domanda, lingua, **uscita_)
            uscito |= u
            titoli = list(dict.fromkeys(titoli + altri[:VOCI - 1]))[:VOCI]
        voci = []
        for t in titoli:
            r = db.execute("SELECT id, scaricata FROM voci WHERE lingua=? AND titolo=?", (lingua, t)).fetchone()
            uscito |= not (r and _fresca(r["scaricata"]))
            v = _voce(db, t, lingua, **uscita_)
            if v is not None and v not in voci:
                voci.append(v)
        pezzi = migliori(db, voci, domanda, argomento)
    finally:
        db.close()
    if voci:
        threading.Thread(target=completa, args=(voci[0],), daemon=True).start()
    return {"voci": titoli, "pezzi": pezzi, "uscita": uscito}


_COMPLETA = threading.Lock()


def completa(voce: int, gruppo=16):
    """Calcola con calma i vettori che mancano ai pezzi di una voce, così le domande dopo la vedono tutta.
    Uno alla volta, a gruppi piccoli: il processore serve anche alla voce."""
    if not _COMPLETA.acquire(blocking=False):
        return
    try:
        db = _db()
        sig = _significati()
        while True:
            righe = db.execute("""SELECT p.id, p.sezione, p.testo, v.titolo FROM pezzi p JOIN voci v ON v.id = p.voce
                                  WHERE p.voce=? AND p.vettore IS NULL ORDER BY p.ordine LIMIT ?""", (voce, gruppo)).fetchall()
            if not righe:
                break
            vettori = sig([f"{r['titolo']}. {r['sezione']}. {r['testo']}" for r in righe])
            with db:
                for r, v in zip(righe, vettori):
                    db.execute("UPDATE pezzi SET vettore=? WHERE id=?", (v.tobytes(), r["id"]))
        db.close()
    except Exception:
        pass        # è solo un aiuto: alla prossima domanda i vettori mancanti si calcolano comunque
    finally:
        _COMPLETA.release()


def svuota():
    """Cancella l'archivio dell'enciclopedia (si ricrea da solo alla prossima domanda)."""
    with _db() as db:
        db.executescript("DELETE FROM pezzi; DELETE FROM parole_pezzi; DELETE FROM voci; DELETE FROM ricerche;")
