# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 1 · Interfacce: l'interfaccia web. Si scrive a Janice dal browser del PC o dall'app del telefono.

Avvio: python -m janice web [--ospite] [--porta 8765] [--senza-browser] [--dettagli]

L'app è anche un'interfaccia web, usabile dal PC e dal
telefono, raggiungibile solo da casa o via VPN, mai esposta su internet. Dal telefono la mostra il guscio Android.

Dove ascolta:
  * 127.0.0.1: il PC di casa. Chi scrive è riconosciuto dall'utente Windows, come al terminale (canale «app»).
    Da qui, e solo da qui, si abbinano e si revocano i telefoni;
  * l'indirizzo di Janice nella VPN (vpn.json nella casa), se la VPN è accesa: i telefoni abbinati. Il telefono
    parla a Janice sempre dentro la VPN, anche in casa. Prima di tutto l'app firma
    una sfida con la chiave del Keystore (impronta o volto) e riceve un gettone in un cookie. Da qui, e solo da qui,
    arriva anche la voce (POST /api/voce, voce.py): l'audio del pulsante, che torna come testo e voce di Ginevra;
  * l'indirizzo del PC nella rete di casa, solo durante un abbinamento (5 minuti), solo per /abbina, su un'altra
    porta (PORTA_ABBINAMENTO). Lì passano solo chiavi pubbliche.

Come al terminale, qui solo ingresso e uscita: le sessioni sono quelle del nucleo (janice/nucleo.py), una per il PC e
una per ogni telefono. Un turno alla volta in tutto il server, perché la scheda video è una. Solo la libreria
standard: niente da installare.

Difese:
  * Host deve essere uno degli indirizzi qui sopra con la porta giusta (niente DNS rebinding);
  * ogni POST porta l'intestazione X-Janice e un corpo JSON, e se c'è Origin deve essere questa pagina: un altro
    sito aperto nel browser non può scrivere a Janice al posto tuo;
  * dalla VPN, ogni richiesta (tranne la sfida e l'accesso) vuole un gettone valido, legato all'indirizzo del telefono;
  * la pagina non carica niente da fuori (Content-Security-Policy), e il testo di Janice si mostra come testo.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
import sys
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ... import casa
from .. import notifiche

PAGINA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pagina")
PORTA = 8765
PORTA_ABBINAMENTO = 8766
TIPI = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml", ".ico": "image/x-icon"}
SICUREZZA = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
ATTESA_CAMPANELLO = 50      # secondi: il telefono ritelefona subito dopo; WireGuard tiene viva la strada ogni 25 s
MAX_CORPO = 64 * 1024        # una frase scritta a mano non arriva mai a 64 KB
COOKIE = "janice"


def _voci_promemoria(s):
    return [{"cosa": p.get("cosa", ""), "quando": p.get("quando", "")} for p in s.promemoria()]


class Janice:
    """Una sessione del nucleo vista dal server. Il turno (un lucchetto) è comune a tutte le sessioni."""

    def __init__(self, sessione, turno: threading.Lock, dove: str):
        self.s, self.turno, self.dove = sessione, turno, dove

    def stato(self) -> dict:
        s = self.s
        from ...nucleo import COMANDI
        return {
            "dove": self.dove, "nome": s.nome, "persona": s.persona, "spazio": s.spazio, "certezza": s.certezza,
            "avviso": s.avviso, "memoria": bool(getattr(s.ricordi, "ok", False)), "promemoria": _voci_promemoria(s),
            "comandi": [{"nome": k, "cosa": v} for k, v in COMANDI if k != "esci"],
            "notifiche": notifiche.non_lette(s.persona) if s.certezza == "certo" else [],
            "proposte": self.proposte(),
        }

    def proposte(self) -> list[dict]:
        """Le proposte da approvare dall'app (blocco 7): solo per chi è riconosciuto con certezza."""
        if self.s.certezza != "certo" or self.s.persona not in casa.ATTIVE:
            return []
        from ...azioni import proposte
        return proposte.in_attesa(self.s.persona)

    def decidi(self, id_: str, approva: bool) -> dict:
        if self.s.certezza != "certo" or self.s.persona not in casa.ATTIVE:
            return {"errore": "solo il proprietario, riconosciuto con certezza, approva dall'app"}
        from ...azioni import proposte
        with self.turno:
            esito = proposte.decidi(self.s.persona, id_, approva, self.dove)
        if esito.startswith("no: "):
            return {"errore": esito[4:]}
        return {"esito": esito, "proposte": proposte.in_attesa(self.s.persona)}

    def scrivi(self, testo: str):
        """Le frasi di Janice una alla volta, poi la battuta va nella memoria (come al terminale)."""
        with self.turno:
            if self.dove == "telefono":          # scritto dall'app: vale il telefono, non la voce dell'ultimo turno
                self.s._chi_parla(*self.s.dalla_tastiera)
            r = self.s.richiesta(testo)
            dette = []
            try:
                for f in self.s.rispondi(r):
                    dette.append(f)
                    yield {"frase": f}
            except OSError as e:
                yield {"errore": f"il modello non risponde ({e}). Ollama è acceso?"}
            finally:
                self.s.ricorda(r, dette)

    def parla(self, pcm: bytes, t: dict, orecchio, bocca):
        """Un turno detto a voce dal telefono (passo 4): cosa ha sentito Janice, poi frasi e audio di Ginevra."""
        from .voce import FREQ, MIN_SECONDI, dal_telefono, pcm_in_float
        audio = pcm_in_float(pcm)
        with self.turno:
            if len(audio) < MIN_SECONDI * FREQ:
                yield {"sentito": "", "avviso": "troppo corto: tieni premuto mentre parli"}
                return
            try:
                testo, lingua = orecchio(audio)
            except Exception as e:                # noqa: BLE001 — modello mancante, scheda video, CUDA…
                yield {"errore": f"non riesco a trascrivere ({type(e).__name__}: {e})"}
                return
            testo = testo.strip()
            if not testo:
                yield {"sentito": "", "avviso": "non ho sentito parole"}
                return
            persona, spazio, certezza = dal_telefono(t, audio)
            self.s._chi_parla(persona, spazio, certezza)
            yield {"sentito": testo, "chi": self.s.nome, "certezza": certezza}
            r = self.s.richiesta(testo, lingua, canale="voce")
            dette: list[str] = []
            basta = threading.Event()

            def frasi():
                for f in self.s.rispondi(r, annullata=basta.is_set):
                    dette.append(f)
                    yield f
            try:
                yield from bocca.turno(frasi(), lingua, basta)
            except OSError as e:
                yield {"errore": f"il modello non risponde ({e}). Ollama è acceso?"}
            finally:
                self.s.ricorda(r, dette, interrotta=basta.is_set())

    def comando(self, nome: str) -> dict:
        s = self.s
        with self.turno:
            if nome == "nuova":
                s.nuova()
                return {"ok": True}
            if nome == "spesa":
                return {"voci": list(s.spesa())}
            if nome == "promemoria":
                return {"voci": _voci_promemoria(s)}
            if nome == "eventi":
                return {"voci": [{"ora": e.ora[11:19], "tipo": e.tipo_evento, "fatto": str(e.fatto)} for e in s.eventi()]}
            if nome == "aiuto":
                return {"testo": s.sa_fare()}
        return {"errore": f"comando sconosciuto: {nome}"}


class Casa:
    """Tutto ciò che il server tiene insieme: la sessione del PC, quelle dei telefoni, gli abbinamenti."""

    def __init__(self, sessione_pc, porta: int = PORTA, fabbrica=None, stampa=print):
        from ...identita import telefoni
        self.telefoni = telefoni
        self.porta, self.stampa = porta, stampa
        self.turno = threading.Lock()
        self.pc = Janice(sessione_pc, self.turno, "pc")
        self.fabbrica = fabbrica or (lambda t: _sessione_telefono(sessione_pc, t))
        self._sul_telefono: dict[str, Janice] = {}
        self.abbinamenti = telefoni.Abbinamenti()
        self._server_abbinamento: ThreadingHTTPServer | None = None
        self.al_nuovo_telefono = None            # (wg, ip) -> None: aggiunge il telefono alla VPN (passo 6)
        self.al_telefono_revocato = None         # (wg) -> None
        self.vpn = telefoni.vpn()
        from .voce import Bocca, Orecchio
        self.orecchio, self.bocca = Orecchio(), Bocca(stampa=stampa)     # si accendono alla prima frase detta

    def sul_telefono(self, t: dict) -> Janice:
        with self.turno:
            j = self._sul_telefono.get(t["id"])
            if j is None:
                j = self._sul_telefono[t["id"]] = Janice(self.fabbrica(t), self.turno, "telefono")
            return j

    # ------------------------------------------------ abbinamento (solo dal PC)

    def nuovo_abbinamento(self) -> dict:
        s = self.pc.s
        if s.certezza != "certo" or s.persona == "ospite":
            raise PermissionError("solo una persona riconosciuta con certezza può abbinare un telefono")
        if self.vpn is None:
            raise RuntimeError("prima va configurata la VPN di Janice (vpn.json nella casa)")
        if not self.vpn.get("casa"):
            raise RuntimeError("in vpn.json manca «casa», l'indirizzo del PC nella rete di casa")
        qr = self.abbinamenti.nuovo(s.persona, f"http://{self.vpn['casa']}:{PORTA_ABBINAMENTO}/abbina")
        self._apri_abbinamento()
        return qr

    def _apri_abbinamento(self):
        if self._server_abbinamento is not None:
            return
        server = ThreadingHTTPServer((self.vpn["casa"], PORTA_ABBINAMENTO), gestore_abbinamento(self))
        server.daemon_threads = True
        self._server_abbinamento = server
        threading.Thread(target=server.serve_forever, daemon=True, name="abbinamento").start()
        threading.Thread(target=self._chiudi_abbinamento_dopo, daemon=True).start()
        self.stampa(f"  · abbinamento aperto su {self.vpn['casa']}:{PORTA_ABBINAMENTO} per 5 minuti")

    def _chiudi_abbinamento_dopo(self):
        while self.abbinamenti.in_corso():
            time.sleep(2)
        self.chiudi_abbinamento()

    def chiudi_abbinamento(self):
        server, self._server_abbinamento = self._server_abbinamento, None
        if server is not None:
            server.shutdown()
            server.server_close()
            self.stampa("  · abbinamento chiuso")

    def abbina(self, dati: dict) -> dict:
        r = self.abbinamenti.completa(dati)
        t = r.pop("t")
        self.stampa(f"  ◆ telefono abbinato: {t['nome']} di {t['persona'].capitalize()}, {t['ip']} nella VPN")
        if self.al_nuovo_telefono:
            self.al_nuovo_telefono(t["wg"], t["ip"])
        threading.Thread(target=self.chiudi_abbinamento, daemon=True).start()
        return r

    def revoca(self, id_: str) -> bool:
        t = next((t for t in self.telefoni.elenco(self.pc.s.persona) if t["id"] == id_), None)
        if t is None or not self.telefoni.revoca(id_, self.pc.s.persona):
            return False
        with self.turno:
            self._sul_telefono.pop(id_, None)
        if self.al_telefono_revocato:
            self.al_telefono_revocato(t["wg"])
        return True


def _sessione_telefono(sessione_pc, t: dict):
    """Una sessione del nucleo per un telefono. Il nucleo oggi ricava chi parla dall'utente Windows: qui la persona
    la dice il telefono abbinato (telefoni.identita). La memoria è la stessa del PC, aperta una volta sola.
    Da portare nel nucleo (un parametro di Sessione) quando nucleo.py sarà libero da altri lavori in corso."""
    from ...identita import telefoni
    from ...nucleo import Sessione
    s = Sessione("app", stampa=sessione_pc.stampa)
    s.persona, s.spazio, s.certezza = telefoni.identita(t)
    s.dalla_tastiera = (s.persona, s.spazio, s.certezza)
    s.avviso = None if s.persona != "ospite" else (f"lo spazio di {casa.nome(t['persona'])} si attiva quando avrà deciso le sue regole: "
                                                    "per ora entri come ospite")
    s.ricordi = sessione_pc.ricordi
    return s


# ------------------------------------------------------------------ il server principale

def gestore(c: Casa, porta: int):
    ospiti_pc = {f"127.0.0.1:{porta}", f"localhost:{porta}"}
    ip_vpn = c.vpn["janice"] if c.vpn else None
    rete_vpn = ipaddress.ip_network(c.vpn["rete"], strict=False) if c.vpn else None
    ospite_vpn = f"{ip_vpn}:{porta}" if ip_vpn else None

    class Gestore(BaseHTTPRequestHandler):
        server_version = "Janice"
        sys_version = ""

        def log_message(self, formato, *argomenti):      # niente righe a ogni richiesta: il registro lo tiene il nucleo
            pass

        # ------------------------------------------------ risposte

        def _intestazioni(self, codice: int, tipo: str, lunghezza: int | None = None, cache: bool = False,
                          altre: dict | None = None):
            self.send_response(codice)
            self.send_header("Content-Type", tipo)
            if lunghezza is not None:
                self.send_header("Content-Length", str(lunghezza))
            self.send_header("Cache-Control", "no-cache" if cache else "no-store")
            for k, v in {**SICUREZZA, **(altre or {})}.items():
                self.send_header(k, v)
            self.end_headers()

        def _json(self, dati, codice: int = 200, altre: dict | None = None):
            corpo = json.dumps(dati, ensure_ascii=False).encode("utf-8")
            self._intestazioni(codice, "application/json; charset=utf-8", len(corpo), altre=altre)
            self.wfile.write(corpo)

        def _rifiuta(self, codice: int, perche: str):
            self._json({"errore": perche}, codice)

        # ------------------------------------------------ da dove viene

        def _dove(self) -> str | None:
            """«pc», «vpn» o None (rifiutata)."""
            host, ip = self.headers.get("Host", ""), self.client_address[0]
            if host in ospiti_pc and ip == "127.0.0.1":
                return "pc"
            if ospite_vpn and host == ospite_vpn and ipaddress.ip_address(ip) in rete_vpn:
                return "vpn"
            return None

        def _telefono(self) -> dict | None:
            biscotti = SimpleCookie(self.headers.get("Cookie", ""))
            g = biscotti[COOKIE].value if COOKIE in biscotti else None
            return c.telefoni.Accessi.chi(self.client_address[0], g)

        def _janice(self, dove: str) -> Janice | None:
            if dove == "pc":
                return c.pc
            t = self._telefono()
            return c.sul_telefono(t) if t is not None else None

        # ------------------------------------------------ GET

        def do_GET(self):
            dove = self._dove()
            if dove is None:
                return self._rifiuta(403, "indirizzo non ammesso")
            u = urlparse(self.path)
            percorso = u.path
            if percorso == "/api/campanello":
                return self._campanello(dove, parse_qs(u.query).get("visto", ["0"])[0])
            if percorso == "/api/stato":
                j = self._janice(dove)
                return self._json(j.stato()) if j else self._rifiuta(401, "serve l'accesso dall'app")
            if percorso == "/api/telefoni":
                if dove != "pc":
                    return self._rifiuta(403, "i telefoni si gestiscono solo dal PC")
                return self._json({"telefoni": [{k: t[k] for k in ("id", "nome", "ip", "creato")}
                                                for t in c.telefoni.elenco(c.pc.s.persona)],
                                   "vpn": c.vpn is not None})
            nome = "index.html" if percorso in ("/", "/index.html") else percorso.lstrip("/")
            # solo file che stanno direttamente nella cartella della pagina, niente sottocartelle né «..»
            if "/" in nome or "\\" in nome or nome.startswith(".") or os.path.splitext(nome)[1] not in TIPI:
                return self._rifiuta(404, "non c'è")
            p = os.path.join(PAGINA, nome)
            if not os.path.isfile(p):
                return self._rifiuta(404, "non c'è")
            with open(p, "rb") as f:
                corpo = f.read()
            self._intestazioni(200, TIPI[os.path.splitext(nome)[1]], len(corpo), cache=True)
            self.wfile.write(corpo)

        # ------------------------------------------------ POST

        def _corpo(self) -> dict | None:
            """Il corpo JSON, dopo i controlli; None se la richiesta è stata rifiutata (la risposta è già partita)."""
            origine = self.headers.get("Origin")
            if origine is not None and origine != f"http://{self.headers.get('Host', '')}":
                self._rifiuta(403, "origine non ammessa")
                return None
            if self.headers.get("X-Janice") != "1" or not self.headers.get("Content-Type", "").startswith("application/json"):
                self._rifiuta(403, "richiesta non ammessa")
                return None
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if not 0 < n <= MAX_CORPO:
                self._rifiuta(413, "richiesta troppo grande o vuota")
                return None
            try:
                dati = json.loads(self.rfile.read(n).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                dati = None
            if not isinstance(dati, dict):
                self._rifiuta(400, "JSON non valido")
                return None
            return dati

        def do_POST(self):
            dove = self._dove()
            if dove is None:
                return self._rifiuta(403, "indirizzo non ammesso")
            percorso = urlparse(self.path).path
            if percorso == "/api/voce":
                return self._voce(dove)
            dati = self._corpo()
            if dati is None:
                return
            ip = self.client_address[0]

            # l'accesso dall'app: prima la sfida, poi la firma
            if percorso == "/api/accesso/sfida" and dove == "vpn":
                nonce = c.telefoni.Accessi.sfida(ip)
                return self._json({"sfida": nonce, "ip": ip}) if nonce else self._rifiuta(403, "telefono non abbinato")
            if percorso == "/api/accesso" and dove == "vpn":
                g = c.telefoni.Accessi.accedi(ip, str(dati.get("sfida", "")), str(dati.get("firma", "")))
                if g is None:
                    return self._rifiuta(403, "accesso negato")
                biscotto = f"{COOKIE}={g}; Path=/; HttpOnly; SameSite=Strict"
                return self._json({"ok": True}, altre={"Set-Cookie": biscotto})

            # i telefoni, solo dal PC
            if percorso.startswith("/api/telefoni/"):
                if dove != "pc":
                    return self._rifiuta(403, "i telefoni si gestiscono solo dal PC")
                if percorso == "/api/telefoni/nuovo":
                    try:
                        return self._json({"qr": c.nuovo_abbinamento()})
                    except (PermissionError, RuntimeError, OSError) as e:
                        return self._rifiuta(409, str(e))
                if percorso == "/api/telefoni/annulla":
                    c.abbinamenti.annulla()
                    c.chiudi_abbinamento()
                    return self._json({"ok": True})
                if percorso == "/api/telefoni/revoca":
                    ok = c.revoca(str(dati.get("id", "")))
                    return self._json({"ok": ok}) if ok else self._rifiuta(404, "telefono non trovato")
                return self._rifiuta(404, "non c'è")

            j = self._janice(dove)
            if j is None:
                return self._rifiuta(401, "serve l'accesso dall'app")
            if percorso == "/api/scrivi":
                testo = str(dati.get("testo", "")).strip()
                if not testo:
                    return self._rifiuta(400, "testo vuoto")
                return self._frasi(j.scrivi(testo))
            if percorso == "/api/comando":
                return self._json(j.comando(str(dati.get("nome", ""))))
            if percorso == "/api/proposte/decidi":
                r = j.decidi(str(dati.get("id", "")), dati.get("approva") is True)
                return self._json(r) if "errore" not in r else self._rifiuta(409, r["errore"])
            if percorso == "/api/notifiche/lette":
                if j.s.certezza == "certo":
                    try:
                        notifiche.segna_lette(j.s.persona, int(dati.get("fino", 0)))
                    except (TypeError, ValueError):
                        return self._rifiuta(400, "fino non valido")
                return self._json({"ok": True})
            return self._rifiuta(404, "non c'è")

        def _campanello(self, dove: str, visto: str):
            """GET /api/campanello?visto=N (passo 5, notifiche): risponde appena c'è qualcosa oltre N, o dopo 50 s.
            Dice solo quante novità ci sono, mai cosa: per questo non chiede il gettone. Basta l'indirizzo nella VPN,
            che WireGuard lega alla chiave del telefono (un pacchetto da 10.99.0.x viene solo da quel telefono)."""
            if dove != "vpn":
                return self._rifiuta(403, "il campanello è per i telefoni")
            t = c.telefoni.per_ip(self.client_address[0])
            if t is None:
                return self._rifiuta(403, "telefono non abbinato")
            try:
                n = max(0, int(visto))
            except ValueError:
                n = 0
            persona = c.telefoni.identita(t)[0]
            u = notifiche.aspetta(persona, n, ATTESA_CAMPANELLO) if persona in notifiche.PERSONE else 0
            if u == n and persona not in notifiche.PERSONE:
                time.sleep(ATTESA_CAMPANELLO)            # niente notifiche per questa persona: il telefono aspetta
            try:
                return self._json({"ultimo": u, "nuove": max(0, u - n)})
            except (BrokenPipeError, ConnectionResetError):
                return None

        def _voce(self, dove: str):
            """POST /api/voce: l'audio di un turno, dal telefono e solo dalla VPN. PCM a 16 bit, 16 kHz, mono."""
            from .voce import MAX_BYTE
            if dove != "vpn":
                return self._rifiuta(403, "la voce arriva solo dall'app del telefono")
            origine = self.headers.get("Origin")
            if origine is not None and origine != f"http://{self.headers.get('Host', '')}":
                return self._rifiuta(403, "origine non ammessa")
            if self.headers.get("X-Janice") != "1" or self.headers.get("Content-Type") != "application/octet-stream":
                return self._rifiuta(403, "richiesta non ammessa")
            t = self._telefono()
            if t is None:
                return self._rifiuta(401, "serve l'accesso dall'app")
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if not 0 < n <= MAX_BYTE:
                return self._rifiuta(413, "audio troppo lungo o vuoto")
            pcm = self.rfile.read(n)
            return self._frasi(c.sul_telefono(t).parla(pcm, t, c.orecchio, c.bocca))

        def _frasi(self, frasi):
            """Una riga JSON per frase, mandata appena c'è: la pagina la mostra mentre Janice continua."""
            self._intestazioni(200, "application/x-ndjson; charset=utf-8")
            try:
                for f in frasi:
                    self.wfile.write((json.dumps(f, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
                self.wfile.write(b'{"fine": true}\n')
            except (BrokenPipeError, ConnectionResetError):
                pass                      # la pagina è stata chiusa a metà risposta: la battuta va comunque in memoria

    return Gestore


def gestore_abbinamento(c: Casa):
    """Il piccolo server della rete di casa, aperto solo durante un abbinamento: una sola strada, POST /abbina."""

    class GestoreAbbinamento(BaseHTTPRequestHandler):
        server_version = "Janice"
        sys_version = ""

        def log_message(self, formato, *argomenti):
            pass

        def _json(self, dati, codice=200):
            corpo = json.dumps(dati, ensure_ascii=False).encode("utf-8")
            self.send_response(codice)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(corpo)

        def do_GET(self):
            self._json({"errore": "non c'è"}, 404)

        def do_POST(self):
            if urlparse(self.path).path != "/abbina":
                return self._json({"errore": "non c'è"}, 404)
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                n = -1
            if not 0 < n <= 8 * 1024:
                return self._json({"errore": "richiesta non valida"}, 413)
            try:
                dati = json.loads(self.rfile.read(n).decode("utf-8"))
                if not isinstance(dati, dict):
                    raise ValueError
                return self._json(c.abbina(dati))
            except PermissionError:
                return self._json({"errore": "abbinamento scaduto o non valido: fai un QR nuovo dal PC"}, 403)
            except (ValueError, UnicodeDecodeError) as e:
                return self._json({"errore": str(e) or "richiesta non valida"}, 400)

    return GestoreAbbinamento


class AscoltoVPN:
    """Il server sull'indirizzo di Janice nella VPN, tenuto vivo da solo. Quando il tunnel si riavvia (vpn installa,
    riavvio del servizio, del PC) l'indirizzo sparisce e torna, e un server acceso prima non riceve più niente.
    Ogni OGNI secondi si prova a collegarsi a sé stessi: se non risponde, il server si rifà."""

    OGNI = 10

    def __init__(self, c: Casa):
        self.c, self.ip, self.porta = c, c.vpn["janice"], c.porta
        self.server: ThreadingHTTPServer | None = None
        self._fine = threading.Event()
        self._detto = None

    def _risponde(self) -> bool:
        import socket
        try:
            with socket.create_connection((self.ip, self.porta), timeout=2):
                return True
        except OSError:
            return False

    def _chiudi(self):
        s, self.server = self.server, None
        if s is not None:
            s.shutdown()
            s.server_close()

    def _accendi(self) -> bool:
        try:
            s = ThreadingHTTPServer((self.ip, self.porta), gestore(self.c, self.porta))
        except OSError as e:
            if self._detto != "spenta":
                self.c.stampa(f"  · VPN non raggiungibile su {self.ip} ({e.strerror or e}): per ora solo dal PC,"
                              f" riprovo da solo")
                self._detto = "spenta"
            return False
        s.daemon_threads = True
        threading.Thread(target=s.serve_forever, daemon=True, name="web-vpn").start()
        self.server = s
        if self._detto is not None:
            self.c.stampa(f"  · VPN di nuovo raggiungibile: telefoni su http://{self.ip}:{self.porta}/")
        self._detto = "accesa"
        return True

    def avvia(self) -> bool:
        acceso = self._accendi()
        threading.Thread(target=self._giro, daemon=True, name="vigile-vpn").start()
        return acceso

    def _giro(self):
        while not self._fine.wait(self.OGNI):
            if self.server is not None and self._risponde():
                continue
            self._chiudi()
            self._accendi()

    def ferma(self):
        self._fine.set()
        self._chiudi()


def avvia(c: Casa) -> list[ThreadingHTTPServer]:
    """Il server di 127.0.0.1. Quello della VPN lo tiene AscoltoVPN (c.ascolto_vpn), se la VPN è configurata."""
    server = [ThreadingHTTPServer(("127.0.0.1", c.porta), gestore(c, c.porta))]
    server[0].daemon_threads = True
    c.ascolto_vpn = AscoltoVPN(c) if c.vpn else None
    if c.ascolto_vpn is not None:
        c.ascolto_vpn.avvia()
    return server


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="janice web", description="Janice dal browser del PC e dall'app del telefono")
    ap.add_argument("--ospite", action="store_true", help="dal PC entra come ospite anche dal tuo utente Windows")
    ap.add_argument("--porta", type=int, default=PORTA)
    ap.add_argument("--senza-browser", action="store_true", help="non aprire il browser da solo")
    ap.add_argument("--dettagli", action="store_true", help="mostra eventi e memoria mentre lavora")
    a = ap.parse_args(argv)

    from ... import casa
    from ...nucleo import Sessione
    casa.personalita()                    # si ferma subito se manca
    dettagli = (lambda *x, **k: print("  · " + " ".join(str(v).strip() for v in x))) if a.dettagli else (lambda *x, **k: None)
    s = Sessione("app", ospite=a.ospite, stampa=dettagli)
    print("  · apre la memoria…")
    s.apri_ricordi()
    c = Casa(s, a.porta)
    try:
        from ...infrastruttura import vpn as vpn_janice      # passo 6: aggiunge e toglie i telefoni dalla VPN
        c.al_nuovo_telefono, c.al_telefono_revocato = vpn_janice.aggiungi, vpn_janice.togli
    except ImportError:
        pass
    if c.vpn:
        c.bocca.prepara()                             # la voce per i telefoni si prepara subito, non alla prima frase
    from .. import scadenze                           # i promemoria arrivano al telefono all'ora giusta (passo 5)
    scadenze.avvia(stampa=print)
    from ...strumenti import casella                  # la casella email di Janice, ogni 5 minuti (se è collegata)
    casella.avvia(stampa=print)
    try:
        from ...infrastruttura import ddns            # il nome di casa su internet segue l'IP (DuckDNS, se configurato)
        ddns.tieni_aggiornato(stampa=print)
    except ImportError:
        pass
    server = avvia(c)
    indirizzo = f"http://127.0.0.1:{a.porta}/"
    print(f"\n  ◆ Janice è nel browser: {indirizzo}")
    if c.ascolto_vpn is not None and c.ascolto_vpn.server is not None:
        print(f"    e per i telefoni nella VPN: http://{c.vpn['janice']}:{a.porta}/")
    print("    Ctrl+C per chiudere\n")
    if not a.senza_browser:
        webbrowser.open(indirizzo)
    try:
        server[0].serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        c.chiudi_abbinamento()
        c.bocca.chiudi()
        if c.ascolto_vpn is not None:
            c.ascolto_vpn.ferma()
        for x in server:
            x.server_close()
        print("  · mette via i ricordi…")
        s.chiudi()
        print("  ◆ A presto.\n")
