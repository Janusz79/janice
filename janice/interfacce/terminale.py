# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 1 · Interfacce: il terminale. Si scrive a Janice da tastiera, sul PC di casa.

Avvio: python -m janice [terminale] [--ospite]. Qui solo ingresso e uscita: la sessione (chi scrive, conversazione,
memoria, comandi) è quella del nucleo, uguale per ogni interfaccia (janice/nucleo.py). Aspetto in aspetto.py.
"""
from __future__ import annotations

import argparse
import sys

from .. import casa
from ..nucleo import COMANDI, Sessione

from .aspetto import (CORALLO, GRIGIO, LAVANDA, SABBIA, SALVIA, SCURO, Attesa, c, larghezza, riquadro,
                      scrivi_piano)

RIENTRO = 12        # «  ◆ Janice  » occupa 12 colonne: le righe dopo la prima si allineano al testo


def info(testo, colore=GRIGIO):
    print(c("  · " + testo, colore, tenue=True))


def elenco(titolo, voci, vuoto):
    print()
    print(c(f"  {titolo}", SABBIA, grassetto=True))
    for v in voci or []:
        print(c("   • ", SCURO) + v)
    if not voci:
        print(c(f"   {vuoto}", GRIGIO, corsivo=True))
    print()


class Risposta:
    """Stampa le frasi di Janice man mano che arrivano, andando a capo con il rientro giusto."""

    def __init__(self):
        self.col = None

    def frase(self, f):
        if self.col is None:
            print(c("  ◆ ", LAVANDA) + c("Janice", LAVANDA, grassetto=True) + "  ", end="")
            self.col = RIENTRO
        w = larghezza() - 1
        for parola in f.split():
            if self.col > RIENTRO and self.col + 1 + len(parola) > w:
                print("\n" + " " * RIENTRO, end="")
                self.col = RIENTRO
            elif self.col > RIENTRO:
                print(" ", end="")
                self.col += 1
            scrivi_piano(parola, 255)
            self.col += len(parola)

    def fine(self):
        if self.col is not None:
            print()
        print()


def intestazione(persona, spazio, certezza, ricordi, promemoria):
    stato_mem = c("memoria pronta", SALVIA) if ricordi.ok else c("senza memoria", CORALLO)
    righe = [c("◆ ", LAVANDA) + c("Janice", LAVANDA, grassetto=True) + c("  ·  assistente di casa", GRIGIO),
             "",
             c(persona.capitalize(), SABBIA, grassetto=True) + c(f"  ·  spazio {spazio}  ·  ", GRIGIO) + stato_mem]
    if certezza != "certo" and persona != "ospite":
        righe.append(c("identità non verificata: niente azioni nel tuo spazio personale", GRIGIO, corsivo=True))
    for p in promemoria:
        righe.append(c("⏵ promemoria  ", CORALLO) + f"{p['cosa']}, {p['quando']}")
    righe += ["", c("scrivi ", GRIGIO) + c("/aiuto", SABBIA) + c(" per i comandi", GRIGIO)]
    print()
    print(riquadro(righe))
    print()


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(prog="janice terminale", description="Janice dal terminale")
    ap.add_argument("--ospite", action="store_true", help="entra come ospite anche dal tuo utente Windows")
    ap.add_argument("--dettagli", action="store_true", help="mostra eventi e memoria mentre lavora")
    a = ap.parse_args(argv)

    casa.personalita()                    # si ferma subito se manca
    dettagli = (lambda *x, **k: info(" ".join(str(v).strip() for v in x))) if a.dettagli else (lambda *x, **k: None)
    s = Sessione("app", ospite=a.ospite, stampa=dettagli)
    if s.avviso:
        info(s.avviso)
    persona, spazio = s.persona, s.spazio
    with Attesa("apre la memoria"):
        ricordi = s.apri_ricordi()
    intestazione(persona, spazio, s.certezza, ricordi, s.promemoria())
    prompt = c(f"  {persona if persona != 'ospite' else 'ospite'} ", SABBIA, grassetto=True) + c("❯ ", SABBIA)

    try:
        while True:
            try:
                testo = input(prompt).strip()
            except EOFError:
                break
            if not testo:
                continue
            if testo in ("/esci", "/fine"):
                break
            if testo == "/aiuto":
                elenco("Comandi", [c(f"/{k:<11}", SABBIA) + c(v, GRIGIO) for k, v in COMANDI], "")
                continue
            if testo == "/nuova":
                s.nuova()
                print(c("  ─── nuova conversazione " + "─" * (larghezza() - 28), SCURO) + "\n")
                continue
            if testo == "/spesa":
                elenco("Lista della spesa", s.spesa(), "vuota")
                continue
            if testo == "/promemoria":
                elenco("Promemoria", [f"{p['cosa']}" + c(f"  {p['quando']}", GRIGIO) for p in s.promemoria()], "nessuno")
                continue
            if testo == "/eventi":
                elenco("Eventi di questa sessione", [c(e.ora[11:19] + "  ", GRIGIO) + c(e.tipo_evento, SALVIA) + c(f"  {e.fatto}", GRIGIO)
                                                    for e in s.eventi()], "nessuno")
                continue
            if testo.startswith("/"):
                info(f"comando sconosciuto: {testo}  (scrivi /aiuto)", CORALLO)
                continue
            r = s.richiesta(testo)
            print()
            dette, risposta = [], Risposta()
            try:
                with Attesa() as attesa:
                    for f in s.rispondi(r):
                        attesa.ferma()
                        risposta.frase(f)
                        dette.append(f)
            except OSError as e:
                print(c(f"  ✗ il modello non risponde ({e}). Ollama è acceso?", CORALLO))
            risposta.fine()
            s.ricorda(r, dette)
    except KeyboardInterrupt:
        print()
    with Attesa("mette via i ricordi"):
        s.chiudi()
    print(c("  ◆ ", LAVANDA) + c("A presto.", GRIGIO, corsivo=True) + "\n")
