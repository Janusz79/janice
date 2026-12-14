# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""La memoria di Janice (architettura, blocco 5): episodi e testimonianze, in Postgres con pgvector.

Due basi (postgres.py): la principale per gli spazi personali e il comune, una a parte per gli ospiti. Un numero di
episodio o di testimonianza dice da solo in quale base sta (quelli degli ospiti partono da postgres.OSPITI_DA). Una
ricerca non mescola mai gli ospiti con gli altri spazi.

Il servizio conserva e cerca; non decide cosa ricordare (02-architettura.md, blocco 5): lo decide
l'orchestratore, che gli manda episodi e testimonianze già scelti.

Gira anche come servizio a sé, solo su 127.0.0.1, con chiamate dirette in JSON:
  POST /episodio/inizia   {spazio, canale, stanza, partecipanti:[{nome, tipo, certezza}]}  -> {episodio}
  POST /episodio/battuta  {episodio, chi, testo, lingua}                                    -> {battuta}
  POST /episodio/chiudi   {episodio}
  POST /episodio/leggi    {episodio}                                                         -> {battute:[...]}
  POST /testimonianza     {spazio, autore, soggetto, testo, episodio, battuta?}             -> {testimonianza}
  POST /supera            {id, da?, per?}       segna superata una testimonianza (non la cancella)
  POST /cerca             {testo, spazi:[...], quante}  -> {testimonianze:[{id, testo, autore, soggetto, ...}]}
  POST /cancella          {spazio, chi, episodio? | testimonianza?}  cancella davvero, solo il proprietario
  GET  /stato
La ricerca è mista: per significato (multilingual-e5-small su processore + pgvector) e per parole
(tsvector), unite per posizione (reciprocal rank fusion). Solo testimonianze ancora valide.
"""
from __future__ import annotations

import datetime
import json
import math
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from .. import casa
from . import postgres

MODELLI = casa.MODELLI_SIGNIFICATI
os.environ["HF_HUB_OFFLINE"] = "1"
PORTA = int(os.environ.get("JANICE_MEMORIA_PORTA", "8765"))
SPAZI = casa.SPAZI
DIM = 384
_NOMI_DI_CASA = {*casa.PERSONE, *(n.lower() for n in casa.nomi()), "janice"}


def adesso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def vettore(v) -> str:
    """Un vettore come lo legge pgvector. 9 cifre bastano a riavere lo stesso float32."""
    return "[" + ",".join(f"{x:.9g}" for x in np.asarray(v, np.float32)) + "]"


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


_CONDIVISO: Significati | None = None
_LOCK_CONDIVISO = threading.Lock()


def modello_condiviso() -> Significati:
    """Un solo modello dei significati per processo: lo usano la memoria, il System One e l'enciclopedia."""
    global _CONDIVISO
    with _LOCK_CONDIVISO:
        if _CONDIVISO is None:
            _CONDIVISO = Significati()
        return _CONDIVISO


class Memoria:
    def __init__(self, base: str | None = None, significati=None):
        """base: il nome della base principale (quella degli ospiti si chiama come lei, più «_ospiti»)."""
        postgres.avvia()
        principale, ospiti = postgres.nomi_basi(base)
        self.casa_db = postgres.connetti(principale)
        self.ospiti_db = postgres.connetti(ospiti, ospiti=True)
        self.sig = significati or modello_condiviso()
        self.lock = threading.RLock()

    # ------------------------------------------------------------------ quale base

    def _per_spazio(self, spazio):
        assert spazio in SPAZI, spazio
        return self.ospiti_db if spazio == "ospiti" else self.casa_db

    def _per_numero(self, n):
        return self.ospiti_db if int(n) > postgres.OSPITI_DA else self.casa_db

    def _per_spazi(self, spazi):
        """La base di una ricerca. Gli ospiti non si cercano mai insieme agli altri spazi (base isolata)."""
        spazi = [s for s in spazi if s in SPAZI]
        if "ospiti" in spazi and len(spazi) > 1:
            raise ValueError("lo spazio ospiti si cerca da solo")
        return (self.ospiti_db if spazi == ["ospiti"] else self.casa_db), spazi

    def _q(self, db, sql, args=()):
        with self.lock:
            return db.execute(sql, args).fetchall()

    def _uno(self, db, sql, args=()):
        with self.lock:
            return db.execute(sql, args).fetchone()

    # ------------------------------------------------------------------ ciò che esiste

    def esistente(self, spazio, nome, tipo="persona", db=None) -> int:
        db = db or self._per_spazio(spazio)
        nome = nome.strip()
        r = db.execute("SELECT id FROM esistenti WHERE spazio=%s AND lower(nome)=lower(%s) ORDER BY id LIMIT 1",
                       (spazio, nome)).fetchone()
        if r:
            return r["id"]
        return db.execute("INSERT INTO esistenti (spazio, tipo, nome, creato) VALUES (%s,%s,%s,%s) RETURNING id",
                          (spazio, tipo, nome, adesso())).fetchone()["id"]

    # ------------------------------------------------------------------ episodi

    def inizia_episodio(self, spazio, canale="voce", stanza=None, partecipanti=()) -> int:
        db = self._per_spazio(spazio)
        with self.lock, db.transaction():
            e = db.execute("INSERT INTO episodi (spazio, inizio, canale, stanza) VALUES (%s,%s,%s,%s) RETURNING id",
                           (spazio, adesso(), canale, stanza)).fetchone()["id"]
            for p in partecipanti:
                x = self.esistente(spazio, p["nome"], p.get("tipo", "persona"), db)
                db.execute("INSERT INTO partecipanti VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                           (e, x, p.get("certezza", "non_verificata")))
            return e

    def battuta(self, episodio, chi, testo, lingua="it") -> int:
        db = self._per_numero(episodio)
        with self.lock, db.transaction():
            sp = self._spazio_episodio(episodio)
            x = self.esistente(sp, chi, "janice" if chi.lower() == "janice" else "persona", db)
            n = db.execute("SELECT coalesce(max(n), 0) + 1 AS n FROM battute WHERE episodio=%s", (episodio,)).fetchone()["n"]
            return db.execute("INSERT INTO battute (episodio, n, chi, ora, testo, lingua) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                              (episodio, n, x, adesso(), testo, lingua)).fetchone()["id"]

    def chiudi_episodio(self, episodio):
        with self.lock:
            self._per_numero(episodio).execute("UPDATE episodi SET fine=%s WHERE id=%s AND fine IS NULL", (adesso(), episodio))

    def leggi_episodio(self, episodio) -> list[dict]:
        q = """SELECT b.id, b.n, e.nome AS chi, b.testo, b.ora FROM battute b JOIN esistenti e ON e.id=b.chi
               WHERE b.episodio=%s ORDER BY b.n"""
        return self._q(self._per_numero(episodio), q, (episodio,))

    def persona_episodio(self, episodio) -> str | None:
        """La prima persona che partecipa all'episodio (per la rilettura)."""
        r = self._uno(self._per_numero(episodio),
                      """SELECT x.nome FROM partecipanti p JOIN esistenti x ON x.id = p.esistente
                         WHERE p.episodio=%s AND x.tipo='persona' ORDER BY x.id LIMIT 1""", (episodio,))
        return r["nome"] if r else None

    def riassunto(self, episodio, testo: str):
        """Il filo del discorso di un episodio, in poche frasi. Si cerca per significato come i fatti."""
        v = self.sig([testo])[0]
        with self.lock:
            self._per_numero(episodio).execute("UPDATE episodi SET riassunto=%s, significato=%s::vector WHERE id=%s",
                                               (testo, vettore(v), episodio))

    def cerca_episodi(self, testo, spazi, quante=2, escludi=()) -> list[dict]:
        """Gli episodi con riassunto più vicini per significato, negli spazi indicati."""
        db, spazi = self._per_spazi(spazi)
        if not spazi or not testo.strip():
            return []
        v = self.sig([testo], domanda=True)[0]
        # Come prima: i 30 riassunti più vicini di tutta la base, poi solo quelli degli spazi chiesti.
        righe = self._q(db, """SELECT id, spazio, inizio, riassunto FROM
                                 (SELECT id, spazio, inizio, riassunto, significato <-> %s::vector AS d FROM episodi
                                  WHERE significato IS NOT NULL ORDER BY d, id DESC LIMIT 30) s
                               WHERE spazio = ANY(%s) ORDER BY d, id DESC""", (vettore(v), spazi))
        return [r for r in righe if r["id"] not in escludi][:quante]

    def ultimi_episodi(self, spazi, quante=1, escludi=()) -> list[dict]:
        db, spazi = self._per_spazi(spazi)
        if not spazi:
            return []
        righe = self._q(db, """SELECT id, spazio, inizio, riassunto FROM episodi WHERE riassunto IS NOT NULL
                               AND (SELECT count(*) FROM battute b WHERE b.episodio = episodi.id) >= 6  -- non un semplice saluto
                               AND spazio = ANY(%s) ORDER BY inizio DESC LIMIT %s""", (spazi, quante + len(escludi)))
        return [r for r in righe if r["id"] not in escludi][:quante]

    def metti_in_coda(self, episodio, motivo: str):
        """Da rileggere con calma di notte."""
        with self.lock:
            self._per_numero(episodio).execute("UPDATE episodi SET da_rileggere=%s, riletto=NULL WHERE id=%s", (motivo, episodio))

    def da_rileggere(self, tutti=False) -> list[dict]:
        q = "SELECT id, spazio, inizio, da_rileggere, riletto FROM episodi WHERE fine IS NOT NULL"
        q += "" if tutti else " AND da_rileggere IS NOT NULL AND riletto IS NULL"
        righe = self._q(self.casa_db, q) + self._q(self.ospiti_db, q)
        return sorted(righe, key=lambda r: (r["inizio"], r["id"]))

    def segna_riletto(self, episodio):
        with self.lock:
            self._per_numero(episodio).execute("UPDATE episodi SET riletto=%s WHERE id=%s", (adesso(), episodio))

    def fatti_episodio(self, episodio) -> list[dict]:
        return self._q(self._per_numero(episodio),
                       "SELECT id, testo, delicato FROM testimonianze WHERE episodio=%s AND superata_da IS NULL ORDER BY id",
                       (episodio,))

    def parole_scoperte(self, episodio) -> int:
        """System One: quante parole di chi parla non sono finite in nessun fatto dell'episodio."""
        from ..modelli.sistema_uno import scoperte
        frasi = [r["testo"] for r in self._q(self._per_numero(episodio),
                 """SELECT b.testo FROM battute b JOIN esistenti x ON x.id = b.chi
                    WHERE b.episodio=%s AND x.tipo != 'janice' ORDER BY b.n""", (episodio,))]
        fatti = [f["testo"] for f in self.fatti_episodio(episodio) if not f["testo"].startswith("[da migliorare")]
        return scoperte(frasi, fatti, self.sig)

    def _spazio_episodio(self, episodio) -> str:
        r = self._uno(self._per_numero(episodio), "SELECT spazio FROM episodi WHERE id=%s", (episodio,))
        if not r:
            raise ValueError(f"episodio {episodio} inesistente")
        return r["spazio"]

    # ------------------------------------------------------------------ testimonianze

    def testimonianza(self, spazio, autore, testo, episodio, soggetto=None, battuta=None, delicato=False) -> int:
        db = self._per_spazio(spazio)
        if self._spazio_episodio(episodio) != spazio:
            raise ValueError("la testimonianza deve stare nello spazio del suo episodio")
        v = self.sig([testo])[0]
        with self.lock, db.transaction():
            a = self.esistente(spazio, autore, "janice" if autore.lower() == "janice" else "persona", db)
            s = self.esistente(spazio, soggetto, "altro" if soggetto.lower() != autore.lower() else "persona", db) if soggetto else None
            return db.execute("""INSERT INTO testimonianze (spazio, autore, soggetto, testo, episodio, battuta, valida_da,
                                                            delicato, significato)
                                 VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::vector) RETURNING id""",
                              (spazio, a, s, testo, episodio, battuta, adesso(), bool(delicato), vettore(v))).fetchone()["id"]

    def supera(self, id, per=None, da=None):
        """Segna superata una testimonianza. Resta conservata (02, blocco 5)."""
        with self.lock:
            self._per_numero(id).execute(
                "UPDATE testimonianze SET superata_da=%s, superata_per=%s WHERE id=%s AND superata_da IS NULL",
                (da or adesso(), per, id))

    def cerca(self, testo, spazi, quante=6) -> list[dict]:
        """Ricerca mista tra le testimonianze ancora valide degli spazi indicati."""
        db, spazi = self._per_spazi(spazi)
        if not spazi or not testo.strip():
            return []
        v = self.sig([testo], domanda=True)[0]
        punti: dict[int, float] = {}
        richiamati = set()     # nominati con le parole di chi parla: le cose delicate entrano solo così
        # Come prima della migrazione: gli 80 più vicini di tutta la base, poi solo i validi degli spazi chiesti.
        # A pari distanza (fatti doppi) prima il più recente.
        vicini = self._q(db, """SELECT id FROM (SELECT id, spazio, superata_da, significato <-> %s::vector AS d
                                               FROM testimonianze WHERE significato IS NOT NULL ORDER BY d, id DESC LIMIT 80) s
                                WHERE superata_da IS NULL AND spazio = ANY(%s) ORDER BY d, id DESC""", (vettore(v), spazi))
        for i, r in enumerate(vicini):
            punti[r["id"]] = punti.get(r["id"], 0) + 1 / (60 + i)
        parole = _parole(testo)
        lessemi = self._lessemi(db, parole)
        for i, t in enumerate(self._bm25(db, [l for l in lessemi if l], spazi)):
            punti[t] = punti.get(t, 0) + 1 / (60 + i)
        # Nominato: una parola di chi parla (non un nome di casa, che sta in quasi ogni fatto) è nel testo del ricordo.
        # Solo le parole, non la vicinanza di significato: il modello dei significati avvicina troppo frasi diverse
        # (misurato: «piace il giallo» e «piace il verde» stanno a 0,97).
        richiamo = [l for p, l in zip(parole, lessemi) if l and p not in _NOMI_DI_CASA]
        if richiamo:
            richiamati |= {r["id"] for r in self._q(
                db, f"SELECT id FROM testimonianze WHERE parole @@ {_TSQUERY} AND spazio = ANY(%s)", (richiamo, spazi))}
        migliori = sorted(punti, key=punti.get, reverse=True)[:quante]
        if not migliori:
            return []
        righe = {r["id"]: r for r in self._q(
            db, """SELECT t.id, t.spazio, t.testo, t.valida_da, t.episodio, t.delicato, a.nome AS autore, s.nome AS soggetto
                   FROM testimonianze t JOIN esistenti a ON a.id = t.autore LEFT JOIN esistenti s ON s.id = t.soggetto
                   WHERE t.id = ANY(%s)""", (migliori,))}
        return [dict(righe[i], richiamato=i in richiamati) for i in migliori]

    def _lessemi(self, db, parole: list[str]) -> list[str | None]:
        """Ogni parola come la scrive l'indice (minuscola, senza accenti). None se non diventa una parola sola."""
        if not parole:
            return []
        righe = self._q(db, """SELECT array(SELECT lexeme FROM unnest(to_tsvector('janice',
                                   regexp_replace(p, '[^[:alnum:]]+', ' ', 'g')))) AS l
                               FROM unnest(%s::text[]) WITH ORDINALITY u(p, o) ORDER BY o""", (parole,))
        return [r["l"][0] if len(r["l"]) == 1 else None for r in righe]

    def _bm25(self, db, lessemi: list[str], spazi, limite=50) -> list[int]:
        """Le testimonianze valide che contengono almeno una delle parole, ordinate con bm25 come faceva FTS5
        (k1 1,2, b 0,75; frequenze e lunghezza media su tutta la base, anche le superate)."""
        if not lessemi:
            return []
        k1, b = 1.2, 0.75
        st = self._uno(db, "SELECT count(*) AS n, coalesce(sum(lunghezza), 0) AS parole FROM testimonianze")
        if not st["n"]:
            return []
        media = st["parole"] / st["n"]
        presenze = {r["l"]: r["n"] for r in self._q(
            db, "SELECT l, (SELECT count(*) FROM testimonianze WHERE parole @@ quote_literal(l)::tsquery) AS n "
                "FROM unnest(%s::text[]) l", (sorted(set(lessemi)),))}
        idf = {l: max(math.log((st["n"] - n + 0.5) / (n + 0.5)), 0) or 1e-6 for l, n in presenze.items()}
        righe = self._q(db, f"""SELECT id, lunghezza, array(SELECT coalesce((SELECT cardinality(u.positions)
                                       FROM unnest(parole) u WHERE u.lexeme = x.l), 0)
                                   FROM unnest(%s::text[]) WITH ORDINALITY x(l, o) ORDER BY x.o) AS f
                               FROM testimonianze WHERE parole @@ {_TSQUERY}
                               AND superata_da IS NULL AND spazio = ANY(%s)""", (lessemi, lessemi, spazi))
        punti = {r["id"]: sum(idf[l] * f * (k1 + 1) / (f + k1 * (1 - b + b * r["lunghezza"] / media))
                              for l, f in zip(lessemi, r["f"])) for r in righe}
        return sorted(punti, key=lambda i: (-punti[i], i))[:limite]

    # ------------------------------------------------------------------ cancellare davvero

    def cancella(self, spazio, chi, episodio=None, testimonianza=None):
        """Solo il proprietario dello spazio cancella (02, blocco 5). Il proprietario di uno spazio
        personale è la persona con la stessa chiave (persone.json); comune e ospiti per ora non si cancellano da qui.
        Le parole e i significati stanno nelle stesse righe: spariscono con loro."""
        if spazio not in casa.PERSONE or chi.lower() != spazio:
            raise PermissionError("può cancellare solo il proprietario dello spazio")
        db = self.casa_db
        with self.lock, db.transaction():
            if testimonianza:
                db.execute("DELETE FROM testimonianze WHERE id=%s AND spazio=%s", (testimonianza, spazio))
            elif episodio:
                if self._spazio_episodio(episodio) != spazio:
                    raise PermissionError("episodio di un altro spazio")
                db.execute("DELETE FROM testimonianze WHERE episodio=%s AND spazio=%s", (episodio, spazio))
                db.execute("DELETE FROM episodi WHERE id=%s", (episodio,))      # battute e partecipanti a cascata

    def stato(self) -> dict:
        totale = dict(episodi=0, battute=0, testimonianze_valide=0, testimonianze_superate=0)
        for db in (self.casa_db, self.ospiti_db):
            r = self._uno(db, """SELECT (SELECT count(*) FROM episodi) AS episodi, (SELECT count(*) FROM battute) AS battute,
                                 (SELECT count(*) FROM testimonianze WHERE superata_da IS NULL) AS testimonianze_valide,
                                 (SELECT count(*) FROM testimonianze WHERE superata_da IS NOT NULL) AS testimonianze_superate""")
            for k in totale:
                totale[k] += r[k]
        return totale

    def chiudi_basi(self):
        """Chiude i collegamenti (non si chiama chiudi: quello di MemoriaRemota spegne il servizio)."""
        self.casa_db.close()
        self.ospiti_db.close()


# Una tsquery «o l'una o l'altra» fatta di parole già normalizzate (un elenco passato come parametro).
_TSQUERY = "(SELECT string_agg(quote_literal(x), ' | ') FROM unnest(%s::text[]) x)::tsquery"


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
