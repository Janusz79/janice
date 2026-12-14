# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""I motori: chi fa davvero girare un modello. Sono intercambiabili (principio 1).

Ogni motore riceve messaggi in formato chat e restituisce pezzi, uno alla volta:
  {"tipo": "testo", "testo": "..."}           un pezzo di risposta
  {"tipo": "strumenti", "chiamate": [...]}     il modello vuole usare degli strumenti
  {"tipo": "fine", "misure": {...}}            tempi e token, per la batteria di test
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

from .. import cronometro
from .turni import Turno


class MotoreNonDisponibile(Exception):
    pass


class Motore:
    dispositivo = "cpu"     # "gpu" = prende il turno alla scheda video

    def genera(self, messaggi, *, strumenti=None, temperatura=0.4, massimo=None, formato=None,
               fermati_al_testo=None, turno: Turno | None = None):
        raise NotImplementedError


class MotoreOllama(Motore):
    """Ollama in locale. Tiene fissi modello e contesto: Ollama riusa la memoria di lavoro (cache del prompt)
    solo se la nuova richiesta comincia esattamente come la precedente e il contesto non cambia."""

    def __init__(self, nome, conf, indirizzo="http://127.0.0.1:11434"):
        self.nome = nome
        self.modello = conf["modello"]
        self.dispositivo = conf.get("dispositivo", "gpu")
        self.contesto = int(conf.get("contesto", 4096))
        self.tieni = conf.get("tieni_caricato", "30m")
        self.url = indirizzo + "/api/chat"

    def genera(self, messaggi, *, strumenti=None, temperatura=0.4, massimo=None, formato=None,
               fermati_al_testo=None, trattieni=None, turno=None):
        """fermati_al_testo=N: se il modello comincia a scrivere invece di chiamare strumenti, si chiude dopo N
        caratteri (serve a scegli_strumenti: quella risposta non si usa e aspettarla costava 4 s).
        trattieni=N: il testo esce solo dopo N caratteri. Serve a conversa_con_strumenti: provato il 12/12/2026,
        Gemma a volte scrive «S» prima della chiamata, o scrive la chiamata come testo («non_per_me()»)."""
        opzioni = {"num_ctx": self.contesto, "temperature": temperatura}
        if self.dispositivo == "cpu":
            opzioni["num_gpu"] = 0
        if massimo:
            opzioni["num_predict"] = massimo
        corpo = {"model": self.modello, "messages": messaggi, "think": False, "stream": True,
                 "keep_alive": self.tieni, "options": opzioni}
        if strumenti:
            corpo["tools"] = strumenti
        if formato:
            corpo["format"] = formato
        r = urllib.request.Request(self.url, json.dumps(corpo).encode(), {"Content-Type": "application/json"})
        t0 = time.monotonic()
        primo = None
        testo, chiamate, ultima = "", [], {}
        try:
            risposta = urllib.request.urlopen(r, timeout=400)
        except urllib.error.URLError as e:
            raise MotoreNonDisponibile(f"Ollama non risponde: {e}") from e
        chiuso_al_testo = liberato = False
        with risposta:         # chiudere la connessione ferma la generazione in Ollama
            for riga in risposta:
                if turno:
                    turno.controlla()
                if not riga.strip():
                    continue
                d = json.loads(riga)
                m = d.get("message", {})
                if m.get("tool_calls"):
                    chiamate += m["tool_calls"]
                pezzo = m.get("content", "")
                if pezzo:
                    if primo is None:
                        primo = time.monotonic() - t0
                    testo += pezzo
                    if not chiamate:
                        if fermati_al_testo and len(testo.strip()) >= fermati_al_testo:
                            chiuso_al_testo = True
                            break
                        if trattieni and not liberato:
                            if len(testo.strip()) < trattieni:
                                continue
                            liberato = True
                            scritta = _chiamata_scritta(testo, strumenti)
                            if scritta:
                                chiamate.append(scritta)
                                break
                            pezzo = testo
                        yield {"tipo": "testo", "testo": pezzo}
                if d.get("done"):
                    ultima = d
                    break
        if trattieni and not liberato and not chiamate and testo.strip():
            scritta = _chiamata_scritta(testo, strumenti)
            if scritta:
                chiamate.append(scritta)
        misure = _misure(ultima, t0, primo)
        misure["chiuso_al_testo"] = chiuso_al_testo
        # al cronometro del turno prima di passare le chiamate: chi le riceve chiude il generatore subito dopo
        cronometro.attuale().modello(self.nome, misure, strumenti=bool(chiamate))
        if trattieni and not liberato and not chiamate and testo.strip():
            yield {"tipo": "testo", "testo": testo}
        if chiamate:
            yield {"tipo": "strumenti", "chiamate": [c["function"] for c in chiamate]}
        yield {"tipo": "fine", "misure": misure}


def _chiamata_scritta(testo, strumenti):
    """«non_per_me()» scritto come testo invece che come chiamata: lo si riconosce solo se il nome è uno strumento."""
    m = re.match(r"^\s*`*(\w+)\s*\((.*)\)`*\s*$", testo, re.S)
    nomi = {s["function"]["name"] for s in strumenti or []}
    if not m or m.group(1) not in nomi:
        return None
    try:
        argomenti = json.loads(m.group(2)) if m.group(2).strip().startswith("{") else {}
    except json.JSONDecodeError:
        argomenti = {}
    return {"function": {"name": m.group(1), "arguments": argomenti, "scritta_come_testo": True}}


def _misure(d, t0, primo):
    return {"totale_s": round(time.monotonic() - t0, 3),
            "primo_pezzo_s": None if primo is None else round(primo, 3),
            "prompt_token": d.get("prompt_eval_count"),
            "prompt_s": round(d.get("prompt_eval_duration", 0) / 1e9, 3),
            "uscita_token": d.get("eval_count"),
            "uscita_s": round(d.get("eval_duration", 0) / 1e9, 3),
            "caricamento_s": round(d.get("load_duration", 0) / 1e9, 3)}


class MotoreEsterno(Motore):
    """Fornitori esterni (principio 1 rev. 8). Escono solo dal blocco 8, con dati pseudonimizzati.
    Il blocco 8 non esiste ancora: ogni richiesta viene rifiutata, così nulla esce di casa per sbaglio."""

    def __init__(self, nome, conf):
        self.nome = nome

    def genera(self, messaggi, **_):
        raise MotoreNonDisponibile("i motori esterni escono solo dal punto d'uscita (blocco 8), che non esiste ancora")
        yield  # pragma: no cover


class MotoreFinto(Motore):
    """Per il collaudo senza scheda video: risponde da un copione, con i ritardi che gli si danno."""

    def __init__(self, nome, conf):
        self.nome = nome
        self.dispositivo = conf.get("dispositivo", "gpu")
        self.ritardo_primo = conf.get("ritardo_primo", 0.05)
        self.ritardo_pezzo = conf.get("ritardo_pezzo", 0.02)
        self.copione = conf.get("copione", {})

    def genera(self, messaggi, *, strumenti=None, turno=None, **_):
        t0 = time.monotonic()
        ultima = messaggi[-1]["content"]
        voce = next((v for k, v in self.copione.items() if k in ultima), {"testo": "Va bene. Ci penso io."})
        time.sleep(self.ritardo_primo)
        if voce.get("strumenti") and strumenti:
            yield {"tipo": "strumenti", "chiamate": voce["strumenti"]}
        else:
            for parola in voce["testo"].split(" "):
                if turno:
                    turno.controlla()
                yield {"tipo": "testo", "testo": parola + " "}
                time.sleep(self.ritardo_pezzo)
        yield {"tipo": "fine", "misure": {"totale_s": round(time.monotonic() - t0, 3)}}


class MotoreRivolta(Motore):
    """System One non LLM (sistema_uno.py): «la frase è rivolta a Janice?» sul processore, circa 30 ms.
    Riceve come ultimo messaggio la frase. Restituisce {"tipo":"giudizio","valore":"si"|"no"|"incerto","p":...}."""

    def __init__(self, nome, conf):
        self.nome = nome
        self._r = None

    @property
    def r(self):
        if self._r is None:             # si carica alla prima domanda: al terminale non serve
            from .sistema_uno import Rivolta
            self._r = Rivolta()
        return self._r

    def genera(self, messaggi, **_):
        t0 = time.monotonic()
        frase = messaggi[-1]["content"]
        p = self.r.probabilita(frase)
        from .sistema_uno import SICURO_NO, SICURO_SI
        valore = "si" if p >= SICURO_SI else "no" if p <= SICURO_NO else "incerto"
        yield {"tipo": "giudizio", "valore": valore, "p": round(p, 3)}
        yield {"tipo": "fine", "misure": {"totale_s": round(time.monotonic() - t0, 3)}}


TIPI = {"ollama": MotoreOllama, "esterno": MotoreEsterno, "finto": MotoreFinto, "rivolta": MotoreRivolta}


def crea(nome, conf):
    return TIPI[conf["tipo"]](nome, conf)
