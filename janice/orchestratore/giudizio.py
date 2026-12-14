# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""La frase captata dal microfono è rivolta a Janice? Prima il System 1, poi, se è incerto, il modello.

Il System 1 (capacità «giudica_rapido», sul processore, circa 30 ms) decide fuori dalla finestra d'ascolto.
Nella finestra dopo una risposta di Janice il seguito è la regola: basta un sì del System 1, altrimenti decide
il modello («giudica»).
"""
from __future__ import annotations

from .. import modelli
from ..modelli import gpu

GIUDIZIO = """Sei il filtro d'ascolto di Janice, l'assistente AI di una casa. Ricevi una frase captata dal microfono, trascritta in automatico (può avere errori: «Genis», «Giannis» sono quasi sempre «Janice»).
Decidi se la frase è rivolta a Janice, cioè le chiede o le dice qualcosa. Rispondi con una sola lettera: S se è rivolta a Janice, N se no (per esempio se parla di Janice con un'altra persona, se è la TV, o se è un discorso tra persone)."""

GIUDIZIO_SEGUITO = """Sei il filtro d'ascolto di Janice, l'assistente AI di una casa. Janice ha appena finito di parlare con una persona e la sta ascoltando. Ricevi la frase captata subito dopo, trascritta in automatico (può avere errori).
Quasi sempre è il seguito della conversazione con Janice: una risposta alla sua domanda, un racconto, un'informazione, un commento, una nuova richiesta. Anche se non chiede niente e non nomina Janice, è rivolta a lei.
Rispondi N solo se è chiaramente rivolta a un'altra persona (per esempio la chiama per nome: «Marta, ...») o se è chiaramente la TV o un discorso che non c'entra. Rispondi con una sola lettera: S o N."""


def rivolta_a_janice(testo: str, ultima_di_janice: str | None = None, stampa=lambda *x: None) -> bool:
    """Fuori dalla finestra decide il System 1; il modello solo se è incerto.
    Nella finestra (prima il System 1, il modello solo se serve): un sì sicuro
    del System 1 basta; un no o un dubbio passano al modello, perché nella finestra il seguito è la regola e
    il System 1 non conosce la conversazione (un «no, lascia stare» senza nome per lui non è rivolto a Janice).
    Così di solito si evita una richiesta a Gemma (fino a 2 s, misurato il 14/12/2026), che in più le faceva
    rileggere da capo la conversazione al turno dopo."""
    try:
        g = next(p for p in modelli.chiedi("giudica_rapido", [{"role": "user", "content": testo}]) if p["tipo"] == "giudizio")
        stampa(f"      [misura] System 1: {g['valore']} (p={g['p']}){' nella finestra' if ultima_di_janice else ''}")
        if g["valore"] == "si" or (g["valore"] == "no" and not ultima_di_janice):
            return g["valore"] == "si"
    except (StopIteration, KeyError) as e:
        stampa(f"      [misura] System 1 non disponibile: {e}")
    contesto = f"Janice ha appena detto: «{ultima_di_janice}»\n" if ultima_di_janice else ""
    with gpu.turno:
        risposta = modelli.testo("giudica", [
            {"role": "system", "content": GIUDIZIO_SEGUITO if ultima_di_janice else GIUDIZIO},
            {"role": "user", "content": f"{contesto}Frase captata: «{testo}»\nRispondi S o N."}], temperatura=0, massimo=10)
    return risposta.strip().upper().startswith("S")
