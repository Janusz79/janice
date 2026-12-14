# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 1 · Interfacce: la voce. Si parla con Janice senza premere nulla, dal PC di casa.

Viene dalla prova «voce dal PC» (11-12/12/2026; la storia è in C:\Janice-casa\archivio\prove). Non scrive audio su disco.
  1. Il rilevatore di parlato (Silero VAD) sente quando qualcuno parla.
  2. faster-whisper trascrive a pezzi, in memoria, e cerca «hey/ciao Janice» (anche «Genis», «Giannis»...).
  3. Smart Turn v3.2 capisce quando chi parla ha finito, anche dopo una pausa a metà.
  4. Il System 1 (e il modello, se è incerto) conferma che la frase è rivolta a Janice.
  5. La risposta arriva in streaming e Ginevra la dice frase per frase. Se parli sopra, si ferma.
  6. Dopo la risposta Janice resta in ascolto 8 s (15 s se ha fatto una domanda). «Grazie» chiude.
Avvio: python -m janice voce (Janice.bat voce).
"""
from __future__ import annotations

import base64
import collections
import json
import os
import queue
import re
import sys
import threading
import time

sys.stdout.reconfigure(encoding="utf-8")
import numpy as np  # noqa: E402

from ... import casa, cronometro, modelli  # noqa: E402
from ...messaggi import Richiesta  # noqa: E402
from ...nucleo import COMANDI, Sessione  # noqa: E402
from ...orchestratore.giudizio import rivolta_a_janice as _rivolta  # noqa: E402
from ..aspetto import CORALLO, GRIGIO, LAVANDA, SABBIA, c  # noqa: E402
from . import ginevra  # noqa: E402
from .audio import Audio  # noqa: E402
from .orecchio import BLOCCO, FREQ, FineTurno, Rilevatore, Trascrittore, cerca_nome, chiude  # noqa: E402

QUI = os.path.dirname(os.path.abspath(__file__))
MISURE = os.environ.get("JANICE_MISURE") == "1"


class cervello:                     # i nomi della prova, per toccare poco il ciclo d'ascolto
    MISURE = MISURE

    @staticmethod
    def rivolta_a_janice(testo, ultima=None):
        return _rivolta(testo, ultima, stampa=scrivi if MISURE else (lambda *x: None))

FINESTRA = float(os.environ.get("JANICE_FINESTRA", "8"))              # personalita.md: 8 s
FINESTRA_DOMANDA = float(os.environ.get("JANICE_FINESTRA_DOMANDA", "15"))   # 15 s se ha fatto una domanda
CUFFIE = os.environ.get("JANICE_CUFFIE", "0") == "1"   # con le cuffie ogni voce interrompe; con le casse si scarta l'eco
SOGLIA_VAD, SOGLIA_VAD_GIU = 0.5, 0.35
SOGLIA_FINE = float(os.environ.get("JANICE_SOGLIA_FINE", "0.5"))
# Chi parla lo decide il nucleo (identita.per_canale): alla voce è chi ha aperto Janice sul PC, «non verificata».
PERSONA = "ospite"                  # per le righe a schermo; lo imposta Janice() dalla sessione
DUR = BLOCCO / FREQ
CONTINUA = float(os.environ.get("JANICE_CONTINUA", "2.0"))   # ripresa entro 2 s dalla fine del turno = era una pausa
FERMATI = re.compile(r"^\W*(ok |va bene )?(basta|fermati|ferma|stop|zitta|silenzio|ho capito|lascia stare)\b", re.I)


def ora():
    return time.strftime("%H:%M:%S")


def scrivi(*x):
    t = " ".join(str(v) for v in x)
    if t.startswith("Janice: "):
        t = c("  ◆ Janice  ", LAVANDA, grassetto=True) + t[8:]
    elif t.startswith("Tu: "):
        t = c(f"  {PERSONA} ❯ ", SABBIA, grassetto=True) + t[4:]
    elif t.lstrip().startswith(("[misura]", "(", "·")) or t[:2].isdigit():
        t = c(t, GRIGIO)
    print(t, flush=True)


class Voce:
    """Il processo della voce (voce_frasi.py, acceso da ginevra.py). Genera l'audio; qui lo si suona,
    nello stesso flusso del microfono, così l'eco si può togliere."""

    def __init__(self, audio, quando_suona):
        f = open(casa.percorso("registri", "voce-errori.txt"), "a", encoding="utf-8")   # si accumula: serve dopo un crash
        f.write(f"\n--- avvio {time.strftime('%d/%m/%Y %H:%M:%S')}\n")
        f.flush()
        self.p = ginevra.accendi(f)
        self.audio = audio
        self.pronta = threading.Event()
        self.freq = 24000
        self.turno_attivo = None
        self.suonati: set = set()      # turni di cui è già partito il primo suono
        self.generati: set = set()     # turni interamente generati
        self.recenti = collections.deque(maxlen=4)   # le ultime frasi, per riconoscere l'eco nel testo
        self.quando_suona = quando_suona
        threading.Thread(target=self._leggi, daemon=True).start()

    def _leggi(self):
        for riga in self.p.stdout:
            try:
                e = json.loads(riga)
            except ValueError:
                continue
            if "pcm" in e:
                if e.get("turno") != self.turno_attivo:
                    continue                       # audio di un turno interrotto: si butta
                if "t" in e:
                    self.ritardo_lettura = max(getattr(self, "ritardo_lettura", 0.0), time.time() - e["t"])
                a = np.frombuffer(base64.b64decode(e["pcm"]), "<i2").astype(np.float32) / 32767
                self.audio.suona(a, self.freq)
                if e["turno"] not in self.suonati:
                    self.suonati.add(e["turno"])
                    self.quando_suona(e["turno"])
            elif "frase" in e:
                self.recenti.append(e["frase"])
                if e.get("turno") == self.turno_attivo:
                    self.audio.inizia_frase()
            elif "fine_frase" in e:
                self.audio.fine_frase()            # la voce genera una frase alla volta: chiude sempre l'ultima
                if cervello.MISURE and e.get("voce"):
                    print(f"   [misura] voce: {e['voce']} s di parlato generati in {e['tempo']} s;"
                          f" ritardo massimo nel passarla alle casse {getattr(self, 'ritardo_lettura', 0):.2f} s", flush=True)
                    self.ritardo_lettura = 0.0
                if cervello.MISURE and (self.audio.vuoti or self.audio.intoppi):
                    print(f"   [misura] voce rimasta senza audio a metà frase: {self.audio.vuoti} volte {self.audio.dove};"
                          f" scheda audio non servita in tempo: {self.audio.intoppi} volte", flush=True)
                    self.audio.vuoti = self.audio.intoppi = 0
                    self.audio.dove = []
            elif "generato" in e:
                self.generati.add(e["generato"])
            elif "pronta" in e:
                self.freq = e.get("freq", 24000)
                self.pronta.set()
            elif "errore" in e:
                scrivi("   (voce:", e["errore"] + ")")
        scrivi("   (la voce si è chiusa: dettagli in voce-errori.txt)")

    def manda(self, **k):
        ginevra.manda(self.p, **k)

    @property
    def parlando(self) -> bool:
        return self.audio.parla()

    def frase(self, t, lingua, turno):
        if turno not in self.suonati:
            self.audio.aspetta_suono = True      # cronometro: segna il primo suono vero di questo turno
        self.turno_attivo = turno
        self.manda(frase=t, lingua=lingua, turno=turno)

    def fine_turno(self, turno):
        self.manda(fine_turno=turno)

    def finito(self, turno) -> bool:
        return turno in self.generati and not self.audio.parla()

    def zitta(self):
        self.turno_attivo = None
        self.manda(zitta=1)
        self.audio.zitta()

    def segnale(self):
        self.audio.segnale()


IT = set("il lo la gli le di che è non per una un sono hai ho con del della in ti mi se come cosa vuoi e alla al poi ma".split())
EN = set("the is are you your it to of and a i have not for with do what in on would like i'm it's this that can".split())


def lingua_di(t: str) -> str:
    """Italiano o inglese, contando le parole più comuni. In dubbio, italiano."""
    p = re.findall(r"[\w']+", t.lower())
    return "en" if sum(x in EN for x in p) > sum(x in IT for x in p) else "it"


def parole(t):
    return re.findall(r"\w+", t.lower())


def e_eco(sentito: str, recenti) -> bool:
    """Vero se ciò che il microfono ha sentito sono soprattutto parole che Janice sta dicendo (casse, non cuffie)."""
    p = parole(sentito)
    if not p:
        return True
    sue = set(parole(" ".join(recenti)))
    return sum(x in sue for x in p) / len(p) >= 0.5


INVENTATE = re.compile(r"grazie a tutti|grazie per (la visione|l'attenzione)|sottotitoli|amara\.org|iscriviti al canale|"
                       r"thanks for watching|www\.|\.info\b|\.com\b", re.I)
STOP = re.compile(r"\b(basta|fermati|ferma|stop|zitta|silenzio|aspetta|lascia stare|ho capito)\b", re.I)


def ferma_janice(sentito: str, recenti) -> bool:
    """Con le casse: Janice si ferma se sente il suo nome o una parola per fermarla, e non sono parole sue."""
    if not sentito:
        return False
    if cerca_nome(sentito) is not None:
        return True
    if e_eco(sentito, recenti):
        return False
    sue = " ".join(recenti).lower()
    m = STOP.search(sentito)
    return bool(m) and m.group(1).lower() not in sue


class Janice:
    def __init__(self):
        global PERSONA
        scrivi("Preparo Janice: voce, orecchio e modello. Ci vuole circa un minuto...")
        self.s = Sessione("voce", stanza="studio", stampa=scrivi)      # la sessione del nucleo, uguale al terminale
        PERSONA = self.s.persona
        if self.s.avviso:
            scrivi("   · " + self.s.avviso)
        self.conv = self.s.conv
        self.mic = Audio()
        self.voce = Voce(self.mic, self._primo_suono)
        self.vad = Rilevatore()
        self.vad_voce = Rilevatore()      # per togliere i silenzi prima di riconoscere chi parla
        self.fine = FineTurno()
        self.orecchio = Trascrittore()
        self.ricordi = self.s.apri_ricordi(notte=True)
        try:
            cervello.rivolta_a_janice("ciao Janice")           # carica il System 1 (processore)
            modelli.testo("giudica", [{"role": "user", "content": "Rispondi S."}], temperatura=0, massimo=10)   # e il modello nella GPU
        except OSError as e:
            scrivi("   (il modello non risponde: Ollama è acceso?", e, ")")
        self.turno = 0
        self.finestra_fino = 0.0
        self.finestra_aperta = 0.0
        self.risposta = None          # (turno, evento annulla, thread)
        self.ultimo_turno = None      # per riprendere una frase interrotta da una pausa
        self.ultima_di_janice = None
        self.t_fine_utente = {}       # turno -> quando l'utente ha smesso di parlare
        self.cron = {}                # turno -> cronometro (dove va il tempo prima del primo suono)
        self.frasi_mandate = {}       # turno -> quante frasi
        self.lock = threading.Lock()
        if not self.voce.pronta.wait(180):
            scrivi("La voce non è partita: Janice risponde solo per iscritto. Dettagli in voce-errori.txt")

    # ------------------------------------------------------------ eventi della voce

    def _primo_suono(self, turno):
        """Il primo audio di Ginevra per questo turno è pronto (suonerà dopo la scorta)."""
        c = self.cron.get(turno)
        if c:
            c.segna("voce_pronta")

    def _suono_partito(self):
        """La voce è uscita davvero dalle casse: chiude il cronometro del turno."""
        t, self.mic.t_suono = self.mic.t_suono, None
        c = self.cron.get(self.turno)
        if c and t:
            c.suono(t)

    def _voce_finita(self, turno, interrotta):
        with self.lock:
            if self.risposta and self.risposta[0] == turno:
                self._apri_finestra()
                self.risposta = None

    def _apri_finestra(self):
        domanda = bool(self.ultima_di_janice and self.ultima_di_janice.rstrip().endswith("?"))
        self.finestra_fino = time.time() + (FINESTRA_DOMANDA if domanda else FINESTRA)
        self.finestra_aperta = time.time()
        scrivi(f"{ora()} · ti ascolto ancora {FINESTRA_DOMANDA if domanda else FINESTRA:.0f} s")

    def parla_ora(self) -> bool:
        return self.voce.parlando or self.risposta is not None

    def in_finestra(self) -> bool:
        return self.parla_ora() or time.time() < self.finestra_fino

    # ------------------------------------------------------------ risposta

    def interrompi(self, avvisa=True):
        with self.lock:
            c_era = self.risposta is not None
            if self.risposta:
                self.risposta[1].set()
                self.risposta = None
        self.voce.zitta()
        if avvisa and c_era:
            scrivi(f"{ora()} · (interrotta)")

    def rispondi(self, r: Richiesta, t_fine: float, cron: cronometro.Cronometro | None = None):
        self.interrompi(avvisa=self.risposta is not None)
        self.turno += 1
        turno, annulla = self.turno, threading.Event()
        self.t_fine_utente[turno] = t_fine
        self.cron = {turno: cron or cronometro.Cronometro(t_fine, stampa=scrivi, canale=r.canale)}
        th = threading.Thread(target=self._rispondi, args=(r, turno, annulla), daemon=True)
        with self.lock:
            self.risposta = (turno, annulla, th)
        th.start()

    def _rispondi(self, r, turno, annulla):
        n = 0
        gen = self.conv.generazione
        dette = []
        cron = self.cron.get(turno)
        cronometro.usa(cron)              # nucleo, orchestratore e motori lavorano in questo filo
        try:
            for f in self.s.rispondi(r, annullata=annulla.is_set):
                if annulla.is_set():
                    break
                if n == 0 and cron:
                    cron.segna("prima_frase")
                if n == 0 and cervello.MISURE:
                    fissi = self.conv.ricordi_fissi.get(r.spazio) or []
                    if fissi and getattr(self.conv, "ricordi_cercati", False):
                        scrivi("      [misura] dalla memoria, per tutta la conversazione: " + " · ".join(fissi))
                    if self.conv.ricordi:
                        scrivi("      [misura] dalla memoria, nuovi per questa frase: " + " · ".join(self.conv.ricordi))
                lingua = lingua_di(f)       # la voce sceglie italiano o inglese frase per frase
                if cervello.MISURE:
                    scrivi(f"      [misura] frase pronta {time.time() - self.t_fine_utente[turno]:.2f} s dopo la fine della tua frase")
                scrivi(f"Janice: {f}")
                self.voce.frase(f, lingua, turno)
                self.ultima_di_janice = f
                dette.append(f)
                n += 1
        except OSError as e:
            scrivi("   Ollama non risponde:", e)
        finally:
            cronometro.usa(None)
            if cron:
                cron.risposta_finita(n, interrotta=annulla.is_set())
        # Nell'episodio va solo ciò che è valso: se era una pausa a metà frase, la frase intera arriva dopo.
        if gen == self.conv.generazione:
            self.s.ricorda(r, dette, interrotta=annulla.is_set())
        self.voce.fine_turno(turno)
        if n == 0:   # niente da dire: la finestra si apre subito
            with self.lock:
                if self.risposta and self.risposta[0] == turno:
                    self.risposta = None
                    self._apri_finestra()

    # ------------------------------------------------------------ un turno dell'utente

    def giudica_presto(self, testo):
        """Avvia il giudizio rapido in un filo a parte; restituisce un dizionario che si riempie con l'esito."""
        g = {"testo": testo}

        def lavora():
            try:
                g["si"] = cervello.rivolta_a_janice(testo)
            except OSError:
                pass
        g["filo"] = threading.Thread(target=lavora, daemon=True)
        g["filo"].start()
        return g

    def chiudi_turno(self, audio, nome_trovato, in_finestra, t_fine, interruzione=False, canale="voce", giudizio=None,
                     info=None):
        i = time.time()
        cron = cronometro.Cronometro(t_fine, stampa=scrivi, canale=canale, finestra=in_finestra, nome=nome_trovato,
                                     audio_s=round(len(audio) / FREQ, 2), **(info or {}))
        cron.segna("chiuso", i)
        testo, lingua = self.orecchio(audio)
        a = time.time() - i
        cron.segna("trascritto")
        if not testo:
            return
        if INVENTATE.search(testo):
            # frasi che Whisper inventa sul rumore o sul residuo dell'eco: non sono tue
            if cervello.MISURE:
                scrivi(f"      [misura] scartata come frase inventata dalla trascrizione: «{testo}»")
            return
        pos = cerca_nome(testo)
        if pos is not None:
            testo = testo[pos:]          # ciò che viene prima del nome non si conserva
        elif not in_finestra:
            scrivi(f"{ora()} · (nome non confermato dalla trascrizione completa: frase scartata)")
            return
        if interruzione and FERMATI.match(testo):
            scrivi(f"Tu: {testo}\n{ora()} · mi fermo")
            self._apri_finestra()
            return
        if in_finestra and chiude(testo) and time.time() - self.finestra_aperta < 1.5 and len(audio) / FREQ < 1.5:
            # un «grazie» corto appena finita la risposta è spesso il residuo della sua eco: non chiude
            if cervello.MISURE:
                scrivi(f"      [misura] «{testo}» subito dopo la mia voce: lo prendo per eco, la finestra resta aperta")
            return
        if in_finestra and (chiude(testo) or FERMATI.match(testo) and len(parole(testo)) <= 8):
            self.finestra_fino = 0
            scrivi(f"Tu: {testo}\n{ora()} · finestra chiusa. Per richiamarmi: «ciao Janice».")
            return
        i = time.time()
        si = None
        if giudizio and not in_finestra:
            giudizio["filo"].join(timeout=3)
            # vale solo se la frase finale comincia come quella giudicata e il giudizio era sì
            if giudizio.get("si") and parole(testo)[:6] == parole(giudizio["testo"])[:6]:
                si = True
        if si is None:
            si = cervello.rivolta_a_janice(testo, self.ultima_di_janice if in_finestra else None)
        g = time.time() - i
        cron.segna("giudicato")
        cron.nota(giudizio_presto=bool(giudizio and not in_finestra and si and giudizio.get("si")), lingua=lingua)
        if not si:
            scrivi(f"{ora()} · (sentito qualcosa non rivolto a me: ignorato e non conservato)  [giudizio {g:.2f} s]")
            if cervello.MISURE:
                scrivi(f"      [misura] la frase scartata era: «{testo}»")
            return
        global PERSONA
        voce, parlato = self.solo_parlato(audio)
        r = self.s.richiesta(testo, lingua=lingua, canale=canale, audio=voce, parlato=parlato)
        cron.segna("riconosciuto")
        PERSONA = self.s.persona
        scrivi(f"Tu: {testo}   [trascrizione {a:.2f} s, giudizio {g:.2f} s]")
        if self.s.punteggi:
            scrivi(f"      [voce] {self.s.nome} ({self.s.certezza}) · " +
                   " · ".join(f"{p} {v:.2f}" for p, v in self.s.punteggi.items()) + f" · {parlato:.1f} s di parlato")
        self.ultimo_turno = dict(audio=audio, nome=nome_trovato, finestra=in_finestra, t_fine=t_fine,
                                 copia=self.conv.copia())
        self.rispondi(r, t_fine, cron)

    def solo_parlato(self, audio):
        """Il turno senza i silenzi, per il riconoscimento della voce: (audio, secondi di parlato).
        Usa un rilevatore suo, per non disturbare quello che ascolta."""
        self.vad_voce.azzera()
        blocchi = [audio[i:i + BLOCCO] for i in range(0, len(audio) - BLOCCO + 1, BLOCCO)]
        si = [b for b in blocchi if self.vad_voce(b) >= 0.5]
        if not si:
            return audio, 0.0
        return np.concatenate(si), len(si) * BLOCCO / FREQ

    def continua_turno(self, t_inizio):
        """Se riprendi a parlare subito dopo la fine del turno, era solo una pausa: Janice si ferma,
        dimentica la risposta appena cominciata e ascolta la frase intera."""
        u = self.ultimo_turno
        if not u or t_inizio - u["t_fine"] > CONTINUA or self.voce.parlando:   # se lei parla già, è la sua eco
            return None
        self.ultimo_turno = None
        with self.lock:
            if self.risposta:
                self.risposta[1].set()
                self.risposta = None
        self.voce.zitta()
        self.conv.ripristina(u["copia"])
        scrivi(f"{ora()} · (era una pausa: ascolto il resto)")
        return u

    # ------------------------------------------------------------ il ciclo d'ascolto

    def ascolta(self):
        pre = collections.deque(maxlen=int(0.4 / DUR))       # 0,4 s prima del parlato, per non tagliare la prima sillaba
        seg = None
        self.mic.avvia()
        rit = self.mic.misura_ritardo()
        scrivi(f"   (ritardo casse → microfono: {self.mic.ritardo * 1000:.0f} ms{'' if rit else ', valore di riserva: il segnale non è tornato'})")
        scrivi(f"\nPronta. Microfono: {self.mic.nome}. {'Cuffie' if CUFFIE else 'Casse'}: "
               f"{'ogni voce mi interrompe' if CUFFIE else 'per interrompermi parla sopra di me con parole diverse dalle mie'}.\n"
               f"Chiamami con «ciao Janice» o «hey Janice». So fare: {self.s.sa_fare()}.\n"
               "Puoi anche scrivere una frase e premere INVIO · «aiuto» = i comandi · «fine» = esci.\n")
        while not self.uscire:
            try:
                t, a = self.mic.blocco()
            except queue.Empty:
                continue
            if self.mic.t_suono:
                self._suono_partito()
            with self.lock:
                if self.risposta and self.voce.finito(self.risposta[0]):
                    self.risposta = None
                    self._apri_finestra()
            if seg is None and self.ricordi.episodio is not None and not self.in_finestra():
                scrivi(f"{ora()} · conversazione finita: la ricordo")
                self.s.fine_episodio()                 # fine della conversazione: episodio chiuso, fatti estratti a parte
            p = self.vad(a)
            if seg is None:
                pre.append(a)
                if p < SOGLIA_VAD:
                    continue
                seg = dict(audio=list(pre), parlato=0.0, silenzio=0.0, t_silenzio=None, nome=False,
                           finestra=self.in_finestra(), janice_parlava=self.parla_ora(), ultimo_parziale=0.0,
                           controlli=0, interrotta=False, prob_fine=None, giudizio=None)
                pre.clear()
                u = self.continua_turno(t)
                if u:
                    seg.update(audio=[u["audio"]] + seg["audio"], nome=u["nome"], finestra=u["finestra"],
                               janice_parlava=False, parlato=1.0)
                continue
            seg["audio"].append(a)
            if p >= SOGLIA_VAD_GIU:
                seg["parlato"] += DUR + seg["silenzio"]
                seg["silenzio"], seg["t_silenzio"], seg["controlli"] = 0.0, None, 0
            else:
                seg["silenzio"] += DUR
                seg["t_silenzio"] = seg["t_silenzio"] or t
            durata = len(seg["audio"]) * DUR

            # Janice sta parlando e qualcuno parla sopra: è un'interruzione o è l'eco delle casse?
            # La cancellazione dell'eco toglie circa 10 dB: non basta perché il resto non venga trascritto
            # (Whisper sul residuo inventa frasi come «grazie per la visione»). Per questo, con le casse,
            # Janice si ferma solo se sente il suo nome o una parola per fermarla che lei non sta dicendo.
            if p >= SOGLIA_VAD and not self.parla_ora():
                seg["dopo"] = seg.get("dopo", 0) + 1                 # parlato dopo che Janice ha finito
                seg.setdefault("inizio_dopo", len(seg["audio"]))
            if seg["janice_parlava"] and not seg["interrotta"] and seg["parlato"] >= 0.4 and self.parla_ora():
                if CUFFIE:
                    seg["interrotta"] = True
                elif durata - seg["ultimo_parziale"] >= 0.6:
                    seg["ultimo_parziale"] = durata
                    sentito, _ = self.orecchio(np.concatenate(seg["audio"][-int(3.0 / DUR):]), veloce=True)
                    seg["interrotta"] = ferma_janice(sentito, self.voce.recenti)
                    if cervello.MISURE:
                        scrivi(f"      [misura] mentre parlo sento: «{sentito}» -> {'interruzione' if seg['interrotta'] else 'non mi fermo'}")
                if seg["interrotta"]:
                    self.interrompi()
                    seg["finestra"] = True
                    seg["audio"] = seg["audio"][-int(3.0 / DUR):]

            # Fuori dalla finestra si cerca il nome mentre si parla, a pezzi.
            # Trovato il nome, il giudizio rapido parte mentre stai ancora parlando, appena ci sono
            # almeno quattro parole dopo il nome: così alla fine della frase spesso è già pronto.
            cerca = not seg["nome"] or seg["giudizio"] is None
            if not seg["finestra"] and cerca and durata - seg["ultimo_parziale"] >= 0.8 and seg["silenzio"] == 0:
                seg["ultimo_parziale"] = durata
                parziale, _ = self.orecchio(np.concatenate(seg["audio"]), veloce=True)
                pos = cerca_nome(parziale)
                if pos is not None and not seg["nome"]:
                    seg["nome"] = True
                    self.voce.segnale()
                    scrivi(f"{ora()} · ti ascolto")
                if pos is not None and len(parole(parziale[pos:])) >= 6:
                    seg["giudizio"] = self.giudica_presto(parziale[pos:])
                elif pos is None and durata > 12:          # senza nome si tengono solo gli ultimi 8 s, il resto si butta
                    seg["audio"] = seg["audio"][-int(8 / DUR):]
                    seg["ultimo_parziale"] = len(seg["audio"]) * DUR

            utile = seg["nome"] or seg["finestra"] and (not seg["janice_parlava"] or seg["interrotta"])
            if not utile and not seg["janice_parlava"]:
                # Fine di un pezzo senza nome: un ultimo controllo sull'ultima parte, poi si butta.
                if seg["silenzio"] >= 0.5:
                    parziale, _ = self.orecchio(np.concatenate(seg["audio"]), veloce=True)
                    if cerca_nome(parziale) is not None:
                        seg["nome"] = True
                        self.voce.segnale()
                    else:
                        seg = None
                        self.vad.azzera()
                continue
            if seg["janice_parlava"] and not seg["interrotta"]:
                if seg["silenzio"] >= 0.5 or not self.parla_ora() and seg["silenzio"] >= 0.2:
                    if not self.parla_ora() and seg.get("dopo", 0) * DUR >= 0.4:
                        seg["janice_parlava"] = False     # Janice ha finito mentre parlavi: la frase vale, era in finestra
                        seg["finestra"] = True
                        seg["audio"] = seg["audio"][max(0, seg["inizio_dopo"] - int(0.6 / DUR)):]   # via l'eco iniziale
                    else:
                        if cervello.MISURE:
                            scrivi("      [misura] voce sentita mentre parlavo e finita con me: era la mia eco, scartata")
                        seg = None                        # era l'eco di Janice
                continue

            # Fine del turno: Smart Turn dopo 0,2 s di silenzio, poi di nuovo a 0,6 e 1,2 s; a 2 s si chiude comunque.
            fatto = False
            for soglia in (0.2, 0.6, 1.2):
                if seg["silenzio"] >= soglia and seg["controlli"] < [0.2, 0.6, 1.2].index(soglia) + 1:
                    seg["controlli"] += 1
                    seg["prob_fine"] = self.fine(np.concatenate(seg["audio"]))
                    fatto = seg["prob_fine"] >= SOGLIA_FINE
            if seg["silenzio"] >= 2.0:
                fatto = True
            if seg["parlato"] < 0.25 and fatto:      # un colpo di tosse, un rumore
                if cervello.MISURE and seg["finestra"]:
                    scrivi("      [misura] suono troppo breve, scartato")
                seg = None
                continue
            if fatto or durata > 30:
                audio = np.concatenate(seg["audio"])
                scrivi(f"{ora()} · fine turno (Smart Turn {seg['prob_fine'] or 0:.2f}, silenzio {seg['silenzio']:.1f} s)")
                s, seg = seg, None
                self.vad.azzera()
                try:
                    self.chiudi_turno(audio, s["nome"], s["finestra"], s["t_silenzio"] or time.time(), s["interrotta"],
                                      giudizio=s["giudizio"], info=dict(smart_turn=round(s["prob_fine"] or 0, 2),
                                                                         silenzio_s=round(s["silenzio"], 2)))
                except OSError as e:
                    scrivi("   Ollama non risponde:", e)
                del audio

    def tastiera(self):
        for riga in sys.stdin:
            t = riga.strip()
            if not t:
                continue
            comando = t.lower().lstrip("/")
            if comando in ("fine", "esci"):
                break
            if comando == "nuova":
                self.interrompi()
                self.s.nuova()
                scrivi("Conversazione azzerata.")
                continue
            if comando == "aiuto":
                scrivi("   Comandi: " + " · ".join(f"{k} = {v}" for k, v in COMANDI))
                continue
            if comando == "spesa":
                scrivi("   Lista della spesa: " + (", ".join(self.s.spesa()) or "vuota"))
                continue
            if comando == "promemoria":
                scrivi("   Promemoria: " + ("; ".join(f"{p['cosa']}, {p['quando']}" for p in self.s.promemoria()) or "nessuno"))
                continue
            if comando == "eventi":
                for e in self.s.eventi() or []:
                    scrivi(f"   {e.ora[11:19]}  {e.tipo_evento}  {e.fatto}")
                continue
            self.rispondi(self.s.richiesta(t, canale="app"), time.time())
        self.uscire = True

    def avvia(self):
        self.uscire = False
        threading.Thread(target=self.tastiera, daemon=True).start()
        try:
            self.ascolta()
        except KeyboardInterrupt:
            pass
        finally:
            self.mic.ferma()
            self.voce.p.terminate()
            scrivi("Salvo la conversazione nella memoria...")
            self.s.chiudi()


def registra_crash():
    """Ogni errore non gestito, anche nei fili secondari, finisce in registri\\voce-crash.txt con data e ora."""
    import traceback

    def scrivi_crash(tipo, valore, tb, dove="principale"):
        with open(casa.percorso("registri", "voce-crash.txt"), "a", encoding="utf-8") as f:
            f.write(f"\n--- {time.strftime('%d/%m/%Y %H:%M:%S')} ({dove})\n")
            traceback.print_exception(tipo, valore, tb, file=f)
        traceback.print_exception(tipo, valore, tb)
    sys.excepthook = scrivi_crash
    threading.excepthook = lambda a: scrivi_crash(a.exc_type, a.exc_value, a.exc_traceback,
                                                  getattr(a.thread, "name", "filo"))


def main():
    registra_crash()
    casa.personalita()
    Janice().avvia()
