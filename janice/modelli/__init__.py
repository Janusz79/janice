# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 4 · Strato dei modelli. Chi chiede dice quale capacità gli serve, non quale modello.

Quale motore serve ogni capacità lo dice capacita.json nella cartella di casa (se manca, quello di esempio
qui accanto). Per ora lo strato gira dentro lo stesso processo; strato.servi() lo espone come servizio
locale quando servirà a più processi.
"""
from __future__ import annotations

import json
import os

from .. import casa
from .strato import Strato

_strato: Strato | None = None
_conf: dict | None = None


def configurazione() -> dict:
    global _conf
    if _conf is None:
        esempio = os.path.join(os.path.dirname(__file__), "capacita.json")
        with open(esempio, encoding="utf-8") as f:
            _conf = casa.leggi_json("capacita.json", json.load(f))
    return _conf


def strato(stampa=print) -> Strato:
    global _strato
    if _strato is None:
        _strato = Strato(configurazione(), stampa)
    return _strato


def contesto(capacita: str, predefinito: int = 4096) -> int:
    """Quanti token entrano nella memoria di lavoro del motore che serve questa capacità (capacita.json, «contesto»).
    Serve a chi prepara la richiesta per sapere quanto spazio ha, per esempio per i ricordi."""
    conf = configurazione()
    motore = conf.get("capacita", {}).get(capacita, {}).get("motore")
    return int(conf.get("motori", {}).get(motore, {}).get("contesto") or predefinito)


def chiedi(capacita: str, messaggi: list[dict], **argomenti):
    """Pezzi dallo strato: {"tipo": "testo"|"strumenti"|"fine"|"ceduto"|"errore"|"giudizio", ...}."""
    return strato().chiedi({"capacita": capacita, "messaggi": messaggi, **argomenti})


def conversazione(attiva: bool, durata: float = 60):
    strato().turni.conversazione_in_corso(attiva, durata)


def testo(capacita: str, messaggi: list[dict], **argomenti) -> str:
    """Tutta la risposta come testo. Solleva OSError se lo strato restituisce un errore."""
    parti = []
    for p in chiedi(capacita, messaggi, **argomenti):
        if p["tipo"] == "testo":
            parti.append(p["testo"])
        elif p["tipo"] in ("errore", "ceduto"):
            raise OSError(p.get("errore", "ceduto alla conversazione"))
    return "".join(parti)
