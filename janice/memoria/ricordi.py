# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""La parte dell'orchestratore che usa la memoria: decide cosa ricordare e cosa ripescare (blocco 5).

  * ogni conversazione è un episodio, nello spazio di chi parla;
  * a fine episodio il modello legge la conversazione a pezzi, quanto entra nella sua memoria di lavoro, e propone
    tutti i fatti da ricordare (senza tetto fisso), quali vecchi fatti sono superati e un riassunto dell'episodio;
    il programma controlla le proposte (spazio, numeri esistenti) prima di scriverle;
  * il System One guarda quanto della conversazione è rimasto fuori dai fatti: se è molto, l'episodio va nella coda
    da rileggere di notte con calma (`python -m janice rileggi`);
  * le critiche a Janice e le richieste di imparare diventano testimonianze su Janice (per il System 3);
  * prima di rispondere si ripescano fatti e riassunti dello spazio di chi parla e dello spazio comune, quanti ne
    entrano nello spazio libero del modello; lo spazio ospiti è isolato;
  * le cose delicate (salute, dolori di famiglia...) si ricordano come le altre, ma arrivano a Janice solo se chi
    parla le nomina per primo.
Se la memoria non parte, Janice funziona lo stesso, senza memoria.
"""
from __future__ import annotations

import threading

from .. import casa, modelli
from .. import strumenti as S

ESTRAI = """Sei la parte di Janice che decide cosa ricordare di una conversazione. Janice è l'assistente AI di una casa: {chi_vive}
Leggi {pezzo} e scrivi TUTTI i fatti utili da ricordare: cosa racconta {chi} di sé e degli altri, la sua storia, preferenze, progetti, decisioni, persone, luoghi, date, sentimenti.
Regole:
- Un fatto per riga, che comincia con «- »: una frase breve in terza persona, con i nomi («- La mamma di Anna ama cucinare»).
- Non c'è un numero massimo: un racconto lungo dà molti fatti. Leggi fino all'ultima riga, la fine conta quanto l'inizio.
- Solo ciò che {chi} ha detto o confermato. Non ricordare le risposte e i consigli di Janice, né le richieste del momento già eseguite.
- Non ripetere i fatti già ricordati. Se un fatto nuovo cambia uno di quelli, aggiungi in fondo alla riga [supera N] col suo numero.
- Comincia la riga con «- (!) » se il fatto è delicato: salute fisica o mentale, diagnosi, lutti, traumi, abbandoni e rotture di famiglia, debiti, sesso, religione, politica.
- Alla fine una riga «RIASSUNTO: » con 2-4 frasi in terza persona sul filo del discorso (di cosa si è parlato, cosa ha raccontato {chi}), senza i consigli di Janice. Nel riassunto niente malattie, diagnosi, lutti, traumi, abbandoni, debiti: se se n'è parlato, scrivi solo «ha raccontato momenti difficili».
- Niente altro: niente titoli, niente JSON."""

RILEGGI = """\nQuesta è una rilettura con calma: i fatti già ricordati sopra vengono anche da questa conversazione. Cerca ciò che manca, soprattutto nelle parti lunghe del racconto."""

UNISCI = """Ecco i riassunti delle parti di una stessa conversazione tra {chi} e Janice, in ordine.
Scrivi un solo riassunto di 3-6 frasi, in terza persona: di cosa si è parlato e cosa ha raccontato {chi}. Niente consigli di Janice. Solo il testo del riassunto.
""" + "{delicati}"

DELICATI = """Il riassunto lo legge Janice in ogni conversazione, quindi non deve contenere cose delicate: niente malattie, diagnosi, sigle mediche, lutti, traumi, abbandoni, debiti, sesso, religione, politica. Se se n'è parlato, scrivi solo in generale che {chi} ha raccontato momenti difficili, senza dire quali."""

CARATTERI_PER_TOKEN = 2.2       # stima prudente (misurata con Gemma 4 il 13/12/2026)
RISERVA_RISPOSTA = 700          # token lasciati alla risposta del modello
MAX_RICORDI, MIN_RICORDI = 40, 3


def _token(caratteri: int) -> int:
    return int(caratteri / CARATTERI_PER_TOKEN) + 1


def leggi_risposta(testo: str) -> tuple[list[tuple[str, bool, int | None]], str]:
    """Dalle righe del modello: [(fatto, delicato, supera)], riassunto. Le righe che non tornano si lasciano."""
    import re
    fatti, riassunto = [], ""
    for riga in (testo or "").splitlines():
        riga = riga.strip()
        if riga.upper().startswith("RIASSUNTO:"):
            riassunto = riga.split(":", 1)[1].strip()
            continue
        if not riga.startswith(("- ", "* ")):
            continue
        riga = riga[2:].strip()
        delicato = riga.startswith("(!)")
        riga = riga[3:].strip() if delicato else riga
        s = re.search(r"\[supera\s+(\d+)\]\s*$", riga, re.I)
        if s:
            riga = riga[:s.start()].strip()
        if 3 < len(riga) <= 240:
            fatti.append((riga, delicato, int(s.group(1)) if s else None))
    return fatti, riassunto


def quasi_uguali(a: str, b: str, soglia: float = 0.75) -> bool:
    """Lo stesso fatto detto con parole appena diverse: le parole in comune sono quasi tutte."""
    import re
    pa, pb = (set(re.findall(r"\w{3,}", x.lower())) for x in (a, b))
    return bool(pa and pb) and len(pa & pb) / len(pa | pb) >= soglia


def pezzi_conversazione(battute: list[dict], caratteri: int, sovrapposte: int = 2) -> list[list[dict]]:
    """Divide le battute in pezzi di al massimo `caratteri`; ogni pezzo riprende le ultime battute del precedente."""
    pezzi, ora, n = [], [], 0
    for b in battute:
        l = len(b["chi"]) + len(b["testo"]) + 3
        if ora and n + l > caratteri:
            pezzi.append(ora)
            ora = ora[-sovrapposte:] if sovrapposte else []
            n = sum(len(x["chi"]) + len(x["testo"]) + 3 for x in ora)
        ora.append(b)
        n += l
    if ora and (not pezzi or ora[-1] is not pezzi[-1][-1]):
        pezzi.append(ora)
    return pezzi


class Ricordi:
    def __init__(self, stampa=print):
        self.stampa = stampa
        self.m = None
        # Un episodio aperto per ogni spazio: in una conversazione a più voci ognuno ha il suo,
        # con le sue frasi e le risposte di Janice a lui, nel suo spazio.
        self.aperti: dict[str, tuple[int, str]] = {}      # spazio -> (episodio, persona)
        self.lock = threading.Lock()
        self.mostra = True               # stampa i fatti ricordati (no quando si rilegge di notte)
        self.fili: list[tuple[threading.Thread, int]] = []     # (filo, episodio) delle estrazioni partite
        try:
            import sqlite_vec  # noqa: F401
            from .memoria import Memoria
            self.m = Memoria()
        except ImportError:         # questo processo non ha i pacchetti della memoria: la usa come servizio
            try:
                from .servizio import MemoriaRemota
                self.m = MemoriaRemota()
            except OSError as e:
                self.stampa(f"   (memoria non disponibile: {e})")
        except Exception as e:      # manca il modello o il database non si apre: si va senza memoria
            self.stampa(f"   (memoria non disponibile: {e})")

    @property
    def ok(self):
        return self.m is not None

    @property
    def episodio(self):
        """Un episodio aperto, o None se la conversazione è chiusa (per chi chiede solo se ce n'è uno)."""
        return next(iter(self.aperti.values()))[0] if self.aperti else None

    def battuta(self, chi, testo, spazio, persona, certezza, canale="app", lingua="it"):
        if not self.ok or not testo.strip():
            return
        with self.lock:
            if spazio not in self.aperti:
                e = self.m.inizia_episodio(spazio, canale, None, [
                    {"nome": persona.capitalize(), "certezza": certezza},
                    {"nome": "Janice", "tipo": "janice", "certezza": "certo"}])
                self.aperti[spazio] = (e, persona)
            self.m.battuta(self.aperti[spazio][0], chi, testo, lingua)

    def chiudi(self, aspetta=False):
        """Fine della conversazione: chiude l'episodio e ne estrae i fatti in un filo a parte."""
        modelli.conversazione(False)
        with self.lock:
            self._chiudi()
        if aspetta:
            for f, _ in self.fili:
                f.join(timeout=90)
            # Lettura non finita in tempo: senza questo le ultime parti della conversazione non diventerebbero mai
            # ricordi (e niente riassunto). La rilettura notturna già approvata la riprende da dove serve.
            for f, e in self.fili:
                if f.is_alive():
                    self._in_coda(e, "lettura non finita alla chiusura di Janice")
            if hasattr(self.m, "chiudi"):
                self.m.chiudi()

    def _chiudi(self):
        aperti, self.aperti = self.aperti, {}
        for sp, (e, chi) in aperti.items():
            self.m.chiudi_episodio(e)
            f = threading.Thread(target=self._estrai, args=(e, sp, chi), daemon=True, name=f"estrai-{e}")
            self.fili.append((f, e))
            f.start()

    def _in_coda(self, episodio, motivo):
        try:
            self.m.metti_in_coda(episodio, motivo)
            self.stampa(f"   [memoria] la conversazione la finisco di leggere stanotte ({motivo})")
        except Exception as x:        # la coda è un di più: se non riesce, lo si dice e basta
            self.stampa(f"   (memoria: conversazione non messa da parte, {x})")

    def _da_migliorare(self, episodio, spazio, persona):
        for v in [v for v in S.da_migliorare if v["spazio"] == spazio]:
            S.da_migliorare.remove(v)
            self.m.testimonianza(spazio, persona.capitalize(), f"[da migliorare, {v['tipo']}] {v['testo']}", episodio, "Janice")
            self.stampa(f"   [memoria] da migliorare: {v['testo']}")

    def _estrai(self, episodio, spazio, persona):
        try:
            self._da_migliorare(episodio, spazio, persona)
            n = self.estrai(episodio, spazio, persona)
        except (OSError, ValueError, KeyError, AttributeError) as e:
            self.stampa(f"   (memoria: fatti non estratti, {e})")
            if isinstance(e, OSError):    # il modello non ha risposto: si riprova di notte
                self._in_coda(episodio, "il modello non ha risposto a fine conversazione")
            return
        if n is None:
            return
        try:
            scoperte = self.m.parole_scoperte(episodio)
            if scoperte >= self.soglia_scoperte():
                self.m.metti_in_coda(episodio, f"{scoperte} parole non finite nei ricordi")
                self.stampa(f"   [memoria] conversazione lunga: la rileggo stanotte ({scoperte} parole rimaste fuori)")
        except Exception as e:        # il controllo è un di più: senza, l'episodio resta com'è
            self.stampa(f"   (memoria: controllo del System One non riuscito, {e})")

    @staticmethod
    def soglia_scoperte():
        from ..modelli.sistema_uno import PAROLE_SCOPERTE
        return PAROLE_SCOPERTE

    def estrai(self, episodio, spazio, persona, rilettura=False):
        """Fatti e riassunto di un episodio. Restituisce quanti fatti nuovi ha scritto (None se non c'era da leggere).
        Solleva OSError se il modello non risponde."""
        battute = self.m.leggi_episodio(episodio)
        if not any(b["chi"].lower() != "janice" for b in battute):
            return None
        capacita = "rileggi_ricordi" if rilettura and "rileggi_ricordi" in modelli.configurazione().get("capacita", {}) \
            else "estrai_ricordi"
        chi = persona.capitalize()
        contesto = modelli.contesto(capacita)
        # Spazio per la conversazione: il contesto meno istruzioni, fatti già noti e risposta. Di notte pezzi più piccoli.
        libero = contesto - _token(len(ESTRAI) + len(RILEGGI) + 16 * 90) - 1100
        caratteri = max(1500, int(libero * CARATTERI_PER_TOKEN * (0.6 if rilettura else 1.0)))
        pezzi = pezzi_conversazione(battute, caratteri)
        gia = {f["testo"].strip().lower() for f in self.m.fatti_episodio(episodio)}
        scritti, riassunti, delicati = [], [], False
        for i, pezzo in enumerate(pezzi):
            testo = "\n".join(f"{b['chi']}: {b['testo']}" for b in pezzo)
            dette = " ".join(b["testo"] for b in pezzo if b["chi"].lower() != "janice")
            vecchi = self.m.cerca(dette, [spazio], 8) if dette.strip() else []
            # anche i fatti appena scritti da questo episodio, così il pezzo dopo non li ripete
            propri = [f for f in self.m.fatti_episodio(episodio) if f["id"] not in {v["id"] for v in vecchi}][-8:]
            noti = "\n".join(f"[{t['id']}] {t['testo']}" for t in vecchi + propri) or "(nessuno)"
            quale = "la conversazione" if len(pezzi) == 1 else f"la parte {i + 1} di {len(pezzi)} di una conversazione"
            istruzioni = ESTRAI.format(chi=chi, pezzo=quale, chi_vive=casa.chi_vive_in_casa()) + (RILEGGI if rilettura else "")
            risposta = modelli.testo(capacita, [
                {"role": "system", "content": istruzioni},
                {"role": "user", "content": f"Fatti già ricordati:\n{noti}\n\nConversazione:\n{testo}"}],
                temperatura=0.1)
            fatti, riassunto = leggi_risposta(risposta)
            if riassunto:
                riassunti.append(riassunto)
            validi = {t["id"] for t in vecchi + propri} - {p["id"] for p in propri}     # solo numeri mostrati
            delicati = delicati or any(d for _, d, _ in fatti)
            noti_testi = [v["testo"] for v in vecchi + propri]
            for t, delicato, s in fatti:
                if t.lower() in gia or any(quasi_uguali(t, x) for x in noti_testi):
                    continue
                gia.add(t.lower())
                noti_testi.append(t)
                nuovo = self.m.testimonianza(spazio, chi, t, episodio, None, delicato=delicato)
                if s in validi:
                    self.m.supera(s, nuovo)
                    t += f"  (supera il [{s}])"
                scritti.append(("· (delicato) " if delicato else "· ") + t)
        if riassunti:
            r = riassunti[0] if len(riassunti) == 1 and not delicati else modelli.testo(capacita, [
                {"role": "system", "content": UNISCI.format(chi=chi, delicati=DELICATI.format(chi=chi))},
                {"role": "user", "content": "\n\n".join(f"Parte {i + 1}: {x}" for i, x in enumerate(riassunti))}],
                temperatura=0.1).strip()
            if r:
                self.m.riassunto(episodio, r[:1500])
        if scritti and self.mostra:
            self.stampa("   [memoria] ricordo:\n      " + "\n      ".join(scritti))
        elif scritti:
            self.stampa(f"   [memoria] {len(scritti)} fatti nuovi" + (" e il riassunto" if riassunti else ""))
        return len(scritti)

    def contesto(self, testo, spazio, quante=None, occupato=0) -> list[str]:
        """Ricordi da dare a Janice prima di rispondere. Quanti: secondo lo spazio libero nel contesto del modello che
        conversa (capacita.json), meno `occupato` caratteri (personalità, istruzioni, conversazione in corso). Prima
        il riassunto dell'ultima conversazione e di quelle più vicine, poi i fatti più vicini. Le cose delicate
        entrano solo se chi parla le nomina."""
        if not self.ok:
            return []
        spazi = [spazio] if spazio == "ospiti" else [spazio, "comune"]
        try:
            libero = modelli.contesto("conversa") - _token(occupato) - RISERVA_RISPOSTA
            budget = max(300, int(libero * 0.5)) * CARATTERI_PER_TOKEN     # metà dello spazio libero ai ricordi
            fuori = tuple(e for e, _ in self.aperti.values())
            righe, usati = [], 0
            episodi = self.m.ultimi_episodi(spazi, 1, fuori)
            visti = {e["id"] for e in episodi}
            episodi += [e for e in self.m.cerca_episodi(testo, spazi, 2, fuori) if e["id"] not in visti]
            for k, e in enumerate(episodi):
                quando = e["inizio"][8:10] + "/" + e["inizio"][5:7]
                r = f"Conversazione del {quando}{' (l’ultima)' if k == 0 else ''}: {e['riassunto']}"
                if usati + len(r) > budget * 0.4:
                    break
                righe.append(r)
                usati += len(r)
            n = quante or MAX_RICORDI
            fatti = [t for t in self.m.cerca(testo, spazi, n + 10)
                     if (not t.get("delicato") or t.get("richiamato")) and not t["testo"].startswith("[da migliorare")]
            presi = 0
            for t in fatti:
                if presi >= n or (presi >= MIN_RICORDI and usati + len(t["testo"]) + 4 > budget):
                    break
                righe.append(t["testo"])
                usati += len(t["testo"]) + 4
                presi += 1
            return righe
        except Exception:
            return []
