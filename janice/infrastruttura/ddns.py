# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 9 · Infrastruttura: il nome di casa su internet (DNS dinamico), con DuckDNS.

La linea di casa ha un IP pubblico che può cambiare. Fuori casa il telefono cerca Janice per nome (per esempio
casa-esempio.duckdns.org) e il nome deve seguire l'IP. Per questo: DuckDNS,
aggiornato da Janice dal punto d'uscita (blocco 8), con registro. Gratuito e senza conferme mensili.

Cosa esce di casa: solo il nome scelto e il token di DuckDNS. L'IP lo vede DuckDNS dalla connessione stessa (nessun
dato delle persone di casa). Come ogni uscita, passa dalla sola connessione del blocco 8 (uscita._apri) e va nel
registro comune (registri/comune/uscite.jsonl), con il token tolto.

Uso: python -m janice ddns <comando>
  configura <nome> [--token T]   il sottodominio (senza .duckdns.org); il token si incolla quando lo chiede
                     (tasto destro: Ctrl+V nel campo nascosto non va) oppure si passa con --token.
                     Ammette www.duckdns.org in uscita.json e fa di <nome>.duckdns.org l'indirizzo esterno della VPN
  aggiorna           aggiorna adesso
  stato              nome, ultimo IP visto, ultimo aggiornamento

Mentre gira l'interfaccia web (python -m janice web) l'aggiornamento parte da solo ogni OGNI secondi.
Il token sta in C:\\Janice-casa\\credenziali\\ddns.json, mai nel codice.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import sys
import threading
import time
import urllib.parse

from .. import casa

SERVIZIO = "www.duckdns.org"
OGNI = 10 * 60
_NOME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_TOKEN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class ErroreDDNS(RuntimeError):
    pass


def _file() -> str:
    return casa.percorso("credenziali", "ddns.json")


def leggi() -> dict | None:
    p = _file()
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _salva(d: dict):
    p = _file()
    with open(p + ".nuovo", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(p + ".nuovo", p)


def configura(nome: str, token: str) -> str:
    """Salva nome e token, ammette DuckDNS in uscita e cambia l'indirizzo esterno della VPN. Restituisce il nome intero."""
    from .. import uscita
    nome = nome.strip().lower().removesuffix(".duckdns.org")
    token = token.strip().lower()
    if not _NOME.match(nome):
        raise ErroreDDNS("il nome è solo lettere minuscole, cifre e trattini, come l'hai scelto su duckdns.org")
    if not _TOKEN.match(token):
        raise ErroreDDNS("il token di DuckDNS ha la forma xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx: ricopialo dalla pagina")
    _salva({"servizio": "duckdns", "nome": nome, "token": token})
    conf = uscita.configurazione()
    if SERVIZIO not in conf.get("ammessi", []):
        conf.setdefault("ammessi", []).append(SERVIZIO)
        with open(casa.percorso("uscita.json"), "w", encoding="utf-8") as f:
            json.dump(conf, f, ensure_ascii=False, indent=1)
    intero = f"{nome}.duckdns.org"
    try:
        from . import vpn
        vpn.cambia_esterno(intero)
    except Exception as e:                 # noqa: BLE001 — la VPN si può preparare anche dopo, con --esterno
        print(f"  · indirizzo esterno della VPN non cambiato ({e}): usa python -m janice vpn esterno {intero}")
    return intero


def aggiorna() -> dict:
    """Dice a DuckDNS di puntare il nome all'IP da cui arriva la richiesta (quello di casa). Una sola uscita."""
    from .. import uscita
    d = leggi()
    if not d:
        raise ErroreDDNS("non configurato: python -m janice ddns configura <nome>")
    url = "https://" + SERVIZIO + "/update?" + urllib.parse.urlencode(
        {"domains": d["nome"], "token": d["token"], "ip": "", "verbose": "true"})
    visibile = url.replace(d["token"], "…")                    # il token non va nel registro
    base = dict(strumento="ddns", domanda=f"aggiorna {d['nome']}.duckdns.org", indirizzo=visibile, causa=None)
    if SERVIZIO not in uscita.configurazione().get("ammessi", []):
        uscita._registra("comune", esito="rifiutata", motivo=f"indirizzo non ammesso: {SERVIZIO}", **base)
        raise ErroreDDNS(f"{SERVIZIO} non è ammesso in uscita.json")
    try:
        righe = uscita._apri(url, {"User-Agent": "Janice/0.1 (assistente di casa)"}).decode("ascii", "replace").split()
    except (OSError, uscita.UscitaRifiutata) as e:
        uscita._registra("comune", esito="errore", motivo=str(e).replace(d["token"], "…")[:200], **base)
        raise ErroreDDNS(f"DuckDNS non risponde ({e})") from e
    ok = bool(righe) and righe[0] == "OK"
    ip = righe[1] if ok and len(righe) > 1 else None
    cambiato = ok and "UPDATED" in righe
    uscita._registra("comune", esito="ok" if ok else "errore", byte=sum(map(len, righe)),
                     **({"ip": ip, "cambiato": cambiato} if ok else {"motivo": "DuckDNS ha risposto KO (nome o token)"}),
                     **base)
    if not ok:
        raise ErroreDDNS("DuckDNS ha risposto KO: controlla nome e token")
    d.update(ultimo_ip=ip, ultimo=time.strftime("%d/%m/%Y %H:%M:%S"))
    if cambiato:
        d["cambiato"] = d["ultimo"]
    _salva(d)
    return {"nome": f"{d['nome']}.duckdns.org", "ip": ip, "cambiato": cambiato}


def tieni_aggiornato(stampa=print, ogni: int = OGNI) -> threading.Thread | None:
    """Il filo che aggiorna da solo, se il DNS dinamico è configurato. Lo accende l'interfaccia web."""
    if not leggi():
        return None

    def giro():
        while True:
            try:
                r = aggiorna()
                if r["cambiato"]:
                    stampa(f"  · {r['nome']} ora punta a {r['ip']}")
            except ErroreDDNS as e:
                stampa(f"  · DNS dinamico: {e}")
            time.sleep(ogni)

    t = threading.Thread(target=giro, daemon=True, name="ddns")
    t.start()
    return t


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="janice ddns", description="Il nome di casa su internet (DuckDNS)")
    sub = ap.add_subparsers(dest="comando", required=True)
    c = sub.add_parser("configura", help="nome e token di DuckDNS")
    c.add_argument("nome", help="il sottodominio scelto su duckdns.org, senza .duckdns.org")
    c.add_argument("--token", help="il token, se incollarlo nel campo nascosto non va (resta visibile nella finestra)")
    sub.add_parser("aggiorna", help="aggiorna adesso")
    sub.add_parser("stato", help="nome e ultimo aggiornamento")
    a = ap.parse_args(argv)
    try:
        if a.comando == "configura":
            # Nel campo nascosto di Windows Ctrl+V non incolla: tasto destro sì. In alternativa, --token.
            token = a.token or getpass.getpass("  Token di DuckDNS (incollalo col tasto destro, non si vede): ")
            intero = configura(a.nome, token)
            print(f"  · salvato. Provo il primo aggiornamento di {intero}…")
            r = aggiorna()
            print(f"\n  ◆ {r['nome']} punta a {r['ip']}. Si aggiorna da solo mentre gira «Janice.bat web».")
            print("    I telefoni abbinati da ora useranno questo nome fuori casa.\n")
        elif a.comando == "aggiorna":
            r = aggiorna()
            print(f"  ◆ {r['nome']} punta a {r['ip']}" + (" (appena cambiato)" if r["cambiato"] else ""))
        elif a.comando == "stato":
            d = leggi()
            if not d:
                print("  · non configurato: python -m janice ddns configura <nome>")
            else:
                print(f"  ◆ {d['nome']}.duckdns.org · ultimo IP {d.get('ultimo_ip', '—')} · "
                      f"ultimo aggiornamento {d.get('ultimo', 'mai')} · ultimo cambio {d.get('cambiato', '—')}")
    except ErroreDDNS as err:
        print(f"  ✗ {err}")
        sys.exit(1)


if __name__ == "__main__":
    main()
