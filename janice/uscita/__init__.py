# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 8 · Punto d'uscita. L'unica strada da cui qualcosa esce di casa (principio 7).

Prima versione (piano del System 3 «internet-lettura», primo passo: Wikipedia e meteo). Regole di questa versione, proposte dal piano:
  * solo richieste GET in https, solo verso gli indirizzi ammessi in uscita.json nella casa
    (elenco vuoto = non esce nulla); tutto il resto si rifiuta, e il rifiuto si registra;
  * tempo massimo 10 s, risposta al massimo 200 kB; per un indirizzo si può alzare in uscita.json («massimi_kb»,
    per esempio per leggere intere le voci lunghe di Wikipedia);
  * se la domanda contiene il nome di una persona della casa o della memoria, non esce: sostituirlo
    toglierebbe il senso alla ricerca, e allora resta in casa (principio 7);
  * niente uscite dallo spazio ospiti, né da quello di chi non ha ancora deciso le regole dei suoi dati;
  * ogni uscita, riuscita o rifiutata, va in registri/<spazio>/uscite.jsonl, che si allunga soltanto.
Gli strumenti non aprono mai connessioni da soli: chiamano esci().
"""
from __future__ import annotations

import json
import os
import re
import ssl
import urllib.parse
import urllib.request

from .. import casa
from ..messaggi import adesso

TEMPO = 10
MASSIMO = 200_000
PREDEFINITA = {
    "_nota": "Indirizzi verso cui Janice può fare richieste (solo lettura). Elenco vuoto = non esce nulla. "
             "contatto: un indirizzo o una pagina per l'intestazione User-Agent, come chiede Wikimedia.",
    "ammessi": ["it.wikipedia.org", "en.wikipedia.org", "api.open-meteo.com", "geocoding-api.open-meteo.com",
                "ensemble-api.open-meteo.com"],
    "contatto": "",
}
SPAZI_CHIUSI = {"ospiti": "lo spazio ospiti non esce verso internet",
                **{p: f"lo spazio di {casa.nome(p)} esce solo quando avrà deciso le sue regole"
                   for p in casa.PERSONE if p not in casa.ATTIVE}}


class UscitaRifiutata(Exception):
    pass


def configurazione() -> dict:
    p = os.path.join(casa.CASA, "uscita.json")
    if not os.path.exists(p):
        with open(casa.percorso("uscita.json"), "w", encoding="utf-8") as f:
            json.dump(PREDEFINITA, f, ensure_ascii=False, indent=1)
    return casa.leggi_json("uscita.json", PREDEFINITA)


def nomi_di_persone() -> set[str]:
    """I nomi da non far uscire: le persone di casa e quelle che la memoria conosce."""
    nomi = {*casa.PERSONE, *(n.lower() for n in casa.nomi())}
    try:
        import psycopg
        from ..memoria import postgres
    except ImportError:                    # senza memoria restano i nomi di casa
        return {n for n in nomi if n and n not in ("janice", "ospite")}
    try:                                   # entrambe le basi: anche i nomi conosciuti come ospiti non devono uscire
        postgres.avvia()
        for base, ospiti in zip(postgres.nomi_basi(), (False, True)):
            with postgres.connetti(base, ospiti=ospiti, sola_lettura=True) as c:
                nomi |= {r["nome"].strip().lower() for r in
                         c.execute("SELECT DISTINCT nome FROM esistenti WHERE tipo = 'persona'").fetchall() if r["nome"]}
    except (OSError, psycopg.Error):
        pass
    return {n for n in nomi if n and n not in ("janice", "ospite")}


def contiene_nomi(testo: str, nomi=None) -> list[str]:
    nomi = nomi_di_persone() if nomi is None else nomi
    return [n for n in nomi if re.search(rf"\b{re.escape(n)}\b", testo, re.I)]


def _registra(spazio, **dati):
    with open(casa.registro(spazio, "uscite.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ora": adesso(), **dati}, ensure_ascii=False) + "\n")


def _contesto() -> ssl.SSLContext:
    """I certificati si verificano con l'archivio di Windows, come fa il browser: quello di OpenSSL in Python non
    conosce le radici nuove di Let's Encrypt (Wikipedia, dicembre 2026). truststore (MIT) è già in ogni ambiente;
    senza, si usa la verifica normale. La verifica non si spegne mai."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return ssl.create_default_context()


def _apri(url: str, intestazioni: dict, massimo: int = MASSIMO) -> bytes:
    """La sola connessione verso fuori. Il collaudo la sostituisce con una finta."""
    r = urllib.request.Request(url, headers=intestazioni, method="GET")
    with urllib.request.urlopen(r, timeout=TEMPO, context=_contesto()) as h:
        dati = h.read(massimo + 1)
    if len(dati) > massimo:
        raise UscitaRifiutata("risposta troppo grande")
    return dati


def _massimo(conf: dict, indirizzo: str) -> int:
    """Il limite della risposta per un indirizzo: 200 kB, salvo eccezioni scritte in uscita.json (massimi_kb)."""
    try:
        return int(float((conf.get("massimi_kb") or {}).get(indirizzo, MASSIMO / 1000)) * 1000)
    except (TypeError, ValueError):
        return MASSIMO


def esci(url: str, *, spazio: str, strumento: str, domanda: str, causa: str | None = None) -> dict:
    """Una richiesta GET verso un indirizzo ammesso; restituisce il JSON della risposta.
    domanda è ciò che esce di casa detto in chiaro (per il registro e il controllo dei nomi)."""
    base = dict(strumento=strumento, domanda=domanda, indirizzo=url, causa=causa)
    try:
        if spazio in SPAZI_CHIUSI:
            raise UscitaRifiutata(SPAZI_CHIUSI[spazio])
        u = urllib.parse.urlsplit(url)
        conf = configurazione()
        if u.scheme != "https" or u.hostname not in conf.get("ammessi", []):
            raise UscitaRifiutata(f"indirizzo non ammesso: {u.hostname}")
        nomi = contiene_nomi(urllib.parse.unquote_plus(url) + " " + domanda)
        if nomi:
            raise UscitaRifiutata("la domanda contiene il nome di una persona")
    except UscitaRifiutata as e:
        _registra(spazio, esito="rifiutata", motivo=str(e), **base)
        raise
    agente = "Janice/0.1 (assistente di casa)" + (f" ({conf['contatto']})" if conf.get("contatto") else "")
    try:
        dati = _apri(url, {"User-Agent": agente, "Accept": "application/json"}, _massimo(conf, u.hostname))
        risposta = json.loads(dati)
    except (OSError, ValueError, UscitaRifiutata) as e:
        _registra(spazio, esito="errore", motivo=str(e)[:200], **base)
        raise UscitaRifiutata(f"il servizio non risponde ({e})") from e
    _registra(spazio, esito="ok", byte=len(dati), **base)
    return risposta
