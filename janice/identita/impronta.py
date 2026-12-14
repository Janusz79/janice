# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Le impronte della voce: farle, provarle, cancellarle. python -m janice impronta <comando>.

  impronta                                  chi ha un'impronta, fatta quando e con quale motore
  impronta iscrivi <persona> --microfono    legge un testo al microfono (circa un minuto di parlato)
  impronta iscrivi <persona> --file a.wav . da registrazioni già fatte
           (con --aggiungi si somma all'impronta che c'è: voci di giorni e stanze diverse aiutano)
  impronta prova                            parla al microfono e guarda chi riconosce, frase per frase
  impronta prova --file a.wav               lo stesso su una registrazione, a pezzi di 3 secondi
  impronta cancella <persona>               cancella l'impronta: da quel momento quella voce è un ospite

Non si scrive mai audio su disco: dall'audio si fanno i vettori in memoria, e nella casa resta solo quello
(voci/<persona>/impronta.npz). <persona> è una chiave di persone.json; chi non ha ancora deciso le regole del suo
spazio si iscrive solo se è presente e d'accordo.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

import numpy as np

from . import PERSONE
from .. import casa
from . import voce as V

TESTO = """\
Leggi con calma, con la tua voce di sempre, come se parlassi a Janice:

  Ciao Janice, che tempo farà domani? Ricordami di chiamare l'idraulico giovedì mattina.
  Aggiungi alla lista della spesa il latte, le uova e mezzo chilo di farina.
  Stasera vorrei ascoltare un po' di musica tranquilla in salotto, ma non troppo forte.
  Il treno parte alle diciassette e quaranta: a che ora arrivo a Bologna?
  Hey Janice, let's practice some English while I cook dinner.
  What is the weather going to be like this weekend?

Poi continua pure a parlare a ruota libera, di quello che vuoi, finché la barra non è piena.
"""


def leggi_file(percorso: str) -> np.ndarray:
    """Qualsiasi file audio, a 16 kHz mono in [-1, 1]."""
    import av
    c = av.open(percorso)
    r = av.AudioResampler(format="flt", layout="mono", rate=V.FREQ)
    out = [f.to_ndarray().ravel() for fr in c.decode(audio=0) for f in r.resample(fr)]
    out += [f.to_ndarray().ravel() for f in r.resample(None)]
    return np.concatenate(out).astype(np.float32)


def _orecchio():
    from ..interfacce.voce import orecchio   # microfono e rilevatore di parlato
    return orecchio


def solo_parlato(audio: np.ndarray, vad) -> np.ndarray:
    vad.azzera()
    b = 512
    si = [audio[i:i + b] for i in range(0, len(audio) - b + 1, b) if vad(audio[i:i + b]) >= 0.5]
    return np.concatenate(si) if si else np.zeros(0, np.float32)


# ------------------------------------------------------------------ comandi

def mostra():
    print("Impronte della voce (motore attuale: " + os.path.basename(V.MODELLO) + ")\n")
    for p in PERSONE:
        imp = V.leggi_impronta(p)
        if imp is None:
            print(f"  {p:<8} nessuna impronta: alla voce è un ospite")
            continue
        ok = "" if imp["modello"] == os.path.basename(V.MODELLO) else "  ← fatta con un altro motore: va rifatta"
        print(f"  {p:<8} {len(imp['vettori'])} pezzi, {imp['secondi']:.0f} s di parlato, fatta il {imp['fatta'][:16]}{ok}")
    print("\nSoglie: " + ", ".join(f"{k} {v}" for k, v in V.SOGLIE.items()))


def conferma_presente(persona: str) -> bool:
    n = casa.nome(persona)
    print(f"Lo spazio di {n} non è ancora attivo: la sua voce si iscrive solo con {n} qui, d'accordo, e che legge di persona.")
    r = input(f"{n}, sei tu e vuoi farlo adesso? [sì/no] ").strip().lower()
    return r in ("sì", "si", "s", "yes", "y")


def iscrivi(persona: str, file: list[str], microfono: bool, secondi: float, aggiungi: bool):
    if persona not in PERSONE:
        sys.exit(f"Si iscrivono solo le persone di persone.json: {', '.join(PERSONE) or 'nessuna'}.")
    if persona not in casa.ATTIVE and not conferma_presente(persona):
        sys.exit("Va bene: niente impronta.")
    motore = V.Motore()
    orecchio = _orecchio()
    vad = orecchio.Rilevatore()
    if file:
        audio = np.concatenate([solo_parlato(leggi_file(f), vad) for f in file])
    else:
        audio = registra(orecchio, vad, secondi)
    del vad
    durata = len(audio) / V.FREQ
    if durata < 15:
        sys.exit(f"Solo {durata:.0f} s di parlato: ne servono almeno 15 (meglio 45-60). Niente salvato.")
    vettori = [motore(x) for x in V.pezzi(audio, 3.0)]
    del audio
    V.salva_impronta(persona, vettori, motore.nome, durata, aggiungi=aggiungi)
    c = V.centro(np.array(vettori))
    coerenza = float(np.mean([v @ c for v in vettori]))
    print(f"\nImpronta di {persona} salvata: {len(vettori)} pezzi da 3 s, {durata:.0f} s di parlato "
          f"(coerenza dei pezzi {coerenza:.2f}). L'audio non è stato conservato.")
    print("Provala con: python -m janice impronta prova")


def registra(orecchio, vad, secondi: float) -> np.ndarray:
    print(TESTO)
    input("Premi Invio quando sei pronto, poi parla. ")
    mic = orecchio.Microfono()
    mic.avvia()
    parlato, t0 = [], time.time()
    try:
        while len(parlato) * 512 / V.FREQ < secondi and time.time() - t0 < secondi * 4:
            try:
                _, b = mic.blocco()
            except Exception:
                continue
            if vad(b) >= 0.5:
                parlato.append(b)
            fatto = len(parlato) * 512 / V.FREQ / secondi
            print(f"\r  [{'█' * int(fatto * 30):<30}] {fatto * secondi:4.0f} / {secondi:.0f} s di parlato", end="", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        mic.ferma()
    print()
    return np.concatenate(parlato) if parlato else np.zeros(0, np.float32)


def giudizio(r: V.Riconoscitore, audio: np.ndarray, parlato: float | None = None) -> str:
    persona, certezza, pt = r.chi(audio, parlato)
    chi = persona if certezza == "certo" else "ospite"
    return f"{chi:<8} ({certezza:<11}) " + " · ".join(f"{p} {v:+.2f}" for p, v in pt.items())


def prova(file: list[str]):
    r = V.Riconoscitore(PERSONE)
    if not r:
        sys.exit("Nessuna impronta: prima «python -m janice impronta iscrivi <persona> --microfono».")
    if r.scartate:
        print("Impronte fatte con un altro motore, non usate: " + ", ".join(r.scartate))
    orecchio = _orecchio()
    vad = orecchio.Rilevatore()
    if file:
        for f in file:
            a = solo_parlato(leggi_file(f), vad)
            print(f"\n{os.path.basename(f)} ({len(a) / V.FREQ:.0f} s di parlato), a pezzi di 3 s:")
            for i, x in enumerate(V.pezzi(a, 3.0)):
                print(f"  {i * 3:>4} s  {giudizio(r, x)}")
        return
    print("Parla: a ogni pausa ti dico chi ho riconosciuto. Ctrl+C per finire. Non registro niente.\n")
    mic = orecchio.Microfono()
    mic.avvia()
    voce, silenzio = [], 0
    try:
        while True:
            try:
                _, b = mic.blocco()
            except Exception:
                continue
            if vad(b) >= 0.5:
                voce.append(b)
                silenzio = 0
            elif voce:
                silenzio += 1
                if silenzio > 20:                        # circa 0,6 s di silenzio: fine della frase
                    a = np.concatenate(voce)
                    print(f"  {len(a) / V.FREQ:4.1f} s  {giudizio(r, a)}")
                    voce, silenzio = [], 0
    except KeyboardInterrupt:
        pass
    finally:
        mic.ferma()


def cancella(persona: str):
    if V.cancella_impronta(persona):
        print(f"Impronta di {persona} cancellata. Da ora, alla voce, è un ospite.")
    else:
        print(f"{persona} non aveva un'impronta.")


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(prog="janice impronta", description="Le impronte della voce.")
    sub = a.add_subparsers(dest="comando")
    i = sub.add_parser("iscrivi")
    i.add_argument("persona")
    g = i.add_mutually_exclusive_group(required=True)
    g.add_argument("--microfono", action="store_true")
    g.add_argument("--file", nargs="+")
    i.add_argument("--secondi", type=float, default=60)
    i.add_argument("--aggiungi", action="store_true")
    p = sub.add_parser("prova")
    p.add_argument("--file", nargs="+")
    c = sub.add_parser("cancella")
    c.add_argument("persona")
    sub.add_parser("mostra")
    x = a.parse_args(argv)
    if x.comando == "iscrivi":
        iscrivi(x.persona.lower(), x.file, x.microfono, x.secondi, x.aggiungi)
    elif x.comando == "prova":
        prova(x.file)
    elif x.comando == "cancella":
        cancella(x.persona.lower())
    else:
        mostra()


if __name__ == "__main__":
    main()
