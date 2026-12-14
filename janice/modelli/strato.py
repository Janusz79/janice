# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Strato dei modelli di Janice (passo 2 dell'architettura software, blocco 4 di 02-architettura.md).

Viene dalla prova del 12/12/2026 (docs/prove/strato-modelli.md del progetto). Come servizio ascolta solo
su 127.0.0.1. Quali motori servono le capacità: una scelta per le prove;
il modello della Janice vera non è scelto.

Chi chiede dice di quale capacità ha bisogno («conversa», «giudica», «estrai_ricordi»...), non quale
modello vuole. capacita.json dice quale motore la serve e con quale priorità. Il servizio non sa nulla
degli utenti oltre a ciò che gli viene passato e non conserva nulla: niente registri di testo su disco.

Chiamate dirette in JSON (decisione C del 10/12/2026):
  POST /chiedi         {capacita, messaggi, strumenti?, temperatura?, massimo?, formato?, fermati_al_testo?, trattieni?,
                        chi?, dati_pseudonimizzati?}
                       -> righe JSON in streaming: {"tipo":"testo"|"strumenti"|"fine"|"ceduto"|"errore", ...}
  POST /conversazione  {attiva: true|false}   dal processo della voce: c'è una conversazione in corso
  GET  /stato          turni, motori, capacità
"""
from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .motori import MotoreNonDisponibile, crea
from .turni import Ceduto, Turni, turno_di

QUI = os.path.dirname(os.path.abspath(__file__))
PORTA = int(os.environ.get("JANICE_MODELLI_PORTA", "8766"))
FILE_CAPACITA = os.path.join(QUI, "capacita.json")


class Strato:
    def __init__(self, conf: dict, stampa=print):
        self.stampa = stampa
        self.turni = Turni(stampa)
        self.motori = {n: crea(n, c) for n, c in conf["motori"].items()}
        self.capacita = {n: c for n, c in conf["capacita"].items() if not n.startswith("_")}
        for n, c in self.capacita.items():
            if c["motore"] not in self.motori:
                raise ValueError(f"la capacità {n} usa un motore che non c'è: {c['motore']}")

    def chiedi(self, richiesta: dict):
        """Generatore di pezzi. Non solleva: gli errori diventano un pezzo {"tipo":"errore"}."""
        nome = richiesta.get("capacita")
        cap = self.capacita.get(nome)
        if not cap:
            yield {"tipo": "errore", "errore": f"capacità sconosciuta: {nome}"}
            return
        motore = self.motori[cap["motore"]]
        if type(motore).__name__ == "MotoreEsterno" and not richiesta.get("dati_pseudonimizzati"):
            yield {"tipo": "errore", "errore": "verso un motore esterno vanno solo dati pseudonimizzati"}
            return
        argomenti = {k: richiesta[k] for k in ("strumenti", "temperatura", "massimo", "formato", "fermati_al_testo", "trattieni")
                     if richiesta.get(k) is not None}
        chi = richiesta.get("chi") or nome
        try:
            if motore.dispositivo == "gpu":
                with turno_di(self.turni, cap["priorita"], chi) as t:
                    yield from motore.genera(richiesta["messaggi"], turno=t, **argomenti)
            else:
                yield from motore.genera(richiesta["messaggi"], **argomenti)
        except Ceduto:
            self.stampa(f"   [strato] {chi}: ceduto alla conversazione, va rifatto")
            yield {"tipo": "ceduto"}
        except MotoreNonDisponibile as e:
            yield {"tipo": "errore", "errore": str(e)}
        except Exception as e:     # un errore di un motore non deve fermare il servizio
            yield {"tipo": "errore", "errore": f"{type(e).__name__}: {e}"}

    def stato(self):
        return {"turni": self.turni.stato(),
                "motori": {n: {"tipo": type(m).__name__, "dispositivo": m.dispositivo} for n, m in self.motori.items()},
                "capacita": self.capacita}


def servi(strato: Strato, porta=PORTA):
    class Gestore(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 15      # chi chiede e poi smette di leggere non tiene la scheda per sempre (blocco del 12/12/2026)

        def log_message(self, *_):     # niente registri di testo
            pass

        def _json(self, codice, dati):
            corpo = json.dumps(dati, ensure_ascii=False).encode()
            self.send_response(codice)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

        def do_GET(self):
            if self.path == "/stato":
                return self._json(200, strato.stato())
            self._json(404, {"errore": "non trovato"})

        def do_POST(self):
            try:
                d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            except json.JSONDecodeError:
                return self._json(400, {"errore": "JSON non valido"})
            if self.path == "/conversazione":
                strato.turni.conversazione_in_corso(bool(d.get("attiva")), float(d.get("durata", 60)))
                return self._json(200, {"ok": True})
            if self.path != "/chiedi":
                return self._json(404, {"errore": "non trovato"})
            if not isinstance(d.get("messaggi"), list):
                return self._json(400, {"errore": "manca messaggi"})
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            pezzi = strato.chiedi(d)
            try:
                for pezzo in pezzi:
                    riga = (json.dumps(pezzo, ensure_ascii=False) + "\n").encode()
                    self.wfile.write(f"{len(riga):X}\r\n".encode() + riga + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError):
                pass          # chi chiedeva ha chiuso (per esempio Janice è stata interrotta)
            finally:
                pezzi.close()  # ferma la generazione in Ollama e lascia il turno

    srv = ThreadingHTTPServer(("127.0.0.1", porta), Gestore)
    srv.daemon_threads = True
    return srv


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    with open(FILE_CAPACITA, encoding="utf-8") as f:
        strato = Strato(json.load(f))
    srv = servi(strato)
    print(f"strato dei modelli pronto su 127.0.0.1:{PORTA}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
