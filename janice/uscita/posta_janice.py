# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 8 · La casella email di Janice: IMAP per leggere, SMTP per spedire. L'unica strada della sua posta.

Regole (principio 10; principio 9, rev. 11; proposta-email-janice.md):
  * la casella è di Janice, non di una persona: la copia sta nello spazio comune e il registro è registri/comune/uscite.jsonl;
  * IMAP e SMTP sono standard: si cambia fornitore cambiando solo la configurazione, mai il codice (principio 1);
  * la password la tiene solo questo modulo, cifrata con la protezione di Windows (DPAPI), come il token Google;
  * ogni mail spedita dichiara che viene da un'assistente AI: nome del mittente, intestazione e firma fissa;
  * nel registro va chi riceve, l'oggetto e quanto è lunga la mail, mai il testo; delle letture solo quante.

Configurazione (nella casa, privata): posta-janice.json
  {"indirizzo": "janice@...", "imap": "imap.esempio.it", "porta_imap": 993, "smtp": "smtp.esempio.it",
   "porta_smtp": 465, "utente": "janice@...", "avvisa": ["<persona>"], "per_conto_di": ["<persona>"],
   "persone": {"<persona>": "indirizzo@..." oppure [...]}, "rubrica": {"Nome Cognome": "indirizzo@..."}, "testi": {...}}
  avvisa: chi riceve una notifica quando arriva posta; per_conto_di: i nomi che Janice dice a chi le scrive;
  persone: gli indirizzi delle persone di casa; rubrica: i contatti noti (si scrive con conferma).

Uso:
  Janice.bat posta-janice collega      chiede server, utente e password, prova l'accesso e salva
  Janice.bat posta-janice stato        cosa c'è in casa e quando si è controllato l'ultima volta
  Janice.bat posta-janice sincronizza  controlla adesso le mail nuove (e fa lo smistamento)
  Janice.bat posta-janice scollega     cancella la password salvata
"""
from __future__ import annotations

import contextlib
import email.utils
import getpass
import imaplib
import json
import os
import smtplib
import sys
from email.message import EmailMessage

from .. import casa
from . import UscitaRifiutata, _contesto, _registra
from . import google

TEMPO = 30
MASSIMO_MAIL = 30_000_000
FIRMA = "\n\n--\nJanice, assistente AI di casa che risponde per conto di {nomi}. Questa mail è stata scritta da un'AI."
FILE = "posta-janice.json"


def configurazione() -> dict:
    return casa.leggi_json(FILE, {})


def _salva_conf(conf: dict):
    p = casa.percorso(FILE)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(conf, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def _file_password() -> str:
    return casa.percorso("credenziali", "posta-janice.dpapi")


def collegata() -> bool:
    c = configurazione()
    return bool(c.get("indirizzo") and c.get("imap") and c.get("smtp")) and os.path.exists(_file_password())


def indirizzo() -> str:
    return (configurazione().get("indirizzo") or "").lower()


def _password() -> str:
    with open(_file_password(), "rb") as f:
        return google._svela(f.read()).decode()


def _salva_password(pw: str):
    p = _file_password()
    with open(p + ".tmp", "wb") as f:
        f.write(google._proteggi(pw.encode()))
    os.replace(p + ".tmp", p)


def indirizzi_di_casa(conf: dict | None = None) -> list[tuple[str, str]]:
    """[(persona, indirizzo)] delle persone di casa: quelli in «persone» (uno o un elenco per persona), più
    <persona>@<dominio di Janice>, che è un indirizzo della famiglia. Il primo di ogni persona è il suo principale."""
    conf = configurazione() if conf is None else conf
    fuori = []
    for p, ind in (conf.get("persone") or {}).items():
        for i in ([ind] if isinstance(ind, str) else ind or []):
            fuori.append((p, i.strip().lower()))
    dominio = (conf.get("indirizzo") or "").lower().partition("@")[2]
    if dominio:
        fuori += [(p, f"{p}@{dominio}") for p in casa.ATTIVE]
    visti, unici = set(), []
    for p, i in fuori:
        if i and i not in visti:
            visti.add(i)
            unici.append((p, i))
    return unici


def nomi_per_conto_di(conf: dict | None = None) -> list[str]:
    conf = configurazione() if conf is None else conf
    chi = conf.get("per_conto_di") or conf.get("avvisa") or []
    return [casa.nome(p) for p in chi if p in casa.PERSONE]


def firma(conf: dict | None = None) -> str:
    n = nomi_per_conto_di(conf)
    return FIRMA.format(nomi=" e ".join(n) if n else "chi vive in casa")


# ---------------------------------------------------------------- le sole connessioni verso il fornitore

def _imap(conf: dict) -> imaplib.IMAP4:
    """La connessione IMAP (TLS, certificato verificato). Il collaudo la sostituisce con una finta."""
    im = imaplib.IMAP4_SSL(conf["imap"], int(conf.get("porta_imap") or 993), ssl_context=_contesto(), timeout=TEMPO)
    im.login(conf.get("utente") or conf["indirizzo"], _password())
    return im


def _smtp(conf: dict) -> smtplib.SMTP:
    porta = int(conf.get("porta_smtp") or 465)
    if porta == 465:
        s = smtplib.SMTP_SSL(conf["smtp"], porta, context=_contesto(), timeout=TEMPO)
    else:
        s = smtplib.SMTP(conf["smtp"], porta, timeout=TEMPO)
        s.starttls(context=_contesto())
    s.login(conf.get("utente") or conf["indirizzo"], _password())
    return s


@contextlib.contextmanager
def casella(cosa: str, causa: str | None = None):
    """Una sessione IMAP sulla casella di Janice. cosa: che cosa si fa, in breve, per il registro."""
    base = dict(strumento="posta-janice", domanda=cosa, indirizzo="imap", causa=causa)
    if not collegata():
        _registra("comune", esito="rifiutata", motivo="casella non collegata", **base)
        raise UscitaRifiutata("la casella di Janice non è collegata")
    conf = configurazione()
    try:
        im = _imap(conf)
    except (OSError, imaplib.IMAP4.error) as e:
        _registra("comune", esito="errore", motivo=str(e)[:200], **base)
        raise UscitaRifiutata(f"la casella non risponde ({e})") from e
    try:
        yield im
    except (OSError, imaplib.IMAP4.error) as e:
        _registra("comune", esito="errore", motivo=str(e)[:200], **base)
        raise UscitaRifiutata(f"la casella non risponde ({e})") from e
    else:
        _registra("comune", esito="ok", **base)
    finally:
        with contextlib.suppress(Exception):
            im.logout()


def nuova_mail(a: str, oggetto: str, testo: str, *, automatica: bool = False,
               in_risposta_a: str | None = None) -> EmailMessage:
    """Una mail di Janice, già con i segni che dice di essere un'AI. Il testo è solo testo: niente HTML, niente allegati."""
    conf = configurazione()
    m = EmailMessage()
    m["From"] = email.utils.formataddr(("Janice (assistente AI)", conf.get("indirizzo", "")))
    m["To"] = a
    m["Subject"] = oggetto
    m["Date"] = email.utils.formatdate(localtime=True)
    m["Message-ID"] = email.utils.make_msgid(domain=(conf.get("indirizzo") or "@janice").split("@")[-1])
    m["X-Janice"] = "assistente AI; questa mail è stata scritta da un'AI"
    if automatica:                       # RFC 3834: chi riceve non risponde in automatico, niente catene
        m["Auto-Submitted"] = "auto-replied"
        m["X-Auto-Response-Suppress"] = "All"
    if in_risposta_a:
        m["In-Reply-To"] = in_risposta_a
        m["References"] = in_risposta_a
    m.set_content(testo.rstrip() + firma(conf))
    return m


def invia(m: EmailMessage, *, causa: str | None, motivo: str) -> None:
    """Spedisce una mail di Janice. motivo: perché parte (livello, deroga, conferma di chi), per il registro."""
    conf = configurazione()
    destinatari = [a for _, a in email.utils.getaddresses(m.get_all("To", []) + m.get_all("Cc", []))]
    base = dict(strumento="posta-janice", domanda="spedisce una mail", indirizzo="smtp", causa=causa,
                destinatari=destinatari, oggetto=str(m["Subject"])[:200], motivo=motivo)
    try:
        if not collegata():
            raise UscitaRifiutata("la casella di Janice non è collegata")
        if email.utils.parseaddr(str(m["From"]))[1].lower() != indirizzo():
            raise UscitaRifiutata("Janice spedisce solo dal suo indirizzo")
        if "X-Janice" not in m or "Questa mail è stata scritta da un'AI" not in m.get_content():
            raise UscitaRifiutata("una mail di Janice deve dire che viene da un'AI")
        if m.is_multipart():
            raise UscitaRifiutata("niente allegati dalla casella di Janice")
        if not destinatari:
            raise UscitaRifiutata("manca il destinatario")
    except UscitaRifiutata as e:
        _registra("comune", esito="rifiutata", motivo_rifiuto=str(e), **base)
        raise
    try:
        s = _smtp(conf)
        try:
            s.send_message(m)
        finally:
            with contextlib.suppress(Exception):
                s.quit()
    except (OSError, smtplib.SMTPException) as e:
        _registra("comune", esito="errore", motivo_rifiuto=str(e)[:200], **base)
        raise UscitaRifiutata(f"la mail non è partita ({e})") from e
    _registra("comune", esito="ok", byte=len(m.as_bytes()), **base)


# ---------------------------------------------------------------- comandi

def _chiedi(testo: str, predefinito: str = "") -> str:
    r = input(f"{testo}{f' [{predefinito}]' if predefinito else ''}: ").strip()
    return r or predefinito


def _numero(testo: str, predefinito: int) -> int:
    """Un numero di porta: se la risposta non è un numero si richiede, invece di fermarsi con un errore."""
    while True:
        r = _chiedi(testo + " (Invio per lasciare quella tra parentesi)", str(predefinito))
        if r.isdigit():
            return int(r)
        print(f"  «{r}» non è un numero di porta: scrivi solo il numero, per esempio {predefinito}.")


def _chiedi_password() -> str:
    """La password della casella. Si può incollare (tasto destro o Ctrl+V); chi vuole vederla mentre la scrive può,
    e alla fine lo schermo si pulisce, così non resta nel terminale."""
    if _si("Vuoi vedere la password mentre la scrivi?"):
        pw = input("Password della casella: ")
        os.system("cls" if sys.platform == "win32" else "clear")
        print("Password presa (lo schermo è stato pulito).")
        return pw.strip()
    return getpass.getpass("Password della casella (non si vede; puoi anche incollarla con il tasto destro): ").strip()


def _si(testo: str) -> bool:
    return _chiedi(testo + " (s/n)", "n").lower().startswith("s")


def collega():
    conf = configurazione()
    print("Casella email di Janice. I dati restano nella casa; la password si cifra con la protezione di Windows.\n")
    conf["indirizzo"] = _chiedi("Indirizzo di Janice", conf.get("indirizzo", "")).lower()
    conf["imap"] = _chiedi("Server IMAP (per esempio imap.purelymail.com)", conf.get("imap", ""))
    conf["porta_imap"] = _numero("Porta IMAP", int(conf.get("porta_imap", 993)))
    conf["smtp"] = _chiedi("Server SMTP (per esempio smtp.purelymail.com)", conf.get("smtp", ""))
    conf["porta_smtp"] = _numero("Porta SMTP (465 oppure 587)", int(conf.get("porta_smtp", 465)))
    conf["utente"] = _chiedi("Nome utente", conf.get("utente") or conf["indirizzo"])
    pw = _chiedi_password()
    _salva_password(pw)
    print("Provo ad entrare…")
    try:
        _imap(conf).logout()
        print("  IMAP: ok")
        s = _smtp(conf)
        s.quit()
        print("  SMTP: ok")
    except (OSError, imaplib.IMAP4.error, smtplib.SMTPException) as e:
        print(f"  Non riesco a entrare: {e}\n  Controlla server, porte e password e rilancia «posta-janice collega».")
        _salva_conf(conf)
        return
    persone = list(casa.ATTIVE)
    if persone and not conf.get("avvisa"):
        chi = _chiedi(f"A chi mando una notifica quando arriva posta per Janice ({', '.join(persone)})", persone[0])
        conf["avvisa"] = [p.strip().lower() for p in chi.split(",") if p.strip().lower() in casa.ATTIVE]
    if not conf.get("per_conto_di"):
        conf["per_conto_di"] = list(conf.get("avvisa") or [])
    conf.setdefault("persone", {})
    for p in casa.ATTIVE:
        a = _chiedi(f"Indirizzo email di {casa.nome(p)} (vuoto per nessuno)", conf["persone"].get(p, ""))
        if a:
            conf["persone"][p] = a.lower()
    conf.setdefault("rubrica", {})
    _salva_conf(conf)
    print(f"\nSalvato in {casa.percorso(FILE)}.")
    from . import configurazione as conf_uscita
    u = conf_uscita()
    if not u.get("contatto") and _si(f"Uso {conf['indirizzo']} come contatto nelle richieste a Wikipedia?"):
        u["contatto"] = conf["indirizzo"]
        with open(casa.percorso("uscita.json"), "w", encoding="utf-8") as f:
            json.dump(u, f, ensure_ascii=False, indent=1)
        print("  Fatto (uscita.json, «contatto»).")
    livelli = casa.leggi_json("livelli.json", {})
    if livelli.get("scrivi_mail") != "agisce_da_sola" and _si(
            "Imposto i livelli approvati per scrivere mail (da sola a voi di casa, con conferma ai contatti noti)?"):
        livelli["scrivi_mail"] = "agisce_da_sola"
        with open(casa.percorso("livelli.json"), "w", encoding="utf-8") as f:
            json.dump(livelli, f, ensure_ascii=False, indent=1)
        print("  Fatto (livelli.json). Agli indirizzi nuovi si scrive comunque solo dall'app.")
    print("\nDal prossimo avvio del server web Janice controlla la casella ogni 5 minuti.")


def scollega():
    p = _file_password()
    if os.path.exists(p):
        os.replace(p, p + ".tolta")
        with open(p + ".tolta", "wb") as f:
            f.write(b"")
    print("Password tolta: Janice non entra più nella sua casella. La copia delle mail resta in casa.")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:] if argv is None else argv
    comando = argv[0] if argv else "stato"
    from ..strumenti import casella as c
    if comando == "collega":
        collega()
    elif comando == "sincronizza":
        print(c.sincronizza(stampa=print))
    elif comando == "scollega":
        scollega()
    elif comando == "stato":
        print(f"Casella di Janice: {indirizzo() or 'nessun indirizzo'}, "
              f"{'collegata' if collegata() else 'non collegata'}.")
        print(c.stato())
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
