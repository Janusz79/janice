# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""L'orecchio di Janice: microfono, rilevatore di parlato, trascrizione, fine del turno, nome.

Tutto resta in memoria volatile: nessun audio e nessun testo viene scritto su disco.
Ciò che si sente prima dell'attivazione serve solo ad accorgersene e poi si butta
(docs/personalita.md, «Cosa si conserva dei dialoghi»).
"""
from __future__ import annotations

import glob
import os
import queue
import re
import site
import time

import numpy as np

from ...modelli import gpu
from ... import casa

QUI = os.path.dirname(os.path.abspath(__file__))
FREQ = 16000          # campioni al secondo, quello che vogliono Silero, Whisper e Smart Turn
BLOCCO = 512          # 32 ms: la finestra di Silero VAD a 16 kHz

os.environ.setdefault("HF_HOME", casa.MODELLI_ORECCHIO)
os.environ["HF_HUB_OFFLINE"] = "1"
for _d in glob.glob(site.getsitepackages()[-1] + "/nvidia/*/bin"):   # librerie CUDA dentro l'ambiente
    os.add_dll_directory(_d)
    os.environ["PATH"] = _d + os.pathsep + os.environ["PATH"]

import onnxruntime as ort  # noqa: E402


def _sessione(percorso: str) -> ort.InferenceSession:
    o = ort.SessionOptions()
    o.inter_op_num_threads = 1
    o.intra_op_num_threads = 1
    o.log_severity_level = 4
    return ort.InferenceSession(percorso, sess_options=o, providers=["CPUExecutionProvider"])


class Microfono:
    """Blocchi da 32 ms a 16 kHz, mono. Se la scheda non accetta 16 kHz, registra alla sua frequenza e ricampiona."""

    def __init__(self, dispositivo=None):
        import sounddevice as sd
        self.coda: queue.Queue = queue.Queue()
        self._resto = np.zeros(0, np.float32)
        try:
            self.freq = FREQ
            self.flusso = sd.InputStream(samplerate=FREQ, channels=1, dtype="float32", blocksize=BLOCCO,
                                         device=dispositivo, callback=self._arriva)
        except Exception:
            self.freq = int(sd.query_devices(dispositivo, "input")["default_samplerate"])
            self.flusso = sd.InputStream(samplerate=self.freq, channels=1, dtype="float32",
                                         device=dispositivo, callback=self._arriva)
        self.nome = sd.query_devices(dispositivo if dispositivo is not None else sd.default.device[0], "input")["name"]

    def _arriva(self, dati, n, tempo, stato):
        a = dati[:, 0].copy()
        if self.freq != FREQ:
            x = np.arange(0, len(a), self.freq / FREQ)
            a = np.interp(x, np.arange(len(a)), a).astype(np.float32)
        self._resto = np.concatenate([self._resto, a])
        while len(self._resto) >= BLOCCO:
            self.coda.put((time.time(), self._resto[:BLOCCO]))
            self._resto = self._resto[BLOCCO:]

    def avvia(self):
        self.flusso.start()

    def ferma(self):
        self.flusso.stop()
        self.flusso.close()

    def blocco(self, attesa=0.5):
        return self.coda.get(timeout=attesa)


class Rilevatore:
    """Silero VAD in streaming (il modello che faster-whisper porta con sé, licenza MIT)."""

    def __init__(self):
        from faster_whisper.utils import get_assets_path
        self.s = _sessione(os.path.join(get_assets_path(), "silero_vad_v6.onnx"))
        self.azzera()

    def azzera(self):
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.contesto = np.zeros(64, np.float32)

    def __call__(self, blocco: np.ndarray) -> float:
        x = np.concatenate([self.contesto, blocco]).reshape(1, -1).astype(np.float32)
        p, self.h, self.c = self.s.run(None, {"input": x, "h": self.h, "c": self.c})
        self.contesto = blocco[-64:]
        return float(np.ravel(p)[0])


class FineTurno:
    """Smart Turn v3.2 (pipecat-ai, licenza BSD-2): dice se chi parla ha finito, anche dopo una pausa a metà."""

    def __init__(self, percorso=os.path.join(casa.CASA, "modelli", "smart-turn-v3.2-cpu.onnx")):
        from faster_whisper.feature_extractor import FeatureExtractor
        self.s = _sessione(percorso)
        self.fe = FeatureExtractor(feature_size=80, chunk_length=8)

    def __call__(self, audio: np.ndarray) -> float:
        """Probabilità che il turno sia finito (0-1), sugli ultimi 8 secondi."""
        n = 8 * FREQ
        a = audio[-n:].astype(np.float32)
        if len(a) < n:                                   # come il codice di riferimento: zeri all'inizio
            a = np.pad(a, (n - len(a), 0))
        a = (a - a.mean()) / np.sqrt(a.var() + 1e-7)     # do_normalize=True di WhisperFeatureExtractor
        f = self.fe(a, padding=0)[None].astype(np.float32)   # (1, 80, 800)
        return float(np.ravel(self.s.run(None, {"input_features": f})[0])[0])


# Parole che aiutano la trascrizione. «Janice» la vogliamo sentire bene.
# Anche i nomi di chi vive in casa (persone.json).
PAROLE_GUIDA = ", ".join(["Janice", *casa.nomi(), "spegni", "spengi", "accendi", "cena", "email", "mandale", "dille", "promemoria"])


class Trascrittore:
    """faster-whisper large-v3-turbo sulla GPU. In casa si parla italiano o inglese."""

    def __init__(self):
        from faster_whisper import WhisperModel
        # la cartella dei modelli detta esplicitamente: se un altro pezzo di Janice ha già caricato huggingface_hub
        # (la memoria, nell'interfaccia web), HF_HOME impostato qui sopra arriva tardi e il modello non si trova
        self.m = WhisperModel("large-v3-turbo", device="cuda",
                              compute_type=os.environ.get("JANICE_ORECCHIO", "int8_float16"),
                              download_root=os.path.join(os.environ.get("HF_HOME", casa.MODELLI_ORECCHIO), "hub"))

    def __call__(self, audio: np.ndarray, veloce=False, lingua=None) -> tuple[str, str]:
        with gpu.turno:
            return self._trascrivi(audio, veloce, lingua)

    def _trascrivi(self, audio, veloce, lingua):
        k = dict(beam_size=1 if veloce else 5, vad_filter=False, condition_on_previous_text=False,
                 without_timestamps=True, hotwords=PAROLE_GUIDA)
        if lingua is None and not veloce:
            # In casa si parla soprattutto italiano. «Hey Janice» all'inizio fa credere a Whisper che sia
            # inglese: si accetta l'inglese solo se è molto sicuro e se il resto della frase lo conferma.
            lingua, prob = self.m.detect_language(audio)[:2] if hasattr(self.m, "detect_language") else (None, 0)
            if lingua == "en" and prob >= 0.8:
                seg, info = self.m.transcribe(audio, language="en", **k)
                testo = " ".join(s.text.strip() for s in seg).strip()
                if e_inglese(testo):
                    return testo, "en"
            lingua = "it"
        seg, info = self.m.transcribe(audio, language=lingua or "it", **k)
        return " ".join(s.text.strip() for s in seg).strip(), lingua or "it"


_IT = set("il lo la gli le di che è non per una un sono hai ho con del della in ti mi se come cosa vuoi e alla al poi ma".split())
_EN = set("the is are you your it to of and a i have not for with do what in on would like i'm it's this that can me my".split())
_NON_CONTANO = {"hey", "hi", "hello", "ok", "okay", "janice", "genis", "giannis", "ciao"}


def e_inglese(testo: str) -> bool:
    """Vero se, tolti saluto e nome, le parole comuni inglesi sono più di quelle italiane."""
    p = [x for x in re.findall(r"[\w']+", testo.lower()) if x not in _NON_CONTANO]
    return sum(x in _EN for x in p) > sum(x in _IT for x in p)


# Il nome, preceduto da un saluto (personalita.md: «hey Janice», «ciao Janice» e simili; «Hey Jen» escluso).
# Le varianti sono le scritture con cui la trascrizione ha reso «Janice» nelle prove.
SALUTI = r"(?:hey|hei|ehi|ehy|ei|eh|ciao|tao|chao|ciau|ok|okay|hi|hello|salve|buongiorno|buonasera|senti|scusa)"
NOMI = (r"(?:janice|janis|jannis|janise|jenis|jennis|jenice|genis|gennis|genice|giannis|gianis|giannise|"
        r"gianice|dianis|jani[sc]e?|jeanice|janiss)")
NOME = re.compile(r"\b" + SALUTI + r"[\s,!.]*" + NOMI + r"\b", re.I)


def cerca_nome(testo: str) -> int | None:
    """Posizione del saluto+nome nel testo, o None."""
    m = NOME.search(testo)
    return m.start() if m else None


# «basta così» viene trascritto anche «posta così» o «pasta così» (prova del 12/12/2026: era partita la ricerca nella posta).
_BASTA = r"((la |a )?(basta|posta|pasta|vasta) (così|cosi)|(sono |siamo )?a posto( così| cosi)?)"
CHIUSURA = re.compile(r"^\W*((ok|okay|va bene|perfetto|" + _BASTA + r")\W*)*"
                      r"(grazie( mille| janice| genis)?|" + _BASTA + r"|basta|thank you|thanks|that's all)\W*$", re.I)


def chiude(testo: str) -> bool:
    """«Grazie» o «basta così» chiudono subito la finestra d'ascolto."""
    return bool(CHIUSURA.match(testo.strip()))
