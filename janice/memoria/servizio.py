# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""La memoria come servizio locale, quando serve a più processi insieme.

Stessi metodi della classe Memoria, via chiamate dirette su 127.0.0.1 (decisione C del 10/12/2026).
Se il servizio non è acceso, lo accende con lo stesso Python di chi lo chiede (un solo ambiente, 13/12/2026).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

from .. import casa

PORTA = int(os.environ.get("JANICE_MEMORIA_PORTA", "8767"))
CODICE = os.path.dirname(casa.CODICE)


def _chiama(percorso, dati=None, attesa=10):
    r = urllib.request.Request(f"http://127.0.0.1:{PORTA}{percorso}",
                               json.dumps(dati).encode() if dati is not None else None, {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=attesa) as x:
        return json.load(x)


class MemoriaRemota:
    def __init__(self):
        self.p = None
        try:
            _chiama("/stato", attesa=1)
            return                                  # già acceso
        except (urllib.error.URLError, OSError):
            pass
        env = dict(os.environ, JANICE_CASA=casa.CASA, JANICE_MEMORIA_PORTA=str(PORTA))
        self.p = subprocess.Popen([sys.executable, "-m", "janice.memoria.memoria"], cwd=CODICE, env=env,
                                  stdout=subprocess.PIPE, stderr=open(casa.percorso("registri", "memoria-errori.txt"), "w",
                                                                      encoding="utf-8"), text=True, encoding="utf-8")
        riga = self.p.stdout.readline()
        if "pronta" not in riga:
            raise OSError("il servizio della memoria non è partito (registri\\memoria-errori.txt nella casa)")

    def chiudi(self):
        if self.p:
            self.p.terminate()

    def inizia_episodio(self, spazio, canale="voce", stanza=None, partecipanti=()):
        return _chiama("/episodio/inizia", {"spazio": spazio, "canale": canale, "stanza": stanza,
                                            "partecipanti": list(partecipanti)})["episodio"]

    def battuta(self, episodio, chi, testo, lingua="it"):
        return _chiama("/episodio/battuta", {"episodio": episodio, "chi": chi, "testo": testo, "lingua": lingua})["battuta"]

    def chiudi_episodio(self, episodio):
        _chiama("/episodio/chiudi", {"episodio": episodio})

    def leggi_episodio(self, episodio):
        return _chiama("/episodio/leggi", {"episodio": episodio})["battute"]

    def testimonianza(self, spazio, autore, testo, episodio, soggetto=None, battuta=None, delicato=False):
        return _chiama("/testimonianza", {"spazio": spazio, "autore": autore, "testo": testo, "episodio": episodio,
                                          "soggetto": soggetto, "battuta": battuta, "delicato": delicato})["testimonianza"]

    def riassunto(self, episodio, testo):
        _chiama("/episodio/riassunto", {"episodio": episodio, "testo": testo})

    def cerca_episodi(self, testo, spazi, quante=2, escludi=()):
        return _chiama("/episodio/cerca", {"testo": testo, "spazi": list(spazi), "quante": quante, "escludi": list(escludi)},
                       attesa=3)["episodi"]

    def ultimi_episodi(self, spazi, quante=1, escludi=()):
        return _chiama("/episodio/ultimi", {"spazi": list(spazi), "quante": quante, "escludi": list(escludi)})["episodi"]

    def metti_in_coda(self, episodio, motivo):
        _chiama("/episodio/coda", {"episodio": episodio, "motivo": motivo})

    def parole_scoperte(self, episodio):
        return _chiama("/episodio/scoperte", {"episodio": episodio}, attesa=30)["parole"]

    def fatti_episodio(self, episodio):
        return _chiama("/episodio/fatti", {"episodio": episodio})["fatti"]

    def supera(self, id, per=None, da=None):
        _chiama("/supera", {"id": id, "per": per, "da": da})

    def cerca(self, testo, spazi, quante=6):
        return _chiama("/cerca", {"testo": testo, "spazi": list(spazi), "quante": quante}, attesa=3)["testimonianze"]
