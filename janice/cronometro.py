# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Il cronometro di un turno: dove va il tempo tra la fine della tua frase e il primo suono di Janice.

Misura e basta: non cambia nulla di ciò che Janice fa. Scritto il 14/12/2026 per il lavoro sulla velocità
delle risposte (prima si misura, poi si interviene). A ogni risposta:
  * una riga a schermo, se le righe [misura] sono accese (JANICE_MISURE=1);
  * una riga in registri\\tempi.jsonl nella casa: solo numeri e tipo di turno, mai il testo di ciò che si dice.

Le tappe, in ordine (ognuna è il tempo dalla tappa prima):
  fine frase    dal silenzio alla decisione che hai finito (Smart Turn)
  trascrizione  Whisper sulla frase intera
  giudizio      «è rivolta a me?» (System One o modello)
  chi parla     riconoscimento della voce
  ricordi       ricerca nella memoria
  modello       fino al primo pezzo di risposta (o alla scelta di uno strumento), attesa della scheda compresa
  prima frase   fino a una frase intera da dire
  Ginevra       fino al primo audio generato
  scorta        fino al suono vero dalle casse (la scorta di audio prima di suonare)

Chi lavora nel filo della risposta (nucleo, orchestratore, motori) trova il cronometro con attuale():
fuori da un turno misurato restituisce un cronometro muto, così il terminale e i collaudi non cambiano.
"""
from __future__ import annotations

import json
import subprocess
import threading
import time

from . import casa

TAPPE = [("chiuso", "fine frase"), ("trascritto", "trascrizione"), ("giudicato", "giudizio"),
         ("riconosciuto", "chi parla"), ("ricordi", "ricordi"), ("primo_pezzo", "modello"),
         ("prima_frase", "prima frase"), ("voce_pronta", "Ginevra"), ("suono", "scorta")]
ATTESA_SUONO = 10.0        # finita la risposta, quanto si aspetta il suono prima di scrivere comunque

_qui = threading.local()


class Cronometro:
    def __init__(self, t0: float, stampa=None, **info):
        """t0: quando hai smesso di parlare (inizio del silenzio), in secondi come time.time()."""
        self.t0 = t0
        self.stampa = stampa
        self.info = dict(info)            # tipo di turno: canale, finestra, durata dell'audio... mai testo
        self.momenti: dict[str, float] = {}
        self.richieste: list[dict] = []   # le misure di ogni richiesta al modello
        self._lock = threading.Lock()
        self._scritto = False
        self._risposta_finita = False

    # ------------------------------------------------------------ segnare

    def segna(self, nome: str, t: float | None = None):
        """Il momento in cui la tappa è finita. Conta la prima volta."""
        with self._lock:
            self.momenti.setdefault(nome, (t or time.time()) - self.t0)

    def nota(self, **info):
        with self._lock:
            self.info.update(info)

    def modello(self, motore: str, misure: dict, strumenti: bool = False):
        with self._lock:
            self.richieste.append({"motore": motore, "strumenti": strumenti, **misure})

    def suono(self, t: float | None = None):
        self.segna("suono", t)
        self.scrivi()

    def risposta_finita(self, frasi: int, interrotta: bool = False):
        self.nota(frasi=frasi, interrotta=interrotta)
        self._risposta_finita = True
        if frasi == 0 or interrotta:
            self.scrivi(forza=True)
        elif "suono" in self.momenti:
            self.scrivi()
        else:
            t = threading.Timer(ATTESA_SUONO, self.scrivi, kwargs={"forza": True})
            t.daemon = True
            t.start()

    # ------------------------------------------------------------ scrivere

    def tappe(self) -> list[tuple[str, float]]:
        out, prima = [], 0.0
        for chiave, nome in TAPPE:
            if chiave in self.momenti:
                t = self.momenti[chiave]
                out.append((nome, max(0.0, t - prima)))
                prima = t
        return out

    def scrivi(self, forza: bool = False):
        """Una volta sola: riga a schermo e riga nel registro, quando la risposta è finita (le misure del modello
        arrivano solo alla fine) e il suono è partito; forza=True scrive con quello che c'è."""
        with self._lock:
            pronto = self._risposta_finita and ("suono" in self.momenti or forza)
            if self._scritto or not pronto:
                return
            self._scritto = True
        threading.Thread(target=self._scrivi, daemon=True).start()   # nvidia-smi costa un attimo: non nel filo della voce

    def _scrivi(self):
        totale = self.momenti.get("suono")
        vram = _vram()
        riga = {"ora": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(self.t0)),
                "primo_suono_s": None if totale is None else round(totale, 3),
                "tappe": {n: round(d, 3) for n, d in self.tappe()},
                "richieste_modello": self.richieste, "vram_mb": vram, **self.info}
        try:
            with open(casa.percorso("registri", "tempi.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(riga, ensure_ascii=False) + "\n")
        except OSError:
            pass
        if self.stampa:
            self.stampa(self.riga(vram))

    def riga(self, vram=None) -> str:
        """Due righe per lo schermo: il totale con una barra delle tappe, poi il dettaglio del modello."""
        from .interfacce.aspetto import CORALLO, GRIGIO, SABBIA, SALVIA, c
        tappe = self.tappe()
        totale = self.momenti.get("suono")
        if totale is None:
            testa = c("   ⏱  senza suono", GRIGIO, grassetto=True)
        else:
            colore = SALVIA if totale < 2 else SABBIA if totale < 4 else CORALLO
            testa = c("   ⏱ ", GRIGIO) + c(f"{_num(totale)} s", colore, grassetto=True) + c(" al primo suono", GRIGIO)
        # la barra: un carattere ogni 0,1 s, tappe alternate in due toni; la tappa più lunga in evidenza
        lunga = max(tappe, key=lambda x: x[1])[0] if tappe else None
        barra = ""
        for i, (nome, d) in enumerate(tappe):
            n = max(1, round(d * 10)) if d >= 0.05 else 0
            barra += c("█" * min(n, 60), CORALLO if nome == lunga else (SABBIA if i % 2 else GRIGIO))
        dettaglio = " · ".join(c(f"{n} {_num(d)}", CORALLO if n == lunga else GRIGIO) for n, d in tappe if d >= 0.005)
        righe = [f"{testa}  {barra}", "      " + dettaglio]
        if self.richieste:
            parti = []
            for r in self.richieste:
                p = f"{'strumenti' if r.get('strumenti') else 'testo'}: {r.get('prompt_token') or 0} token letti in {_num(r.get('prompt_s') or 0)} s"
                if (r.get("caricamento_s") or 0) >= 0.5:
                    p += f", caricato in {_num(r['caricamento_s'])} s"
                parti.append(p)
            extra = (" · scheda video " + f"{vram[0] / 1024:.1f}/{vram[1] / 1024:.1f}".replace(".", ",") + " GB") if vram else ""
            righe.append(c("      modello → " + " | ".join(parti) + extra, GRIGIO))
        return "\n".join(righe)


class _Muto:
    """Fuori da un turno misurato: accetta tutto e non fa nulla."""

    def __getattr__(self, _):
        return lambda *a, **k: None


MUTO = _Muto()


def usa(c: Cronometro | None):
    """Lega il cronometro al filo che risponde: nucleo, orchestratore e motori lavorano in questo filo."""
    _qui.c = c


def attuale():
    return getattr(_qui, "c", None) or MUTO


def _num(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def _vram():
    """(usata, totale) in MB, o None. Solo per sapere quanto era piena la scheda in quel momento."""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        u, t = r.stdout.strip().splitlines()[0].split(",")
        return int(u), int(t)
    except Exception:
        return None
