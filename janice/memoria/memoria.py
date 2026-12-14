# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Memoria minima di Janice (passo 3 dell'architettura software): episodi e testimonianze.

PROVA in deroga (README, 12/12/2026): SQLite con sqlite-vec è il database della prova, non la scelta
di Janice, che resta alla fase fisica.

Il servizio conserva e cerca; non decide cosa ricordare (02-architettura.md, blocco 5): lo decide
l'orchestratore, che gli manda episodi e testimonianze già scelti.

Gira come servizio a sé, solo su 127.0.0.1, con chiamate dirette in JSON:
  POST /episodio/inizia   {spazio, canale, stanza, partecipanti:[{nome, tipo, certezza}]}  -> {episodio}
  POST /episodio/battuta  {episodio, chi, testo, lingua}                                    -> {battuta}
  POST /episodio/chiudi   {episodio}
  POST /episodio/leggi    {episodio}                                                         -> {battute:[...]}
  POST /testimonianza     {spazio, autore, soggetto, testo, episodio, battuta?}             -> {testimonianza}
  POST /supera            {id, da?, per?}       segna superata una testimonianza (non la cancella)
  POST /cerca             {testo, spazi:[...], quante}  -> {testimonianze:[{id, testo, autore, soggetto, ...}]}
  POST /cancella          {spazio, chi, episodio? | testimonianza?}  cancella davvero, solo il proprietario
  GET  /stato
La ricerca è mista: per significato (multilingual-e5-small su processore + sqlite-vec) e per parole
(FTS5), unite per posizione (reciprocal rank fusion). Solo testimonianze ancora valide.
"""
from __future__ import annotations

import datetime
import json
import os
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

QUI = os.path.dirname(os.path.abspath(__file__))
from .. import casa

MODELLI = casa.MODELLI_SIGNIFICATI
os.environ["HF_HUB_OFFLINE"] = "1"
FILE_DB = casa.dati("memoria.db")
PORTA = int(os.environ.get("JANICE_MEMORIA_PORTA", "8765"))
SPAZI = casa.SPAZI
DIM = 384
_NOMI_DI_CASA = {*casa.PERSONE, *(n.lower() for n in casa.nomi()), "janice"}


def adesso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


class Significati:
    """multilingual-e5-small in ONNX, sul processore. «query: » per ciò che si cerca, «passage: » per ciò che si conserva."""

    def __init__(self):
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer
        rep = "intfloat/multilingual-e5-small"
        self.tok = Tokenizer.from_file(hf_hub_download(rep, "onnx/tokenizer.json", cache_dir=MODELLI))
        self.tok.enable_truncation(256)
        self.tok.enable_padding()
        o = ort.SessionOptions()
        o.intra_op_num_threads = 2                     # lascia il processore alla voce
        self.s = ort.InferenceSession(hf_hub_download(rep, "onnx/model.onnx", cache_dir=MODELLI), o, providers=["CPUExecutionProvider"])
        self.ingressi = {i.name for i in self.s.get_inputs()}

    def __call__(self, testi: list[str], domanda=False) -> np.ndarray:
        enc = self.tok.encode_batch([("query: " if domanda else "passage: ") + t for t in testi])
        ids = np.array([e.ids for e in enc], np.int64)
        mask = np.array([e.attention_mask for e in enc], np.int64)
        x = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.ingressi:
            x["token_type_ids"] = np.zeros_like(ids)
        h = self.s.run(None, x)[0]                     # (n, lunghezza, 384)
        v = (h * mask[..., None]).sum(1) / mask.sum(1, keepdims=True)
        return (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)


class Memoria:
    def __init__(self, file_db=FILE_DB, significati=None):
        import sqlite_vec
        os.makedirs(os.path.dirname(file_db) or ".", exist_ok=True)
        self.db = sqlite3.connect(file_db, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.enable_load_extension(True)
        sqlite_vec.load(self.db)
        self.db.enable_load_extension(False)
        self.db.executescript(open(os.path.join(QUI, "schema.sql"), encoding="utf-8").read())
        self.db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS significati_testimonianze USING vec0(embedding float[{DIM}])")
        self._aggiorna_schema()
        self.db.commit()
        self.sig = significati or Significati()
        self.lock = threading.Lock()

    def _aggiorna_schema(self):
        """Colonne nate dopo (memoria delle conversazioni): si aggiungono
        a una memoria vecchia senza toccare ciò che c'è."""
        colonne = lambda t: {r[1] for r in self.db.execute(f"PRAGMA table_info({t})")}
        for nome, tipo in (("riassunto", "TEXT"), ("da_rileggere", "TEXT"), ("riletto", "TEXT")):
            if nome not in colonne("episodi"):
                self.db.execute(f"ALTER TABLE episodi ADD COLUMN {nome} {tipo}")
        if "delicato" not in colonne("testimonianze"):
            self.db.execute("ALTER TABLE testimonianze ADD COLUMN delicato INTEGER NOT NULL DEFAULT 0")
        self.db.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS significati_episodi USING vec0(embedding float[{DIM}])")

    # ------------------------------------------------------------------ ciò che esiste

    def esistente(self, spazio, nome, tipo="persona") -> int:
        nome = nome.strip()
        r = self.db.execute("SELECT id FROM esistenti WHERE spazio=? AND lower(nome)=lower(?)", (spazio, nome)).fetchone()
        if r:
            return r["id"]
        return self.db.execute("INSERT INTO esistenti (spazio, tipo, nome, creato) VALUES (?,?,?,?)",
                               (spazio, tipo, nome, adesso())).lastrowid

    # ------------------------------------------------------------------ episodi

    def inizia_episodio(self, spazio, canale="voce", stanza=None, partecipanti=()) -> int:
        assert spazio in SPAZI, spazio
        with self.lock, self.db:
            e = self.db.execute("INSERT INTO episodi (spazio, inizio, canale, stanza) VALUES (?,?,?,?)",
                                (spazio, adesso(), canale, stanza)).lastrowid
            for p in partecipanti:
                x = self.esistente(spazio, p["nome"], p.get("tipo", "persona"))
                self.db.execute("INSERT OR IGNORE INTO partecipanti VALUES (?,?,?)", (e, x, p.get("certezza", "non_verificata")))
            return e

    def battuta(self, episodio, chi, testo, lingua="it") -> int:
        with self.lock, self.db:
            sp = self._spazio_episodio(episodio)
            x = self.esistente(sp, chi, "janice" if chi.lower() == "janice" else "persona")
            n = self.db.execute("SELECT coalesce(max(n), 0) + 1 FROM battute WHERE episodio=?", (episodio,)).fetchone()[0]
            b = self.db.execute("INSERT INTO battute (episodio, n, chi, ora, testo, lingua) VALUES (?,?,?,?,?,?)",
                                (episodio, n, x, adesso(), testo, lingua)).lastrowid
            self.db.execute("INSERT INTO parole_battute (rowid, testo) VALUES (?,?)", (b, testo))
            return b

    def chiudi_episodio(self, episodio):
        with self.lock, self.db:
            self.db.execute("UPDATE episodi SET fine=? WHERE id=? AND fine IS NULL", (adesso(), episodio))

    def leggi_episodio(self, episodio) -> list[dict]:
        q = """SELECT b.id, b.n, e.nome AS chi, b.testo, b.ora FROM battute b JOIN esistenti e ON e.id=b.chi
               WHERE b.episodio=? ORDER BY b.n"""
        return [dict(r) for r in self.db.execute(q, (episodio,))]

    def riassunto(self, episodio, testo: str):
        """Il filo del discorso di un episodio, in poche frasi. Si cerca per significato come i fatti."""
        v = self.sig([testo])[0]
        with self.lock, self.db:
            self.db.execute("UPDATE episodi SET riassunto=? WHERE id=?", (testo, episodio))
            self.db.execute("DELETE FROM significati_episodi WHERE rowid=?", (episodio,))
            self.db.execute("INSERT INTO significati_episodi (rowid, embedding) VALUES (?,?)", (episodio, v.tobytes()))

    def cerca_episodi(self, testo, spazi, quante=2, escludi=()) -> list[dict]:
        """Gli episodi con riassunto più vicini per significato, negli spazi indicati."""
        spazi = [s for s in spazi if s in SPAZI]
        if not spazi or not testo.strip():
            return []
        v = self.sig([testo], domanda=True)[0]
        righe = self.db.execute(
            f"""SELECT e.id, e.spazio, e.inizio, e.riassunto FROM
                (SELECT rowid, distance FROM significati_episodi WHERE embedding MATCH ? AND k = 30) s
                JOIN episodi e ON e.id = s.rowid WHERE e.spazio IN ({",".join("?" * len(spazi))}) ORDER BY s.distance""",
            (v.tobytes(), *spazi)).fetchall()
        return [dict(r) for r in righe if r["id"] not in escludi][:quante]

    def ultimi_episodi(self, spazi, quante=1, escludi=()) -> list[dict]:
        spazi = [s for s in spazi if s in SPAZI]
        if not spazi:
            return []
        righe = self.db.execute(
            f"""SELECT id, spazio, inizio, riassunto FROM episodi WHERE riassunto IS NOT NULL
                AND (SELECT count(*) FROM battute b WHERE b.episodio = episodi.id) >= 6       -- non un semplice saluto
                AND spazio IN ({",".join("?" * len(spazi))}) ORDER BY inizio DESC LIMIT ?""", (*spazi, quante + len(escludi)))
        return [dict(r) for r in righe if r["id"] not in escludi][:quante]

    def metti_in_coda(self, episodio, motivo: str):
        """Da rileggere con calma di notte."""
        with self.lock, self.db:
            self.db.execute("UPDATE episodi SET da_rileggere=?, riletto=NULL WHERE id=?", (motivo, episodio))

    def da_rileggere(self, tutti=False) -> list[dict]:
        q = "SELECT id, spazio, inizio, da_rileggere FROM episodi WHERE fine IS NOT NULL"
        q += "" if tutti else " AND da_rileggere IS NOT NULL AND riletto IS NULL"
        return [dict(r) for r in self.db.execute(q + " ORDER BY inizio")]

    def segna_riletto(self, episodio):
        with self.lock, self.db:
            self.db.execute("UPDATE episodi SET riletto=? WHERE id=?", (adesso(), episodio))

    def fatti_episodio(self, episodio) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT id, testo, delicato FROM testimonianze WHERE episodio=? AND superata_da IS NULL ORDER BY id", (episodio,))]

    def parole_scoperte(self, episodio) -> int:
        """System One: quante parole di chi parla non sono finite in nessun fatto dell'episodio."""
        from ..modelli.sistema_uno import scoperte
        frasi = [r[0] for r in self.db.execute(
            """SELECT b.testo FROM battute b JOIN esistenti x ON x.id = b.chi
               WHERE b.episodio=? AND x.tipo != 'janice' ORDER BY b.n""", (episodio,))]
        fatti = [f["testo"] for f in self.fatti_episodio(episodio) if not f["testo"].startswith("[da migliorare")]
        return scoperte(frasi, fatti, self.sig)

    def _spazio_episodio(self, episodio) -> str:
        r = self.db.execute("SELECT spazio FROM episodi WHERE id=?", (episodio,)).fetchone()
        if not r:
            raise ValueError(f"episodio {episodio} inesistente")
        return r["spazio"]

    # ------------------------------------------------------------------ testimonianze

    def testimonianza(self, spazio, autore, testo, episodio, soggetto=None, battuta=None, delicato=False) -> int:
        assert spazio in SPAZI, spazio
        if self._spazio_episodio(episodio) != spazio:
            raise ValueError("la testimonianza deve stare nello spazio del suo episodio")
        v = self.sig([testo])[0]
        with self.lock, self.db:
            a = self.esistente(spazio, autore, "janice" if autore.lower() == "janice" else "persona")
            s = self.esistente(spazio, soggetto, "altro" if soggetto.lower() != autore.lower() else "persona") if soggetto else None
            t = self.db.execute("""INSERT INTO testimonianze (spazio, autore, soggetto, testo, episodio, battuta, valida_da, delicato)
                                   VALUES (?,?,?,?,?,?,?,?)""",
                                (spazio, a, s, testo, episodio, battuta, adesso(), 1 if delicato else 0)).lastrowid
            self.db.execute("INSERT INTO parole_testimonianze (rowid, testo) VALUES (?,?)", (t, testo))
            self.db.execute("INSERT INTO significati_testimonianze (rowid, embedding) VALUES (?,?)", (t, v.tobytes()))
            return t

    def supera(self, id, per=None, da=None):
        """Segna superata una testimonianza. Resta conservata (02, blocco 5)."""
        with self.lock, self.db:
            self.db.execute("UPDATE testimonianze SET superata_da=?, superata_per=? WHERE id=? AND superata_da IS NULL",
                            (da or adesso(), per, id))

    def cerca(self, testo, spazi, quante=6) -> list[dict]:
        """Ricerca mista tra le testimonianze ancora valide degli spazi indicati."""
        spazi = [s for s in spazi if s in SPAZI]
        if not spazi or not testo.strip():
            return []
        segnaposto = ",".join("?" * len(spazi))
        v = self.sig([testo], domanda=True)[0]
        punti: dict[int, float] = {}
        richiamati = set()     # nominati con le parole di chi parla: le cose delicate entrano solo così
        vicini = self.db.execute(
            f"""SELECT t.id FROM (SELECT rowid, distance FROM significati_testimonianze WHERE embedding MATCH ? AND k = 80) s
                JOIN testimonianze t ON t.id = s.rowid
                WHERE t.superata_da IS NULL AND t.spazio IN ({segnaposto}) ORDER BY s.distance""",
            (v.tobytes(), *spazi)).fetchall()
        for i, r in enumerate(vicini):
            punti[r["id"]] = punti.get(r["id"], 0) + 1 / (60 + i)
        parole = " OR ".join(f'"{p}"' for p in _parole(testo))
        if parole:
            for i, r in enumerate(self.db.execute(
                    f"""SELECT t.id FROM parole_testimonianze p JOIN testimonianze t ON t.id = p.rowid
                        WHERE parole_testimonianze MATCH ? AND t.superata_da IS NULL AND t.spazio IN ({segnaposto})
                        ORDER BY rank LIMIT 50""", (parole, *spazi))):
                punti[r["id"]] = punti.get(r["id"], 0) + 1 / (60 + i)
        # Nominato: una parola di chi parla (non un nome di casa, che sta in quasi ogni fatto) è nel testo del ricordo.
        # Solo le parole, non la vicinanza di significato: il modello dei significati avvicina troppo frasi diverse
        # (misurato: «piace il giallo» e «piace il verde» stanno a 0,97).
        richiamo = " OR ".join(f'"{p}"' for p in _parole(testo) if p not in _NOMI_DI_CASA)
        if richiamo:
            richiamati |= {r["id"] for r in self.db.execute(
                f"""SELECT t.id FROM parole_testimonianze p JOIN testimonianze t ON t.id = p.rowid
                    WHERE parole_testimonianze MATCH ? AND t.spazio IN ({segnaposto})""", (richiamo, *spazi))}
        migliori = sorted(punti, key=punti.get, reverse=True)[:quante]
        if not migliori:
            return []
        righe = {r["id"]: dict(r) for r in self.db.execute(
            f"""SELECT t.id, t.spazio, t.testo, t.valida_da, t.episodio, t.delicato, a.nome AS autore, s.nome AS soggetto
                FROM testimonianze t JOIN esistenti a ON a.id = t.autore LEFT JOIN esistenti s ON s.id = t.soggetto
                WHERE t.id IN ({",".join("?" * len(migliori))})""", migliori)}
        return [dict(righe[i], richiamato=i in richiamati) for i in migliori]

    # ------------------------------------------------------------------ cancellare davvero

    def cancella(self, spazio, chi, episodio=None, testimonianza=None):
        """Solo il proprietario dello spazio cancella (02, blocco 5). Il proprietario di uno spazio
        personale è la persona con la stessa chiave (persone.json); comune e ospiti per ora non si cancellano da qui."""
        if spazio not in casa.PERSONE or chi.lower() != spazio:
            raise PermissionError("può cancellare solo il proprietario dello spazio")
        with self.lock, self.db:
            if testimonianza:
                ids = [testimonianza]
            elif episodio:
                if self._spazio_episodio(episodio) != spazio:
                    raise PermissionError("episodio di un altro spazio")
                ids = [r[0] for r in self.db.execute("SELECT id FROM testimonianze WHERE episodio=?", (episodio,))]
                for b in self.db.execute("SELECT id, testo FROM battute WHERE episodio=?", (episodio,)).fetchall():
                    self.db.execute("INSERT INTO parole_battute (parole_battute, rowid, testo) VALUES ('delete', ?, ?)",
                                    (b["id"], b["testo"]))
            else:
                return
            for t in ids:
                r = self.db.execute("SELECT spazio, testo FROM testimonianze WHERE id=?", (t,)).fetchone()
                if not r or r["spazio"] != spazio:
                    continue
                self.db.execute("INSERT INTO parole_testimonianze (parole_testimonianze, rowid, testo) VALUES ('delete', ?, ?)",
                                (t, r["testo"]))
                self.db.execute("DELETE FROM significati_testimonianze WHERE rowid=?", (t,))
                self.db.execute("DELETE FROM testimonianze WHERE id=?", (t,))
            if episodio:
                self.db.execute("DELETE FROM significati_episodi WHERE rowid=?", (episodio,))
                self.db.execute("DELETE FROM episodi WHERE id=?", (episodio,))

    def stato(self) -> dict:
        c = lambda q: self.db.execute(q).fetchone()[0]
        return {"episodi": c("SELECT count(*) FROM episodi"), "battute": c("SELECT count(*) FROM battute"),
                "testimonianze_valide": c("SELECT count(*) FROM testimonianze WHERE superata_da IS NULL"),
                "testimonianze_superate": c("SELECT count(*) FROM testimonianze WHERE superata_da IS NOT NULL")}


def _parole(t: str) -> list[str]:
    import re
    vuote = {"il", "lo", "la", "i", "gli", "le", "di", "a", "da", "in", "con", "su", "per", "tra", "fra", "e", "o", "che",
             "un", "una", "uno", "è", "mi", "ti", "si", "ci", "del", "della", "dei", "delle", "al", "alla", "non", "ma"}
    return [p for p in re.findall(r"\w+", t.lower()) if p not in vuote and len(p) > 2][:12]


# ---------------------------------------------------------------------- servizio

def servi(m: Memoria, porta=PORTA):
    rotte = {
        "/episodio/inizia": lambda d: {"episodio": m.inizia_episodio(d["spazio"], d.get("canale", "voce"), d.get("stanza"),
                                                                    d.get("partecipanti", ()))},
        "/episodio/battuta": lambda d: {"battuta": m.battuta(d["episodio"], d["chi"], d["testo"], d.get("lingua", "it"))},
        "/episodio/chiudi": lambda d: m.chiudi_episodio(d["episodio"]) or {},
        "/episodio/leggi": lambda d: {"battute": m.leggi_episodio(d["episodio"])},
        "/testimonianza": lambda d: {"testimonianza": m.testimonianza(d["spazio"], d["autore"], d["testo"], d["episodio"],
                                                                      d.get("soggetto"), d.get("battuta"), d.get("delicato", False))},
        "/supera": lambda d: m.supera(d["id"], d.get("per"), d.get("da")) or {},
        "/cerca": lambda d: {"testimonianze": m.cerca(d["testo"], d["spazi"], d.get("quante", 6))},
        "/episodio/riassunto": lambda d: m.riassunto(d["episodio"], d["testo"]) or {},
        "/episodio/cerca": lambda d: {"episodi": m.cerca_episodi(d["testo"], d["spazi"], d.get("quante", 2), d.get("escludi", ()))},
        "/episodio/ultimi": lambda d: {"episodi": m.ultimi_episodi(d["spazi"], d.get("quante", 1), d.get("escludi", ()))},
        "/episodio/coda": lambda d: m.metti_in_coda(d["episodio"], d["motivo"]) or {},
        "/episodio/fatti": lambda d: {"fatti": m.fatti_episodio(d["episodio"])},
        "/episodio/scoperte": lambda d: {"parole": m.parole_scoperte(d["episodio"])},
        "/cancella": lambda d: m.cancella(d["spazio"], d["chi"], d.get("episodio"), d.get("testimonianza")) or {},
    }

    class Gestore(BaseHTTPRequestHandler):
        def _rispondi(self, codice, corpo):
            b = json.dumps(corpo, ensure_ascii=False).encode()
            self.send_response(codice)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            self._rispondi(200, m.stato()) if self.path == "/stato" else self._rispondi(404, {"errore": "non trovato"})

        def do_POST(self):
            f = rotte.get(self.path)
            if not f:
                return self._rispondi(404, {"errore": "non trovato"})
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                self._rispondi(200, f(d))
            except PermissionError as e:
                self._rispondi(403, {"errore": str(e)})
            except (KeyError, ValueError, AssertionError, TypeError) as e:
                self._rispondi(400, {"errore": f"{type(e).__name__}: {e}"})

        def log_message(self, *a):
            pass

    s = ThreadingHTTPServer(("127.0.0.1", porta), Gestore)     # mai raggiungibile da fuori
    print(json.dumps({"pronta": porta}), flush=True)
    s.serve_forever()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    servi(Memoria())
