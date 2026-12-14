# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 8 · Google. Il collegamento con l'account Google di una persona, e la sola strada verso le sue API.

Regole:
  * OAuth con un progetto Google Cloud di tipo «Personal» (solo l'account che l'ha creato può autorizzarlo),
    client «App desktop»; il ritorno dal browser arriva su 127.0.0.1, con PKCE: nessuna porta aperta verso fuori;
  * le autorizzazioni si chiedono un servizio alla volta (include_granted_scopes), sempre le più strette;
  * il token lo tiene solo il blocco 8, cifrato con la protezione di Windows (DPAPI) legata all'utente Windows,
    in <casa>/credenziali/: gli strumenti chiedono «leggi questo», non vedono mai il token;
  * solo gli spazi delle persone con "google": true in persone.json (e spazio attivo); gli ospiti non escono;
  * il registro (registri/<spazio>/uscite.jsonl) dice cosa si è letto, quando e quanti elementi, mai il contenuto.

Il file del client che Google fa scaricare va in <casa>/credenziali/google-client.json. Niente di questa cartella
sta nel codice (.gitignore). Solo libreria standard.

La prima volta (una volta sola, dall'account Google di chi si collega):
  1. https://console.cloud.google.com/auth/overview/personal : progetto in modalità «Personal», tipo «Desktop app»,
     accetta i termini, «Continue», poi «Download JSON» (il segreto non si rivede più dopo aver chiuso la finestra).
  2. Salva il file come <casa>/credenziali/google-client.json.
  3. https://console.cloud.google.com/apis/library : abilita «Google Calendar API» nel progetto (poi Gmail e People
     quando arriveranno quei passi), se la modalità Personal non l'ha già fatto da sola.
  4. Janice.bat google collega calendario

Comandi (dal PC, con l'utente Windows di chi si collega):
  Janice.bat google collega [calendario|posta|contatti ...]   apre il browser per dare il permesso
  Janice.bat google calendari                                  quali calendari copiare, e in quale spazio
  Janice.bat google pulisci-passati [--esegui]                 cancella da Google gli eventi passati (prima è solo una prova)
  Janice.bat google stato                                      cosa è collegato
  Janice.bat google sincronizza                                aggiorna adesso le copie in casa
  Janice.bat google scollega                                   revoca il permesso e cancella il token
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from .. import casa
from . import UscitaRifiutata, _contesto, _registra

AUTORIZZA = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOCA = "https://oauth2.googleapis.com/revoke"
# I permessi più stretti per ogni servizio (proposta, sezione 1). La scrittura arriverà con i passi successivi.
SERVIZI = {
    "calendario": "https://www.googleapis.com/auth/calendar.readonly",
    # scrivere eventi (prendere appuntamenti)
    "calendario-scrittura": "https://www.googleapis.com/auth/calendar.events",
    "posta": "https://www.googleapis.com/auth/gmail.readonly",
    "contatti": "https://www.googleapis.com/auth/contacts.readonly",
}
HOST_API = {"www.googleapis.com", "gmail.googleapis.com", "people.googleapis.com"}
SPAZI_GOOGLE = set(casa.GOOGLE)    # solo chi ha "google": true in persone.json
TEMPO = 20
MASSIMO = 5_000_000                # una pagina di risposta; le copie si scaricano a pagine
ATTESA_BROWSER = 300               # secondi per dare il permesso nel browser

_cache: dict[str, tuple[str, float]] = {}     # spazio -> (token d'accesso, scadenza): solo in memoria
_lock = threading.Lock()


# ---------------------------------------------------------------- dove stanno le credenziali

def _credenziale(nome: str) -> str:
    return casa.percorso("credenziali", nome)


def _client() -> dict:
    p = _credenziale("google-client.json")
    if not os.path.exists(p):
        raise UscitaRifiutata(f"manca {p}: è il file del client OAuth che Google fa scaricare (vedi la guida)")
    with open(p, encoding="utf-8") as f:
        c = json.load(f)
    c = c.get("installed") or c
    if not c.get("client_id"):
        raise UscitaRifiutata("il file del client non ha client_id: serve quello di tipo «App desktop»")
    return c


# ---------------------------------------------------------------- cifratura (DPAPI, solo Windows)

def _proteggi(dati: bytes) -> bytes:
    return _dpapi(dati, True)


def _svela(dati: bytes) -> bytes:
    return _dpapi(dati, False)


def _dpapi(dati: bytes, cifra: bool) -> bytes:
    """CryptProtectData / CryptUnprotectData: solo lo stesso utente Windows, sullo stesso PC, può decifrare."""
    if sys.platform != "win32":
        raise UscitaRifiutata("il token si cifra con la protezione di Windows: serve Windows")
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(dati, len(dati))
    ingresso, uscita = BLOB(len(dati), buf), BLOB()
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    f = crypt32.CryptProtectData if cifra else crypt32.CryptUnprotectData
    ok = f(ctypes.byref(ingresso), "Janice" if cifra else None, None, None, None, 0x1, ctypes.byref(uscita))  # 0x1: senza finestre
    if not ok:
        raise UscitaRifiutata("la protezione di Windows non ha potuto " + ("cifrare" if cifra else "decifrare") + " il token")
    try:
        return ctypes.string_at(uscita.pbData, uscita.cbData)
    finally:
        kernel32.LocalFree(uscita.pbData)


def _file_token(spazio: str) -> str:
    return _credenziale(f"google-{spazio}.dpapi")


def _leggi_token(spazio: str) -> dict | None:
    p = _file_token(spazio)
    if not os.path.exists(p):
        return None
    with open(p, "rb") as f:
        return json.loads(_svela(f.read()))


def _salva_token(spazio: str, t: dict):
    p = _file_token(spazio)
    with open(p + ".tmp", "wb") as f:
        f.write(_proteggi(json.dumps(t).encode()))
    os.replace(p + ".tmp", p)


# ---------------------------------------------------------------- la sola connessione verso Google

def _apri(metodo: str, url: str, intestazioni: dict, corpo: bytes | None = None, massimo: int = MASSIMO) -> bytes:
    """La sola connessione verso Google. Il collaudo la sostituisce con una finta."""
    r = urllib.request.Request(url, data=corpo, headers=intestazioni, method=metodo)
    with urllib.request.urlopen(r, timeout=TEMPO, context=_contesto()) as h:
        dati = h.read(massimo + 1)
    if len(dati) > massimo:
        raise UscitaRifiutata("risposta troppo grande")
    return dati


def _ragione(e) -> str:
    """Il motivo breve che Google dà a un errore (per esempio rateLimitExceeded), senza contenuti."""
    try:
        d = json.loads(e.read() or b"{}").get("error") or {}
        return str((d.get("errors") or [{}])[0].get("reason") or d.get("status") or "")[:60]
    except (ValueError, OSError, AttributeError):
        return ""


def _post_token(campi: dict) -> dict:
    corpo = urllib.parse.urlencode(campi).encode()
    try:
        return json.loads(_apri("POST", TOKEN, {"Content-Type": "application/x-www-form-urlencoded"}, corpo))
    except urllib.error.HTTPError as e:
        raise UscitaRifiutata(f"Google ha rifiutato il token ({e.code}): forse il permesso è stato revocato, "
                              "rifai «google collega»") from e


def _controlla_spazio(spazio: str):
    if spazio not in SPAZI_GOOGLE:
        raise UscitaRifiutata("Google non è collegabile da questo spazio")


def _token_accesso(spazio: str, nuovo: bool = False) -> str:
    with _lock:
        t, scade = _cache.get(spazio, ("", 0))
        if t and not nuovo and time.time() < scade - 60:
            return t
        salvato = _leggi_token(spazio)
        if not salvato or not salvato.get("refresh_token"):
            raise UscitaRifiutata("l'account Google non è collegato: «Janice.bat google collega»")
        c = _client()
        r = _post_token({"client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
                         "refresh_token": salvato["refresh_token"], "grant_type": "refresh_token"})
        _cache[spazio] = (r["access_token"], time.time() + int(r.get("expires_in", 3600)))
        return r["access_token"]


def collegati(spazio: str) -> list[str]:
    """I servizi a cui la persona ha dato il permesso (dal token salvato), senza uscire di casa."""
    try:
        t = _leggi_token(spazio)
    except (UscitaRifiutata, ValueError, OSError):
        return []
    if not t:
        return []
    concessi = set((t.get("scope") or "").split())
    return [s for s, scope in SERVIZI.items() if scope in concessi]


def leggi(url: str, *, spazio: str, strumento: str, cosa: str, causa: str | None = None, massimo: int | None = None) -> dict:
    """Una lettura (GET) da un'API Google, con il token della persona. Restituisce il JSON.
    cosa: che cosa si legge, detto in breve per il registro (mai il contenuto)."""
    u = urllib.parse.urlsplit(url)
    base = dict(strumento=strumento, domanda=cosa, indirizzo=f"https://{u.hostname}{u.path}", causa=causa)
    try:
        _controlla_spazio(spazio)
        if u.scheme != "https" or u.hostname not in HOST_API:
            raise UscitaRifiutata(f"indirizzo non ammesso: {u.hostname}")
        token = _token_accesso(spazio)
    except UscitaRifiutata as e:
        _registra(spazio, esito="rifiutata", motivo=str(e), **base)
        raise
    for tentativo in (0, 1):
        try:
            dati = _apri("GET", url, {"Authorization": f"Bearer {token}", "Accept": "application/json",
                                      "User-Agent": "Janice/0.1 (assistente di casa)"}, *([None, massimo] if massimo else []))
            risposta = json.loads(dati)
            break
        except urllib.error.HTTPError as e:
            if e.code == 401 and tentativo == 0:          # token scaduto prima del previsto: se ne chiede un altro
                token = _token_accesso(spazio, nuovo=True)
                continue
            perche = _ragione(e)
            _registra(spazio, esito="errore", motivo=f"HTTP {e.code} {perche}".strip(), **base)
            raise UscitaRifiutata(f"Google risponde con un errore ({e.code}{', ' + perche if perche else ''})") from e
        except (OSError, ValueError, UscitaRifiutata) as e:
            _registra(spazio, esito="errore", motivo=str(e)[:200], **base)
            raise UscitaRifiutata(f"Google non risponde ({e})") from e
    elementi = len(risposta.get("items") or risposta.get("messages") or risposta.get("connections") or [])
    _registra(spazio, esito="ok", byte=len(dati), elementi=elementi, **base)
    return risposta


def scrivi(metodo: str, url: str, corpo: dict | None, *, spazio: str, strumento: str, cosa: str,
           causa: str | None = None) -> dict:
    """Una scrittura (POST, PATCH, DELETE) verso un'API Google. Solo per azioni già autorizzate dal blocco 7 o
    comandate da chi ha collegato l'account. Il registro tiene anche il contenuto: è un'uscita di dati (proposta,
    sezione 3)."""
    u = urllib.parse.urlsplit(url)
    base = dict(strumento=strumento, domanda=cosa, indirizzo=f"https://{u.hostname}{u.path}", metodo=metodo,
                contenuto=corpo, causa=causa)
    try:
        _controlla_spazio(spazio)
        if metodo not in ("POST", "PATCH", "DELETE"):
            raise UscitaRifiutata(f"metodo non ammesso: {metodo}")
        if u.scheme != "https" or u.hostname not in HOST_API:
            raise UscitaRifiutata(f"indirizzo non ammesso: {u.hostname}")
        if u.path.startswith("/calendar/") and "calendario-scrittura" not in collegati(spazio):
            raise UscitaRifiutata("manca il permesso di scrivere nel calendario: «Janice.bat google collega calendario-scrittura»")
        token = _token_accesso(spazio)
    except UscitaRifiutata as e:
        _registra(spazio, esito="rifiutata", motivo=str(e), **base)
        raise
    dati = json.dumps(corpo).encode() if corpo is not None else None
    for tentativo in (0, 1):
        try:
            intest = {"Authorization": f"Bearer {token}", "Accept": "application/json",
                      "User-Agent": "Janice/0.1 (assistente di casa)"}
            if dati is not None:
                intest["Content-Type"] = "application/json"
            risposta = _apri(metodo, url, intest, dati)
            break
        except urllib.error.HTTPError as e:
            if e.code == 401 and tentativo == 0:
                token = _token_accesso(spazio, nuovo=True)
                continue
            if metodo == "DELETE" and e.code == 410:      # già cancellato
                risposta = b""
                break
            _registra(spazio, esito="errore", motivo=f"HTTP {e.code}", **base)
            raise UscitaRifiutata(f"Google risponde con un errore ({e.code})") from e
        except (OSError, UscitaRifiutata) as e:
            _registra(spazio, esito="errore", motivo=str(e)[:200], **base)
            raise UscitaRifiutata(f"Google non risponde ({e})") from e
    _registra(spazio, esito="ok", **base)
    return json.loads(risposta) if risposta.strip() else {}


# ---------------------------------------------------------------- collegare e scollegare

def _pkce() -> tuple[str, str]:
    verifica = secrets.token_urlsafe(64)
    sfida = base64.urlsafe_b64encode(hashlib.sha256(verifica.encode()).digest()).rstrip(b"=").decode()
    return verifica, sfida


def _aspetta_ritorno(stato: str) -> tuple[http.server.HTTPServer, dict]:
    """Un piccolo server su 127.0.0.1, porta scelta dal sistema, che aspetta il ritorno dal browser una volta."""
    ricevuto: dict = {}

    class Ritorno(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if q.get("state") != stato:
                self.send_response(400)
                self.end_headers()
                return
            ricevuto.update(q)
            ok = "code" in q
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<p style='font-family:sans-serif'>" + (
                "Fatto: Janice ha ricevuto il permesso. Puoi chiudere questa pagina."
                if ok else "Permesso non dato. Puoi chiudere questa pagina.") + "</p>").encode())

        def log_message(self, *a):
            pass

    return http.server.HTTPServer(("127.0.0.1", 0), Ritorno), ricevuto


def collega(spazio: str, servizi: list[str], stampa=print) -> list[str]:
    _controlla_spazio(spazio)
    ignoti = [s for s in servizi if s not in SERVIZI]
    if ignoti:
        raise UscitaRifiutata(f"servizi sconosciuti: {', '.join(ignoti)} (si può: {', '.join(SERVIZI)})")
    c = _client()
    verifica, sfida = _pkce()
    stato = secrets.token_urlsafe(24)
    server, ricevuto = _aspetta_ritorno(stato)
    ritorno = f"http://127.0.0.1:{server.server_port}"
    url = AUTORIZZA + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": ritorno, "response_type": "code",
        "scope": " ".join(SERVIZI[s] for s in servizi), "access_type": "offline", "prompt": "consent",
        "include_granted_scopes": "true", "state": stato, "code_challenge": sfida, "code_challenge_method": "S256"})
    stampa("Apro il browser: entra con il tuo account Google e dai il permesso.")
    stampa(f"Se il browser non si apre, copia questo indirizzo:\n{url}")
    webbrowser.open(url)
    server.timeout = 1
    fine = time.time() + ATTESA_BROWSER
    while not ricevuto and time.time() < fine:
        server.handle_request()
    server.server_close()
    cosa = "collegamento: " + ", ".join(servizi)
    if "code" not in ricevuto:
        motivo = ricevuto.get("error", "tempo scaduto")
        _registra(spazio, esito="rifiutata", motivo=f"permesso non dato ({motivo})", strumento="google", domanda=cosa,
                  indirizzo=AUTORIZZA, causa="persona")
        raise UscitaRifiutata(f"permesso non dato ({motivo})")
    r = _post_token({"client_id": c["client_id"], "client_secret": c.get("client_secret", ""), "code": ricevuto["code"],
                     "code_verifier": verifica, "grant_type": "authorization_code", "redirect_uri": ritorno})
    prima = _leggi_token(spazio) or {}
    t = {"refresh_token": r.get("refresh_token") or prima.get("refresh_token"), "scope": r.get("scope", ""),
         "collegato": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    if not t["refresh_token"]:
        raise UscitaRifiutata("Google non ha dato il token di aggiornamento: riprova")
    _salva_token(spazio, t)
    with _lock:
        _cache[spazio] = (r["access_token"], time.time() + int(r.get("expires_in", 3600)))
    _registra(spazio, esito="ok", strumento="google", domanda=cosa, indirizzo=TOKEN, causa="persona")
    return collegati(spazio)


def scollega(spazio: str) -> bool:
    """Revoca il permesso presso Google e cancella il token. Le copie in casa restano: sono dati della persona."""
    _controlla_spazio(spazio)
    t = _leggi_token(spazio)
    if not t:
        return False
    try:
        _apri("POST", REVOCA, {"Content-Type": "application/x-www-form-urlencoded"},
              urllib.parse.urlencode({"token": t["refresh_token"]}).encode())
        esito = "ok"
    except OSError as e:
        esito = f"errore ({str(e)[:100]}): token cancellato in casa, revoca anche dalla pagina dell'account Google"
    os.remove(_file_token(spazio))
    with _lock:
        _cache.pop(spazio, None)
    _registra(spazio, esito=esito, strumento="google", domanda="scollegamento", indirizzo=REVOCA, causa="persona")
    return True


# ---------------------------------------------------------------- comandi

def _chi() -> str:
    from ..identita import dal_terminale
    persona, spazio, certezza = dal_terminale()
    if certezza != "certo" or spazio not in SPAZI_GOOGLE:
        raise SystemExit("Collegare Google si può solo dall'utente Windows di una persona con \"google\": true in persone.json.")
    return spazio


def main(argv: list[str]):
    sys.stdout.reconfigure(encoding="utf-8")
    comando, resto = (argv[0], argv[1:]) if argv else ("stato", [])
    try:
        spazio = _chi()
        if comando == "collega":
            servizi = collega(spazio, resto or ["calendario"])
            print(f"Collegato. Servizi con permesso: {', '.join(servizi) or 'nessuno'}.")
            if "calendario" in servizi:
                from ..strumenti import calendario
                if spazio not in casa.leggi_json("calendari.json", {}):
                    calendario.scegli(spazio)
                print(calendario.sincronizza(spazio, forza=True))
            if "posta" in servizi:
                from ..strumenti import posta
                print(posta.sincronizza(spazio, forza=True))
        elif comando == "pulisci-passati":
            from ..strumenti import calendario
            esegui, comune = "--esegui" in resto, "--anche-comune" in resto
            print("Cancello da Google gli eventi finiti prima di oggi:" if esegui else
                  "PROVA, non cancello niente. Ecco cosa toglierei da Google (eventi finiti prima di oggi):")
            calendario.pulisci_passati(spazio, esegui=esegui, anche_comune=comune)
            if not esegui:
                print("Per farlo davvero: Janice.bat google pulisci-passati --esegui"
                      + ("" if comune else "  (i calendari comuni, come Family, restano; --anche-comune per toccarli)"))
        elif comando == "calendari":
            from ..strumenti import calendario
            calendario.scegli(spazio)
            print(calendario.sincronizza(spazio, forza=True))
        elif comando == "stato":
            s = collegati(spazio)
            print(f"Servizi con permesso: {', '.join(s)}." if s else "L'account Google non è collegato.")
            from ..strumenti import calendario, posta
            print(calendario.stato(spazio))
            print(posta.stato(spazio))
        elif comando == "sincronizza":
            from ..strumenti import calendario, posta
            s = collegati(spazio)
            if "calendario" in s:
                print(calendario.sincronizza(spazio, forza=True))
            if "posta" in s:
                print(posta.sincronizza(spazio, forza=True))
        elif comando == "scollega":
            print("Permesso revocato e token cancellato. Le copie in casa restano." if scollega(spazio)
                  else "Non c'era nulla da scollegare.")
        else:
            print(__doc__.split("Comandi")[1])
    except UscitaRifiutata as e:
        raise SystemExit(f"Non fatto: {e}")


if __name__ == "__main__":
    main(sys.argv[1:])
