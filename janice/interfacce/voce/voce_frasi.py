# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""La voce di Janice frase per frase: Ginevra di ZONOS3-Mini, solo sul processore, senza internet.

Gira in un processo a parte e NON suona: manda l'audio al processo principale,
che lo suona nello stesso flusso del microfono per poter togliere l'eco (audio.py, eco.py).
Legge righe JSON da stdin:
  {"frase": "...", "lingua": "it", "turno": 3}   aggiunge una frase in coda al turno
  {"fine_turno": 3}                              non arrivano altre frasi per il turno 3
  {"zitta": 1}                                   smette di generare e svuota la coda
Scrive righe JSON su stdout: pronta, freq, frase (inizio), pcm (audio in base64, int16), generato, errore.
La pronuncia (numeri, dizionario della casa) è in pronuncia.py.
"""
import base64
import json
import os
import queue
import sys
import threading
import time

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, QUI)                              # pronuncia.py, accanto
CASA = os.environ.get("JANICE_CASA", r"C:\Janice-casa")
ZONOS = os.environ.get("JANICE_ZONOS", r"C:\Janice-programmi\zonos3")
uscita = sys.stdout
sys.stdout = sys.stderr


def scrivi(**k):
    uscita.write(json.dumps(k, ensure_ascii=False) + "\n")
    uscita.flush()


import numpy as np            # noqa: E402
from pronuncia import prepara     # noqa: E402

VOLUME = float(os.environ.get("JANICE_VOLUME", "1"))
# Ginevra di ZONOS3-Mini è la voce di Janice. Impronta, seme 11, temperatura 0,5.
import subprocess  # noqa: E402
import urllib.request  # noqa: E402

INDIRIZZO = "http://127.0.0.1:1919"
GINEVRA = "default_792987ff6236e50d"          # la voce Ginevra, con l'impronta (speaker_mode embedding)


def acceso():
    try:
        # "/" risponde 404, che urllib tratta come errore: prima si credeva sempre spento, si accendeva un server
        # nuovo a ogni avvio e se ne accumulavano diversi sulla stessa porta (13/12/2026)
        urllib.request.urlopen(INDIRIZZO + "/v2/capabilities", timeout=3)
        return True
    except OSError:
        return False


def lega_al_processo(p):
    """Windows: mette il server in un «job» che si chiude con questo processo, così non resta acceso da solo
    quando si chiude la finestra di Janice (prima ne restavano tre accesi sulla stessa porta)."""
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.OpenProcess.restype = wintypes.HANDLE

    class Base(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t),
                    ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class Esteso(ctypes.Structure):
        _fields_ = [("Base", Base), ("Io", ctypes.c_uint64 * 6), ("i", ctypes.c_size_t), ("j", ctypes.c_size_t),
                    ("k", ctypes.c_size_t), ("l", ctypes.c_size_t)]
    job = k.CreateJobObjectW(None, None)
    info = Esteso()
    info.Base.LimitFlags = 0x2000                # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
    h = k.OpenProcess(0x1F0FFF, False, p.pid)
    if not k.AssignProcessToJobObject(job, h):
        print("server della voce non legato:", ctypes.get_last_error(), file=sys.stderr)
    globals()["_job"] = job                      # la maniglia resta aperta finché vive questo processo


server = None
if not acceso():
    env = dict(os.environ, PATH=os.path.join(ZONOS, "build", "bin") + os.pathsep + os.environ["PATH"])
    os.makedirs(os.path.join(CASA, "registri"), exist_ok=True)
    server = subprocess.Popen([os.path.join(ZONOS, "build", "zonos3-server.exe"), "gguf/backbone-ptq.gguf", "--cpu",
                               "--tts-default-voices-dir", "gguf/voices", "--port", "1919"], cwd=ZONOS, env=env,
                              stdout=open(os.path.join(CASA, "registri", "voce-zonos.txt"), "a"), stderr=subprocess.STDOUT,
                              # priorità un po' più alta: se il processore è conteso, la voce non deve restare indietro
                              creationflags=getattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0))
    import atexit
    atexit.register(server.terminate)            # il server l'ha acceso questa voce: lo spegne lei
    lega_al_processo(server)                     # e muore con lei anche se la finestra viene chiusa di colpo
    for _ in range(120):
        if acceso():
            break
        time.sleep(0.5)
FREQ = 44100


def genera(testo, lingua):
    """Ginevra in streaming: pezzi di float32 a 44,1 kHz."""
    b = dict(text=testo, speaker_embedding_id=GINEVRA, speaker_mode="embedding", seed=11, stream=True,
             language="it" if lingua == "it" else "en_us",
             temperature=float(os.environ.get("JANICE_GINEVRA_TEMP", "0.5")),
             # Streaming a frame completi: il suono è identico alla lettura intera. Con l'impostazione di fabbrica
             # (stream_codebooks 1) i pezzi venivano decodificati con parte dei dati e il suono cambiava del 5-15%
             # (giro17, 13/12/2026). Costa 0,1 s in più prima del primo suono. JANICE_GINEVRA_FRAME=1 torna a prima.
             stream_codebooks=int(os.environ.get("JANICE_GINEVRA_FRAME", "10")), stream_codebooks_scope="all")
    r = urllib.request.Request(INDIRIZZO + "/v2/generate", json.dumps(b).encode("utf-8"), {"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=60) as h:
        resto = b""
        while True:
            x = h.read(8820)                      # circa 50 ms
            if not x:
                break
            x = resto + x
            n = len(x) // 4 * 4
            resto = x[n:]
            yield np.frombuffer(x[:n], "<f4")


genera("Prova.", "it").__next__()

coda: queue.Queue = queue.Queue()
giro = 0                      # cresce a ogni «zitta»: le frasi di un giro vecchio si buttano
chiusi: set = set()           # turni per cui è arrivato fine_turno


import re  # noqa: E402

# Il nome detto a qualcuno va tra virgole: «Prego Anna, sono...» senza virgola si legge come «io prego Anna».
# I nomi sono quelli di persone.json, nella casa.
def _nomi_di_casa() -> list[str]:
    try:
        with open(os.path.join(CASA, "persone.json"), encoding="utf-8") as f:
            return [v.get("nome", k) for k, v in json.load(f).get("persone", {}).items()]
    except (OSError, ValueError):
        return []


_NOMI = "|".join(re.escape(n) for n in _nomi_di_casa()) or r"(?!x)x"
VOCATIVO = re.compile(r"\b(Prego|Grazie|Ciao|Buongiorno|Buonasera|Certo|Certamente|Sì|No|Ok|Va bene|Scusa|Perfetto|Bene|Allora|Ecco)"
                      rf"\s+({_NOMI})\b\s*([,.!?;:]?)", re.I)


def virgole(t: str) -> str:
    return re.sub(r" {2,}", " ", VOCATIVO.sub(lambda m: f"{m.group(1)}, {m.group(2)}{m.group(3) or ','} ", t)).strip()


def spezza(t: str) -> list[str]:
    """Un testo lungo (un paragrafo intero, come nella presentazione del piano) Ginevra lo legge peggio: lo si divide
    in frasi, unendo i pezzi troppo corti. Ogni frase è una richiesta a sé (13/12/2026)."""
    pezzi, cur = [], ""
    for f in re.split(r"(?<=[.!?])\s+", t):
        cur = f"{cur} {f}".strip()
        if len(cur) >= 80:
            pezzi.append(cur)
            cur = ""
    if cur:
        if pezzi and len(cur) < 40:
            pezzi[-1] += " " + cur
        else:
            pezzi.append(cur)
    return pezzi or [t]


PAUSA = np.zeros(int(FREQ * 0.35), np.float32)       # tra una frase e l'altra dello stesso testo


def leggi(testo, lingua):
    for i, f in enumerate(spezza(testo)):
        if i:
            yield PAUSA
        yield from genera(f, lingua)


def lavora():
    attivo = None             # turno in corso
    while True:
        try:
            g, cosa, dati = coda.get(timeout=0.05)
        except queue.Empty:
            if attivo is not None and attivo in chiusi:
                scrivi(generato=attivo)       # tutto il turno è stato mandato
                attivo = None
            continue
        if g != giro:
            continue
        testo, lingua, turno = dati
        attivo = turno
        try:
            scrivi(frase=testo, turno=turno)
            t0, secondi = time.time(), 0.0
            for c in leggi(prepara(virgole(testo), lingua), lingua):
                if g != giro:
                    break
                a = np.clip(c * VOLUME, -1, 1)
                secondi += len(a) / FREQ

                scrivi(pcm=base64.b64encode((a * 32767).astype("<i2").tobytes()).decode("ascii"), turno=turno, t=round(time.time(), 3))
        except Exception as e:  # noqa: BLE001
            scrivi(errore=str(e)[:200])
        if g == giro:
            scrivi(fine_frase=turno, voce=round(secondi, 2), tempo=round(time.time() - t0, 2))
        if g != giro:
            attivo = None


threading.Thread(target=lavora, daemon=True).start()
scrivi(pronta=1, freq=FREQ)
for riga in sys.stdin:
    try:
        d = json.loads(riga)
    except ValueError:
        continue
    if d.get("zitta"):
        giro += 1
        while not coda.empty():
            coda.get_nowait()
    elif "fine_turno" in d:
        chiusi.add(d["fine_turno"])
    elif d.get("frase"):
        lingua = d.get("lingua") if d.get("lingua") in ("it", "en") else "it"
        coda.put((giro, "frase", (d["frase"], lingua, d.get("turno"))))
