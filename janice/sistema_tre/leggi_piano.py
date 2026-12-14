# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Janice presenta a voce un piano del System 3: legge presentazione.txt, un paragrafo alla volta.

Per ora legge e basta: non ascolta e non approva.
La voce è quella di Janice, Ginevra di ZONOS3-Mini. La genera voce_frasi.py tramite interfacce/voce/ginevra.py,
lo stesso processo della conversazione, con le stesse scelte (seme, temperatura, dizionario, virgole sul nome): accende
il server di ZONOS3 se serve e lo spegne alla fine. Solo processore, niente scheda video.

  python -m janice piano                 l'ultimo piano in piani\\
  python -m janice piano <piano>         un piano preciso (nome della cartella o percorso)
  python -m janice piano --senza-voce    scrive soltanto
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import sys
import threading

from .. import casa
from ..interfacce.voce import ginevra

PIANI = casa.percorso("sistema-tre", "piani", "x")[:-2]


def trova(piano: str | None) -> str:
    if piano:
        c = os.path.normpath(piano if os.path.isabs(piano) else os.path.join(PIANI, piano))
    else:
        tutti = sorted(d for d in os.listdir(PIANI) if os.path.isdir(os.path.join(PIANI, d))) if os.path.isdir(PIANI) else []
        if not tutti:
            sys.exit(f"Nessun piano in {PIANI}")
        c = os.path.join(PIANI, tutti[-1])
    f = os.path.join(c, "presentazione.txt")
    if not os.path.isfile(f):
        sys.exit(f"Manca la presentazione: {f}")
    return f


def paragrafi(f: str) -> list[str]:
    with open(f, encoding="utf-8") as d:
        testo = d.read()
    return [" ".join(p.split()) for p in testo.split("\n\n") if p.strip()]


class Voce:
    """voce_frasi.py: riceve {"frase", "lingua", "turno"} e {"fine_turno"}, risponde con pronta (e freq), pcm
    (audio int16 in base64), fine_frase, errore. Non suona: suona questo script. Ogni paragrafo è un turno.
    Si mandano tutti subito: mentre uno suona, il seguente si sta già generando. Un paragrafo si suona solo quando
    è generato tutto, così non ci sono vuoti a metà (la voce di Ginevra arriva a scatti)."""

    def __init__(self):
        self.eventi: queue.Queue = queue.Queue()
        self.audio: dict[int, list[bytes]] = {}
        self.p = ginevra.accendi()
        self.freq = None
        threading.Thread(target=self._leggi, daemon=True).start()

    def _leggi(self):
        for riga in self.p.stdout:
            try:
                e = json.loads(riga)
            except ValueError:
                continue
            if "pcm" in e:
                self.audio.setdefault(e.get("turno"), []).append(base64.b64decode(e["pcm"]))
            else:
                self.eventi.put(e)
        self.eventi.put({"errore": "la voce si è chiusa"})

    def aspetta(self, chiave: str, secondi: float, turno=None):
        try:
            while True:
                e = self.eventi.get(timeout=secondi)
                if chiave in e and (turno is None or e[chiave] == turno):
                    return e
                if "errore" in e:
                    print(f"   (voce: {e['errore']})")
                    return None
        except queue.Empty:
            return None

    def manda(self, **k):
        ginevra.manda(self.p, **k)

    def prepara(self, testi: list[str]):
        for i, t in enumerate(testi):
            self.manda(frase=t, lingua="it", turno=i)
            self.manda(fine_turno=i)

    def suona(self, i: int, testo: str) -> bool:
        import numpy as np
        import sounddevice as sd
        if self.aspetta("fine_frase", 60 + len(testo) / 5, turno=i) is None:
            return False
        a = np.frombuffer(b"".join(self.audio.pop(i, [])), "<i2").astype("float32") / 32767
        if len(a):
            sd.play(a, self.freq)
            sd.wait()
        return True

    def chiudi(self):
        ginevra.chiudi(self.p)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    a = argparse.ArgumentParser(description="Janice presenta a voce un piano del System 3")
    a.add_argument("piano", nargs="?")
    a.add_argument("--senza-voce", action="store_true")
    x = a.parse_args()
    f = trova(x.piano)
    testo = paragrafi(f)
    print(f"Piano: {os.path.basename(os.path.dirname(f))}\n")
    voce = None
    if not x.senza_voce:
        if not os.path.isdir(casa.ZONOS):
            print("La voce non c'è su questo PC: leggo per iscritto.\n")
        else:
            print("Preparo la voce di Ginevra, ci vuole qualche secondo...\n")
            voce = Voce()
            pronta = voce.aspetta("pronta", 180)
            if pronta is None:
                print("La voce non è partita: leggo per iscritto.\n")
                voce.chiudi()
                voce = None
            else:
                voce.freq = pronta.get("freq", 44100)
                voce.prepara(testo)
    try:
        for i, p in enumerate(testo):
            print(p + "\n", flush=True)
            if voce and not voce.suona(i, p):
                print("La voce si è fermata: continuo per iscritto.\n")
                voce.chiudi()
                voce = None
    except KeyboardInterrupt:
        pass
    finally:
        if voce:
            voce.chiudi()
    print(f"Il piano completo è in {os.path.join(os.path.dirname(f), 'piano.md')}")


if __name__ == "__main__":
    main()
