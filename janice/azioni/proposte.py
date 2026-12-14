# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 7 · L'elenco delle proposte che si approvano solo dall'app («propone», 02 blocco 7).

Una proposta resta nell'elenco finché il proprietario dello spazio non la approva o la scarta dall'app, senza scadenza.
Un sì a voce non basta. Le proposte stanno in <casa>/dati/proposte-<spazio>.jsonl, le decisioni in
<casa>/dati/proposte-decise.jsonl: due file che si allungano soltanto. Ogni decisione va anche nel registro delle
azioni dello spazio.

Chi decide: solo il proprietario dello spazio (per lo spazio comune, una persona di casa), riconosciuto con certezza
dall'app: il telefono abbinato con la sua chiave, oppure il PC con il suo utente Windows.
"""
from __future__ import annotations

import json
import os
import threading

from .. import casa
from .. import strumenti as S
from ..messaggi import CanaliEventi, adesso

_lock = threading.Lock()
_in_esecuzione: set[str] = set()     # proposte approvate dall'app che stanno andando adesso


def approvata_dall_app(causa: str | None) -> bool:
    """Per gli strumenti: questa azione l'ha approvata adesso il proprietario dall'app? (causa «proposta:<id>»)"""
    return bool(causa) and causa.startswith("proposta:") and causa[9:] in _in_esecuzione


def _leggi(nome: str) -> list[dict]:
    p = casa.dati(nome)
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return [json.loads(r) for r in f if r.strip()]


def _decise() -> set[str]:
    return {d["proposta"] for d in _leggi("proposte-decise.jsonl")}


def spazi_di(persona: str) -> list[str]:
    """Gli spazi di cui una persona approva le proposte: il suo e quello comune."""
    return [persona, "comune"] if persona in casa.ATTIVE else []


def descrivi(v: dict) -> str:
    """La proposta in una frase, detta dallo strumento stesso (la sua domanda di conferma, senza «Confermi?»)."""
    s = S.STRUMENTI.get(v.get("azione", ""))
    try:
        if s and s.conferma:
            frase = s.conferma(v.get("parametri") or {}, False)
            return frase.replace(" Confermi?", "").strip()
    except (KeyError, TypeError, AttributeError):
        pass
    return f"{v.get('azione')}: {json.dumps(v.get('parametri') or {}, ensure_ascii=False)}"


def in_attesa(persona: str) -> list[dict]:
    """Le proposte ancora da decidere per questa persona, dalla più recente."""
    decise = _decise()
    fuori = []
    for spazio in spazi_di(persona):
        for v in _leggi(f"proposte-{spazio}.jsonl"):
            if v.get("proposta") and v["proposta"] not in decise:
                fuori.append({"id": v["proposta"], "spazio": spazio, "ora": v.get("ora", ""), "azione": v.get("azione"),
                              "descrizione": descrivi(v), "motivo": v.get("motivo", "")})
    return sorted(fuori, key=lambda x: x["ora"], reverse=True)


def decidi(persona: str, id_: str, approva: bool, da: str, canali: CanaliEventi | None = None) -> str:
    """Approva o scarta una proposta. da: da dove (telefono, pc). Restituisce l'esito, o un errore che inizia con «no:»."""
    from . import registra
    with _lock:
        if id_ in _decise():
            return "no: già decisa"
        trovata = next(((spazio, v) for spazio in spazi_di(persona)
                        for v in _leggi(f"proposte-{spazio}.jsonl") if v.get("proposta") == id_), None)
        if not trovata:
            return "no: proposta non trovata, o non è tua"
        spazio, v = trovata
        with open(casa.dati("proposte-decise.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ora": adesso(), "proposta": id_, "spazio": spazio, "decisa_da": persona, "da": da,
                                "approvata": approva}, ensure_ascii=False) + "\n")
    if not approva:
        registra(spazio, "scartata_dall_app", proposta=id_, azione=v.get("azione"), da=persona, dove=da)
        return "Scartata."
    if v.get("azione") not in S.STRUMENTI:
        return "no: questo strumento non c'è più"
    registra(spazio, "approvata_dall_app", proposta=id_, azione=v["azione"], da=persona, dove=da)
    # Mentre gira, lo strumento può chiedere approvata_dall_app(causa): è l'unico modo di eseguire ciò che si
    # approva «solo dall'app» (per esempio una mail a un indirizzo nuovo).
    _in_esecuzione.add(id_)
    try:
        esito, evento = S.STRUMENTI[v["azione"]].esegui(v.get("parametri") or {}, spazio, f"proposta:{id_}")
    except (KeyError, TypeError, AttributeError, OSError) as e:
        esito, evento = f"Errore: {e}", None
    finally:
        _in_esecuzione.discard(id_)
    registra(spazio, "eseguita", proposta=id_, azione=v["azione"], perche=f"approvata dall'app da {persona} ({da})",
             esito=esito)
    if evento and canali:
        canali.pubblica(evento)
    return esito
