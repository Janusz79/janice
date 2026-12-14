# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 1 · Interfacce: la voce dal telefono (passo 4 dell'accesso dal telefono).

Dal telefono si parla solo tenendo premuto un pulsante, e tutto il resto
si fa in casa. Il telefono registra e manda l'audio grezzo; qui lo si trascrive (lo stesso orecchio della voce sul
PC), si decide chi parla, Janice risponde, e Ginevra (la stessa voce del PC) genera l'audio che torna al telefono.
Il telefono non trascrive e non sintetizza niente.

Chi parla dal telefono: una persona è certa solo con la voce riconosciuta con certezza
E il suo telefono abbinato. Se la voce è incerta, o non ci sono ancora impronte, resta la persona del telefono ma
«non_verificata»: le azioni che vogliono identità certa rispondono «confermami che sei tu». Se la voce è
riconosciuta con certezza ma è di un'altra persona, chi parla è un ospite.

Qui solo voce e regola d'identità: il turno lo tiene il server (un turno alla volta, la scheda video è una).
"""
from __future__ import annotations

import base64
import json
import queue
import threading
import time

FREQ = 16000                 # quello che manda il telefono: 16 kHz, mono, PCM a 16 bit
MAX_SECONDI = 60             # un turno detto tenendo premuto non arriva a un minuto
MAX_BYTE = MAX_SECONDI * FREQ * 2
MIN_SECONDI = 0.3            # sotto, è un tocco sul pulsante, non una frase


def dal_telefono(t: dict, audio, riconoscitore=None) -> tuple[str, str, str]:
    """(persona, spazio, certezza) per un turno detto a voce dal telefono t. Le regole sono nel commento in cima."""
    from ...identita import OSPITE, telefoni
    persona, spazio, certezza = telefoni.identita(t)
    if persona == "ospite":
        return persona, spazio, certezza
    if riconoscitore is None:
        from ...identita import riconoscitore as r
        riconoscitore = r()
    if riconoscitore is None:                          # nessuna impronta: il telefono da solo non basta
        return persona, spazio, "non_verificata"
    chi, cert, _ = riconoscitore.chi(audio)
    if cert == "certo" and chi == persona:
        return persona, spazio, "certo"
    if cert == "certo":                                # la voce è sicura, ed è di un altro: un ospite
        return OSPITE
    return persona, spazio, "non_verificata"


class Orecchio:
    """Il trascrittore, caricato alla prima frase detta dal telefono (prende posto sulla scheda video)."""

    def __init__(self, fabbrica=None):
        self._t, self._fabbrica, self._lock = None, fabbrica, threading.Lock()

    def __call__(self, audio) -> tuple[str, str]:
        with self._lock:
            if self._t is None:
                if self._fabbrica is None:
                    from ..voce.orecchio import Trascrittore
                    self._fabbrica = Trascrittore
                self._t = self._fabbrica()
        return self._t(audio)


class Bocca:
    """Ginevra per i telefoni: un processo voce_frasi (acceso da ginevra.py) alla prima risposta a voce.

    turno(frasi, lingua) prende le frasi di Janice mentre arrivano e restituisce, nell'ordine, {"frase": ...} e
    {"audio": base64 di PCM a 16 bit, "freq": ...}: il server le manda al telefono una riga alla volta."""

    ATTESA_PRONTA = 15       # Ginevra si accende con il server (prepara); se a un turno non è ancora pronta, solo testo
    ATTESA_AUDIO = 120       # tra un pezzo d'audio e il successivo

    def __init__(self, accendi=None, stampa=print):
        self._accendi, self.stampa = accendi, stampa
        self.p = None
        self.freq = 24000
        self.pronta = threading.Event()
        self._code: dict[int, queue.Queue] = {}
        self._n = 0
        self._lock = threading.Lock()

    # ------------------------------------------------ il processo

    def _avvia(self) -> bool:
        with self._lock:
            if self.p is not None and self.p.poll() is None:
                return True
            from ..voce import ginevra
            if self._accendi is None:
                from ... import casa
                def _accendi():
                    f = open(casa.percorso("registri", "voce-errori.txt"), "a", encoding="utf-8")
                    f.write(f"\n--- avvio dal telefono {time.strftime('%d/%m/%Y %H:%M:%S')}\n")
                    f.flush()
                    return ginevra.accendi(f)
                self._accendi = _accendi
            try:
                self.p = self._accendi()
            except OSError as e:
                self.stampa(f"  · la voce non parte ({e}): il telefono riceve solo il testo")
                self.p = None
                return False
            self.pronta.clear()
            threading.Thread(target=self._leggi, args=(self.p,), daemon=True, name="ginevra-telefono").start()
            return True

    def _leggi(self, p):
        for riga in p.stdout:
            try:
                e = json.loads(riga)
            except ValueError:
                continue
            if "pronta" in e:
                self.freq = e.get("freq", self.freq)
                self.pronta.set()
                continue
            if "errore" in e:
                for q in list(self._code.values()):
                    q.put({"errore_voce": e["errore"]})
                continue
            turno = e.get("turno", e.get("generato"))
            q = self._code.get(turno)
            if q is None:
                continue
            if "pcm" in e:
                q.put({"audio": e["pcm"], "freq": self.freq})
            elif "generato" in e:
                q.put({"generato": True})
        for q in list(self._code.values()):           # il processo è finito: nessuno resta ad aspettare
            q.put({"errore_voce": "la voce si è chiusa (dettagli in registri/voce-errori.txt)"})
        self.pronta.clear()

    def prepara(self):
        """Accende Ginevra subito, senza aspettarla: carica il modello mentre nessuno parla ancora."""
        threading.Thread(target=self._avvia, daemon=True, name="prepara-ginevra").start()

    def _manda(self, **k) -> bool:
        from ..voce import ginevra
        return self.p is not None and ginevra.manda(self.p, **k)

    def chiudi(self):
        if self.p is not None:
            from ..voce import ginevra
            ginevra.chiudi(self.p)
            self.p = None

    # ------------------------------------------------ un turno

    def turno(self, frasi, lingua: str = "it", basta: threading.Event | None = None):
        """Testo e audio di un turno, nell'ordine in cui il telefono li deve mostrare e suonare.
        Se la voce non c'è, solo il testo (con un avviso). Se il telefono chiude a metà, Ginevra si zittisce, basta
        si accende (chi produce le frasi la guarda per fermarsi) e si aspetta che le frasi finiscano: il turno torna
        a chi lo tiene solo quando la sessione non lavora più."""
        voce = self._avvia() and self.pronta.wait(self.ATTESA_PRONTA)
        if not voce:
            yield {"avviso": "la voce di Janice si sta ancora preparando: per ora rispondo per scritto"
                   if self.p is not None and self.p.poll() is None
                   else "la voce di Janice non è disponibile (registri/voce-errori.txt): per ora rispondo per scritto"}
            for f in frasi:
                yield {"frase": f}
            return
        with self._lock:
            self._n += 1
            n = self._n
            q = self._code[n] = queue.Queue()

        errore: list[BaseException] = []

        def testo():
            try:
                for f in frasi:
                    q.put({"frase": f})
                    self._manda(frase=f, lingua=lingua, turno=n)
            except BaseException as e:                  # noqa: BLE001 — torna a chi legge, nell'ordine giusto
                errore.append(e)
            finally:
                self._manda(fine_turno=n)
                q.put({"testo_finito": True})

        filo = threading.Thread(target=testo, daemon=True, name=f"frasi-telefono-{n}")
        filo.start()
        finito = generato = False
        try:
            while not (finito and generato):
                try:
                    e = q.get(timeout=self.ATTESA_AUDIO)
                except queue.Empty:
                    yield {"avviso": "la voce ci mette troppo: smetto di aspettarla"}
                    break
                if "testo_finito" in e:
                    finito = True
                    if errore:
                        raise errore[0]
                elif "generato" in e:
                    generato = True
                elif "errore_voce" in e:
                    yield {"avviso": e["errore_voce"]}
                    generato = True                      # niente più audio per questo turno; il testo continua
                else:
                    yield e
        finally:
            if not (finito and generato):
                self._manda(zitta=1)
                if basta is not None:
                    basta.set()
                filo.join()
            with self._lock:
                self._code.pop(n, None)


def pcm_in_float(dati: bytes):
    """I byte del telefono (PCM a 16 bit, little-endian) in campioni float32 tra -1 e 1, come vuole l'orecchio."""
    import numpy as np
    return np.frombuffer(dati[: len(dati) // 2 * 2], "<i2").astype(np.float32) / 32768.0
