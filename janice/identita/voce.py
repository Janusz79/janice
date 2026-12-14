# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 2 · Identità: chi parla, dalla voce (riconoscimento del parlatore, in locale e sul processore).

Come funziona: un modello trasforma qualche secondo di parlato in un vettore (l'«impronta»). Le impronte delle persone
di casa stanno nella casa, in voci/<persona>/impronta.npz; quella di chi parla si confronta con ciascuna
(somiglianza del coseno, da -1 a 1). L'audio non si conserva mai: nella casa resta solo il vettore, che è comunque un
dato biometrico e si cancella con «python -m janice impronta cancella <persona>».

Il motore è ERes2Net addestrato su VoxCeleb, del progetto
3D-Speaker (Apache-2.0), nella versione ONNX di sherpa-onnx: circa 60 ms di processore per 3 s di parlato, niente GPU.
È un motore intercambiabile: un altro modello ONNX con ingresso fbank a 80 bande si mette in JANICE_PARLATORE.
Cambiando motore le impronte vanno rifatte, perché vettori di modelli diversi non si confrontano: per questo ogni
impronta ricorda con quale modello è stata fatta.

"""
from __future__ import annotations

import datetime
import os

import numpy as np

from .. import casa

FREQ = 16000
MODELLO = os.environ.get("JANICE_PARLATORE", os.path.join(casa.PROGRAMMI, "modelli", "parlatore",
                                                         "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx"))
# Da dove si riscarica il modello (non è privato): sherpa-onnx, cartella «speaker-embedding-models».
ORIGINE = "https://huggingface.co/csukuangfj/speaker-embedding-models"

# Misurate sulla voce di una persona di casa contro 20 voci italiane estranee; si possono cambiare qui.
SOGLIE = {
    "certo": 0.50,          # da qui in su, se gli altri requisiti tengono, è la persona
    "incerto": 0.35,        # tra le due: «incerto», quindi ospite; sotto: «sconosciuto», ospite
    "distacco": 0.10,       # la persona più simile deve superare la seconda almeno di tanto
    "parlato_minimo": 1.5,  # secondi di parlato sotto cui non si dà mai «certo»
}


# ------------------------------------------------------------------ caratteristiche (fbank come Kaldi)

def _mel(f):
    return 1127.0 * np.log(1.0 + f / 700.0)


def _banchi(n_mel=80, n_fft=512, basso=20.0):
    n_bin, alto = n_fft // 2, FREQ / 2
    mb, ma = _mel(basso), _mel(alto)
    passo = (ma - mb) / (n_mel + 1)
    f = _mel(FREQ / n_fft * np.arange(n_bin))
    w = np.zeros((n_mel, n_bin + 1))
    for m in range(n_mel):
        s, c, e = mb + m * passo, mb + (m + 1) * passo, mb + (m + 2) * passo
        w[m, :n_bin] = np.maximum(0, np.minimum((f - s) / (c - s), (e - f) / (e - c))) * ((f > s) & (f < e))
    return w


_BANCHI = _banchi()


def fbank(a: np.ndarray, finestra: str = "povey") -> np.ndarray:
    """80 bande mel in scala log, finestre di 25 ms ogni 10 ms: come kaldi fbank con dither 0 (verificato il
    13/12/2026 contro kaldi-native-fbank: differenza massima 0,0002). Così non serve un pacchetto in più."""
    a = np.asarray(a, np.float64)
    lungo, passo = 400, 160
    n = 1 + (len(a) - lungo) // passo
    if n <= 0:
        return np.zeros((0, 80), np.float32)
    fr = a[np.arange(lungo)[None] + passo * np.arange(n)[:, None]]
    fr = fr - fr.mean(1, keepdims=True)
    fr = np.concatenate([fr[:, :1] * 0.03, fr[:, 1:] - 0.97 * fr[:, :-1]], 1)
    t = np.arange(lungo)
    if finestra == "povey":
        w = (0.5 - 0.5 * np.cos(2 * np.pi * t / (lungo - 1))) ** 0.85
    else:
        w = 0.54 - 0.46 * np.cos(2 * np.pi * t / (lungo - 1))
    spettro = np.abs(np.fft.rfft(fr * w, 512)) ** 2
    return np.log(np.maximum(spettro @ _BANCHI.T, np.finfo(np.float32).eps)).astype(np.float32)


# ------------------------------------------------------------------ il motore

class Motore:
    """Un modello ONNX che fa il vettore di una voce. Legge dai metadati come vuole l'audio."""

    def __init__(self, percorso: str = MODELLO):
        import onnxruntime as ort
        if not os.path.exists(percorso):
            raise FileNotFoundError(f"Manca il modello del riconoscimento della voce: {percorso}\n"
                                    f"Si riscarica da {ORIGINE}")
        o = ort.SessionOptions()
        o.intra_op_num_threads, o.inter_op_num_threads, o.log_severity_level = 2, 1, 4
        self.s = ort.InferenceSession(percorso, sess_options=o, providers=["CPUExecutionProvider"])
        m = self.s.get_modelmeta().custom_metadata_map
        self.nome = os.path.basename(percorso)
        self.finestra = "hamming" if m.get("framework") == "wespeaker" else "povey"
        self.scala = 1.0 if m.get("normalize_samples", "1") == "1" else 32768.0
        self.ingresso = self.s.get_inputs()[0].name

    def __call__(self, audio: np.ndarray) -> np.ndarray:
        f = fbank(audio * self.scala, self.finestra)
        f = f - f.mean(0, keepdims=True)
        e = self.s.run(None, {self.ingresso: f[None]})[0][0].astype(np.float32)
        return e / (np.linalg.norm(e) + 1e-9)


# ------------------------------------------------------------------ le impronte

def file_impronta(persona: str) -> str:
    return os.path.join(casa.CASA, "voci", persona, "impronta.npz")


def leggi_impronta(persona: str) -> dict | None:
    p = file_impronta(persona)
    if not os.path.exists(p):
        return None
    z = np.load(p, allow_pickle=False)
    return {"vettori": z["vettori"], "modello": str(z["modello"]), "secondi": float(z["secondi"]),
            "fatta": str(z["fatta"])}


def salva_impronta(persona: str, vettori: list[np.ndarray], modello: str, secondi: float, aggiungi=False):
    """Salva i vettori dei pezzi di parlato (non l'audio). Con aggiungi=True si sommano a quelli che ci sono già:
    voci registrate in giorni e stanze diverse rendono il riconoscimento più robusto."""
    vecchia = leggi_impronta(persona) if aggiungi else None
    if vecchia and vecchia["modello"] == modello:
        vettori = list(vecchia["vettori"]) + list(vettori)
        secondi += vecchia["secondi"]
    p = file_impronta(persona)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    np.savez(p, vettori=np.array(vettori, np.float32), modello=modello, secondi=secondi,
             fatta=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))


def cancella_impronta(persona: str) -> bool:
    p = file_impronta(persona)
    if os.path.exists(p):
        os.remove(p)
        return True
    return False


def centro(vettori: np.ndarray) -> np.ndarray:
    c = np.asarray(vettori, np.float32).mean(0)
    return c / (np.linalg.norm(c) + 1e-9)


def pezzi(audio: np.ndarray, secondi: float = 3.0) -> list[np.ndarray]:
    n = int(secondi * FREQ)
    return [audio[i:i + n] for i in range(0, len(audio) - n + 1, n)]


# ------------------------------------------------------------------ chi parla

class Riconoscitore:
    """Tiene in memoria il motore e le impronte; dice chi parla in un pezzo di audio già ripulito dal silenzio."""

    def __init__(self, persone=casa.PERSONE, motore: Motore | None = None):
        self.motore = motore or Motore()
        self.impronte, self.scartate = {}, []
        for p in persone:
            imp = leggi_impronta(p)
            if imp is None:
                continue
            if imp["modello"] != self.motore.nome:          # fatta con un altro motore: non si confronta
                self.scartate.append(p)
                continue
            self.impronte[p] = centro(imp["vettori"])

    def __bool__(self):
        return bool(self.impronte)

    def punteggi(self, audio: np.ndarray) -> dict[str, float]:
        e = self.motore(audio)
        return {p: float(e @ c) for p, c in self.impronte.items()}

    def chi(self, audio: np.ndarray, parlato: float | None = None) -> tuple[str | None, str, dict]:
        """(persona o None, certezza, punteggi). parlato: secondi di parlato vero (se None, la durata dell'audio).

        certo       solo se il punteggio più alto supera SOGLIE["certo"], stacca il secondo di SOGLIE["distacco"]
                    e c'è almeno SOGLIE["parlato_minimo"] di parlato;
        incerto     somiglia a qualcuno, ma non abbastanza;
        sconosciuto non somiglia a nessuno, o l'audio è troppo corto.
        Chi non è «certo» è un ospite: lo decide identita.dalla_voce, non questa funzione.
        """
        parlato = len(audio) / FREQ if parlato is None else parlato
        if not self.impronte or len(audio) < FREQ // 2:
            return None, "sconosciuto", {}
        pt = self.punteggi(audio)
        ordine = sorted(pt.items(), key=lambda x: -x[1])
        primo, s1 = ordine[0]
        s2 = ordine[1][1] if len(ordine) > 1 else -1.0
        if s1 >= SOGLIE["certo"] and s1 - s2 >= SOGLIE["distacco"] and parlato >= SOGLIE["parlato_minimo"]:
            return primo, "certo", pt
        if s1 >= SOGLIE["incerto"]:
            return primo, "incerto", pt
        return None, "sconosciuto", pt
