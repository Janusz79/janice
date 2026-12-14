# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 2 · Identità: i telefoni abbinati.

Regole:
  * ogni telefono si abbina in casa, una volta, con un QR mostrato dal PC;
  * il telefono crea una chiave sua nel Keystore di Android, legata al telefono e sbloccata da impronta o volto,
    chiesta all'apertura dell'app e a ogni conferma «solo app»;
  * il telefono parla a Janice sempre dentro la VPN, anche in casa: la chiave WireGuard e l'indirizzo
    nella VPN dicono quale telefono è;
  * dal telefono, alla voce, una persona è certa solo con voce certa + telefono abbinato;
  * ognuno abbina il proprio telefono: come altrove, chi non ha ancora deciso le regole del suo spazio entra come
    ospite.

Cosa sta nella casa (privato):
  vpn.json       la VPN di Janice: rete, indirizzo di Janice, porta, chiave pubblica WireGuard, indirizzo di casa e
                 indirizzo esterno (li scrive la configurazione della VPN, passo 6)
  telefoni.json  i telefoni abbinati: persona, nome, indirizzo nella VPN, chiave WireGuard pubblica, chiave pubblica
                 del Keystore, quando è stato abbinato e se è stato revocato. Solo chiavi pubbliche.

L'abbinamento, passo per passo:
  1. dal PC (identità certa, utente Windows) si chiede un abbinamento: Janice prepara un QR con un segreto usa e getta,
     valido 5 minuti, e la chiave pubblica WireGuard di Janice;
  2. il telefono, sul Wi-Fi di casa, legge il QR, crea la sua chiave WireGuard e la sua chiave nel Keystore, e manda a
     Janice solo le due chiavi pubbliche, con un HMAC fatto col segreto (il segreto non viaggia mai) e una firma
     fatta con la chiave del Keystore (prova che il telefono la possiede davvero);
  3. Janice controlla, assegna un indirizzo nella VPN e lo registra.
Chi ascolta la rete di casa durante l'abbinamento vede solo chiavi pubbliche; chi non ha visto il QR non può
abbinare nulla; chi cambia le chiavi per strada rompe l'HMAC.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from datetime import datetime

from .. import casa
from . import firma

DURATA_ABBINAMENTO = 5 * 60          # secondi di validità del QR
DURATA_SFIDA = 60                    # secondi per firmare una sfida
DURATA_ACCESSO = 30 * 60             # un accesso dall'app scade dopo mezz'ora senza richieste
OSPITE = ("ospite", "ospiti", "sconosciuto")
PERSONE = casa.PERSONE

_lock = threading.RLock()


def _b64url(n: int) -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(n)).rstrip(b"=").decode()


def _adesso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def messaggio_abbinamento(id_: str, nome: str, wg: str, chiave: str) -> bytes:
    """Ciò che il telefono autentica con l'HMAC e firma con la chiave del Keystore. Lo stesso, byte per byte,
    nell'app Android."""
    return "\n".join(("janice-abbina-v1", id_, nome, wg, chiave)).encode("utf-8")


def messaggio_accesso(nonce: str, ip: str) -> bytes:
    return "\n".join(("janice-accesso-v1", nonce, ip)).encode("utf-8")


def _chiave_wg_valida(wg: str) -> bool:
    try:
        return len(base64.b64decode(wg, validate=True)) == 32
    except ValueError:
        return False


# ------------------------------------------------------------------ la VPN e l'elenco

def vpn() -> dict | None:
    """La configurazione della VPN di Janice (vpn.json nella casa), o None se non c'è ancora."""
    v = casa.leggi_json("vpn.json", None)
    if not v:
        return None
    for k in ("rete", "janice", "porta", "chiave_pubblica"):
        if k not in v:
            raise SystemExit(f"vpn.json nella casa: manca «{k}»")
    return v


def _leggi() -> list[dict]:
    return casa.leggi_json("telefoni.json", {}).get("telefoni", [])


def _scrivi(telefoni: list[dict]):
    p = casa.percorso("telefoni.json")
    tmp = p + ".nuovo"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"telefoni": telefoni}, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _registra(spazio: str, cosa: str, **dettagli):
    """Abbinamenti e revoche finiscono nel registro di amministrazione (leggibile da tutte le persone di casa) e in quello dello
    spazio della persona."""
    riga = json.dumps({"ora": _adesso(), "cosa": cosa, **dettagli}, ensure_ascii=False)
    for p in (casa.percorso("registri", "amministrazione.jsonl"), casa.registro(spazio, "telefoni.jsonl")):
        with open(p, "a", encoding="utf-8") as f:
            f.write(riga + "\n")


def elenco(persona: str | None = None, anche_revocati: bool = False) -> list[dict]:
    with _lock:
        return [t for t in _leggi() if (persona is None or t["persona"] == persona)
                and (anche_revocati or not t.get("revocato"))]


def per_ip(ip: str) -> dict | None:
    """Il telefono abbinato (e non revocato) che ha quell'indirizzo nella VPN."""
    with _lock:
        for t in _leggi():
            if t["ip"] == ip and not t.get("revocato"):
                return t
    return None


def identita(t: dict) -> tuple[str, str, str]:
    """(persona, spazio, certezza) di chi scrive dall'app su quel telefono, dopo lo sblocco con impronta o volto.
    È «app» nel senso del blocco 7: identità certa. Chi non ha ancora deciso le regole del suo spazio entra come
    ospite (stessa regola di identita.per_canale)."""
    persona = t["persona"]
    if persona not in casa.ATTIVE:
        return OSPITE
    return persona, persona, "certo"


def revoca(id_: str, persona: str) -> bool:
    """Toglie un telefono: non entra più in Janice. Solo la persona a cui appartiene lo può revocare.
    La chiave WireGuard va tolta anche dalla VPN (lo fa chi chiama, con vpn_peer)."""
    with _lock:
        telefoni = _leggi()
        for t in telefoni:
            if t["id"] == id_ and t["persona"] == persona and not t.get("revocato"):
                t["revocato"] = _adesso()
                _scrivi(telefoni)
                _registra(persona if persona in casa.SPAZI else "comune", "telefono revocato", id=id_, nome=t["nome"])
                Accessi.togli(t["ip"])
                return True
    return False


# ------------------------------------------------------------------ l'abbinamento

class Abbinamenti:
    """Gli abbinamenti in corso: in memoria e basta, ognuno usa e getta e scade da solo."""

    def __init__(self):
        self._in_corso: dict[str, dict] = {}

    def nuovo(self, persona: str, indirizzo_abbinamento: str) -> dict:
        """Il contenuto del QR. persona: chi lo chiede dal PC, riconosciuto con certezza."""
        v = vpn()
        if v is None:
            raise RuntimeError("la VPN di Janice non è ancora configurata (vpn.json nella casa)")
        id_, segreto = _b64url(9), _b64url(32)
        with _lock:
            self._pulisci()
            self._in_corso[id_] = {"persona": persona, "segreto": segreto, "scade": time.monotonic() + DURATA_ABBINAMENTO}
        return {"janice": 1, "id": id_, "segreto": segreto, "abbina": indirizzo_abbinamento,
                "vpn": {"janice": v["janice"], "porta": v["porta"], "chiave": v["chiave_pubblica"],
                        "casa": v.get("casa"), "esterno": v.get("esterno")},
                "scade_tra": DURATA_ABBINAMENTO}

    def in_corso(self) -> bool:
        with _lock:
            self._pulisci()
            return bool(self._in_corso)

    def annulla(self):
        with _lock:
            self._in_corso.clear()

    def _pulisci(self):
        ora = time.monotonic()
        for k in [k for k, a in self._in_corso.items() if a["scade"] < ora]:
            del self._in_corso[k]

    def completa(self, dati: dict) -> dict:
        """Il telefono ha letto il QR e manda le sue chiavi pubbliche. Restituisce ciò che gli serve per la VPN.
        Solleva PermissionError o ValueError se qualcosa non torna (il motivo resta generico verso il telefono)."""
        id_ = str(dati.get("id", ""))
        nome = str(dati.get("nome", "")).strip()[:40] or "telefono"
        wg, chiave = str(dati.get("wg", "")), str(dati.get("chiave", ""))
        mac, firma_b64 = str(dati.get("mac", "")), str(dati.get("firma", ""))
        with _lock:
            self._pulisci()
            a = self._in_corso.get(id_)
            if a is None:
                raise PermissionError("abbinamento scaduto o sconosciuto")
            m = messaggio_abbinamento(id_, nome, wg, chiave)
            atteso = base64.b64encode(hmac.new(a["segreto"].encode(), m, hashlib.sha256).digest()).decode()
            if not hmac.compare_digest(atteso, mac):
                raise PermissionError("abbinamento non valido")
            del self._in_corso[id_]                       # usa e getta, anche se dopo qualcosa non va
            if not _chiave_wg_valida(wg):
                raise ValueError("chiave WireGuard non valida")
            if not firma.verifica(chiave, m, firma_b64):
                raise ValueError("chiave del telefono non valida")
            v = vpn()
            telefoni = _leggi()
            if any(t["wg"] == wg or t["chiave"] == chiave for t in telefoni if not t.get("revocato")):
                raise ValueError("questo telefono è già abbinato")
            ip = _indirizzo_libero(v, telefoni)
            t = {"id": _b64url(6), "persona": a["persona"], "nome": nome, "ip": ip, "wg": wg, "chiave": chiave,
                 "creato": _adesso(), "revocato": None}
            telefoni.append(t)
            _scrivi(telefoni)
            spazio = a["persona"] if a["persona"] in casa.SPAZI else "comune"
            _registra(spazio, "telefono abbinato", id=t["id"], nome=nome, ip=ip)
        return {"telefono": t["id"], "ip": ip, "rete": v["rete"], "janice": v["janice"], "porta": v["porta"],
                "chiave": v["chiave_pubblica"], "casa": v.get("casa"), "esterno": v.get("esterno"), "t": t}


def _indirizzo_libero(v: dict, telefoni: list[dict]) -> str:
    rete = ipaddress.ip_network(v["rete"], strict=False)
    usati = {v["janice"]} | {t["ip"] for t in telefoni}     # anche i revocati: un indirizzo non torna mai a un altro
    for h in rete.hosts():
        if str(h) not in usati:
            return str(h)
    raise ValueError("la rete della VPN è piena")


# ------------------------------------------------------------------ l'accesso dall'app

class Accessi:
    """Accesso dall'app: Janice manda una sfida, il telefono la firma con la chiave del Keystore (sbloccata da
    impronta o volto), Janice dà un gettone che vale finché l'app la usa (scade dopo DURATA_ACCESSO senza richieste).
    Il gettone vale solo da quell'indirizzo della VPN."""

    _sfide: dict[str, tuple[str, float]] = {}       # nonce -> (ip, scadenza)
    _gettoni: dict[str, dict] = {}                  # gettone -> {"ip", "id", "ultimo"}

    @classmethod
    def sfida(cls, ip: str) -> str | None:
        if per_ip(ip) is None:
            return None
        nonce = _b64url(24)
        with _lock:
            ora = time.monotonic()
            for k in [k for k, (_, s) in cls._sfide.items() if s < ora]:
                del cls._sfide[k]
            cls._sfide[nonce] = (ip, ora + DURATA_SFIDA)
        return nonce

    @classmethod
    def accedi(cls, ip: str, nonce: str, firma_b64: str) -> str | None:
        with _lock:
            s = cls._sfide.pop(nonce, None)
        t = per_ip(ip)
        if s is None or s[0] != ip or s[1] < time.monotonic() or t is None:
            return None
        if not firma.verifica(t["chiave"], messaggio_accesso(nonce, ip), firma_b64):
            return None
        gettone = _b64url(32)
        with _lock:
            cls._gettoni[gettone] = {"ip": ip, "id": t["id"], "ultimo": time.monotonic()}
        return gettone

    @classmethod
    def chi(cls, ip: str, gettone: str | None) -> dict | None:
        """Il telefono, se il gettone è valido e viene dal suo indirizzo; allunga la validità."""
        if not gettone:
            return None
        with _lock:
            g = cls._gettoni.get(gettone)
            if g is None or g["ip"] != ip or time.monotonic() - g["ultimo"] > DURATA_ACCESSO:
                cls._gettoni.pop(gettone, None)
                return None
            g["ultimo"] = time.monotonic()
        t = per_ip(ip)
        return t if t is not None and t["id"] == g["id"] else None

    @classmethod
    def togli(cls, ip: str):
        with _lock:
            for k in [k for k, g in cls._gettoni.items() if g["ip"] == ip]:
                del cls._gettoni[k]
