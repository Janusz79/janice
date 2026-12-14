# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Dove stanno le cose di casa: tutto ciò che è privato resta fuori dal codice.

Il codice è pubblico (Apache-2.0). Memoria, personalità, configurazione, registri e chi vive in casa sono privati
e stanno nella cartella di casa, indicata da JANICE_CASA. Il codice non contiene nomi di persone:

  personalita.txt        le istruzioni di carattere e di stile (obbligatoria)
  persone.json           chi vive in casa: nomi e regole di ogni spazio personale (vedi persone(), qui sotto)
  capacita.json          quale motore serve ogni capacità (se manca, quella di esempio nel codice)
  livelli.json           livello di ogni azione, deciso dagli utenti (se manca: tutte «propone»)
  dati/                  spesa.json, promemoria.json, copie-memoria/ (copie di sicurezza della memoria)
  postgres/              i dati di Postgres: la memoria (memoria/postgres.py)
  credenziali/           postgres.json (utenti e password del database), Google...
  registri/<spazio>/     azioni.jsonl, uno per spazio (decisione del 10/12/2026, condizione 5)
  identita.json          utenti Windows → persone (riconoscimento della macchina)
  voci/<persona>/        impronta.npz: l'impronta della voce (solo vettori, mai audio; dato biometrico)
  dizionario.txt         come pronunciare nomi e parole inglesi (voce)
  modelli/               modelli locali piccoli (multilingual-e5-small, Smart Turn)

I programmi grandi (ambiente Python, Ginevra, modelli dell'orecchio) stanno in PROGRAMMI, qui sotto.
"""
from __future__ import annotations

import json
import os

CODICE = os.path.dirname(os.path.abspath(__file__))
CASA = os.environ.get("JANICE_CASA", r"C:\Janice-casa")
MODELLI_SIGNIFICATI = os.path.join(CASA, "modelli", "hub")


def _leggi_persone() -> dict[str, dict]:
    """Le persone di casa, da persone.json:

      {"persone": {"anna": {"nome": "Anna", "spazio_attivo": true, "google": true},
                   "bruno": {"nome": "Bruno", "spazio_attivo": false}}}

    La chiave (minuscola, senza spazi) è anche il nome dello spazio personale. spazio_attivo dice se quella persona
    ha già deciso le regole dei suoi dati: finché è false entra come ospite, il suo spazio non si rilegge di notte, non
    esce verso internet né nell'esportazione del System 3, e la sua voce si iscrive solo con lei presente e d'accordo.
    google dice chi può collegare il suo account Google (blocco 8, uscita/google.py); vale solo se lo spazio è attivo.
    Senza il file non c'è nessuna persona: tutti sono ospiti."""
    p = os.path.join(CASA, "persone.json")
    if not os.path.exists(p):
        return {}
    with open(p, encoding="utf-8") as f:
        dati = json.load(f).get("persone", {})
    return {k.strip().lower(): {"nome": v.get("nome", k), "spazio_attivo": bool(v.get("spazio_attivo", False)),
                                "google": bool(v.get("google", False))}
            for k, v in dati.items() if k.strip().lower() not in ("comune", "ospiti", "ospite")}


PERSONE_DI_CASA = _leggi_persone()
PERSONE = tuple(PERSONE_DI_CASA)                                         # gli spazi personali
ATTIVE = tuple(k for k, v in PERSONE_DI_CASA.items() if v["spazio_attivo"])
SPAZI = (*PERSONE, "comune", "ospiti")
GOOGLE = tuple(k for k in ATTIVE if PERSONE_DI_CASA[k]["google"])        # chi ha Google collegabile


def nome(persona: str) -> str:
    """Il nome con cui Janice chiama una persona di casa (la chiave, se non è in persone.json)."""
    return PERSONE_DI_CASA.get(persona, {}).get("nome", persona)


def nomi() -> list[str]:
    return [v["nome"] for v in PERSONE_DI_CASA.values()]


def chi_vive_in_casa() -> str:
    """La frase sulle persone di casa per le istruzioni dei modelli, dai nomi di persone.json."""
    n = nomi()
    if not n:
        return "in casa non è registrato nessuno."
    if len(n) == 1:
        return f"in casa vive {n[0]}."
    return f"in casa vivono {', '.join(n[:-1])} e {n[-1]}."

# Programmi e modelli grandi: si possono riscaricare e non sono privati, quindi stanno fuori dalla casa, nella
# cartella dei programmi (architettura unica). Un solo ambiente Python:
# chi lancia un processo figlio (memoria, voce) usa lo stesso Python con cui gira (sys.executable).
PROGRAMMI = os.environ.get("JANICE_PROGRAMMI", r"C:\Janice-programmi")
MODELLI_ORECCHIO = os.environ.get("JANICE_MODELLI_ORECCHIO", os.path.join(PROGRAMMI, "modelli"))   # faster-whisper
ZONOS = os.environ.get("JANICE_ZONOS", os.path.join(PROGRAMMI, "zonos3"))                          # Ginevra


def percorso(*parti) -> str:
    p = os.path.join(CASA, *parti)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def dati(nome: str) -> str:
    return percorso("dati", nome)


def registro(spazio: str, nome: str) -> str:
    assert spazio in SPAZI, spazio
    return percorso("registri", spazio, nome)


def leggi_json(nome: str, predefinito):
    """Un file JSON della casa; se non c'è, il valore predefinito."""
    p = os.path.join(CASA, nome)
    if not os.path.exists(p):
        return predefinito
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def personalita() -> str:
    p = os.path.join(CASA, "personalita.txt")
    if not os.path.exists(p):
        raise SystemExit(f"Manca {p}: è la personalità di Janice, privata, e non sta nel codice.")
    with open(p, encoding="utf-8") as f:
        return f.read()
