# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 3 · Orchestratore. Riceve una Richiesta e restituisce le frasi da dire, nell'ordine.

Una sola richiesta al modello (capacità «conversa_con_strumenti», modo C delle prove del 12/12/2026):
il modello chiama strumenti oppure risponde in streaming. Le azioni non si eseguono qui: diventano
Proposte d'azione per il blocco 7, che decide e tiene i registri. Le frasi sulle azioni le scrive il programma.
"""
from __future__ import annotations

import datetime
import itertools
import json

from .. import casa, modelli
from ..modelli import gpu
from .. import strumenti as S
from ..azioni import Azioni
from ..messaggi import CanaliEventi, PropostaAzione, Richiesta
from .frasi import domanda_di_conferma, e_no, e_si, frase_esito, frase_rifiuto, frasi_da, vanta

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]

DECIDI = """Adesso ti parla {chi}; {chi_vive}
Leggi tutta la conversazione e capisci cosa vuole con l'ultima frase, anche se è il seguito o la correzione di una precedente.
Se vuole un'azione che uno strumento sa fare, chiama lo strumento. Se chiede più cose, chiama uno strumento per ciascuna; per quelle che non sai fare usa non_so_fare. Domande (anche che ora o che giorno è), saluti e consigli non sono azioni: niente strumenti.
Se racconta, chiacchiera o chiede un'idea, non chiamare strumenti: avere degli ingredienti in casa non vuol dire metterli nella lista della spesa.
Se critica il tuo comportamento o ti chiede di imparare qualcosa di nuovo, chiama annota_per_migliorare.
Se non si capisce cosa fare, non chiamare strumenti."""


class Conversazione:
    def __init__(self, canali: CanaliEventi, stampa=print):
        self.storia: list[dict] = []
        self.ricordi: list[str] = []
        self.attesa: list[PropostaAzione] = []
        self.attesa_di: str | None = None         # lo spazio di chi ha chiesto le azioni in attesa: solo lui le conferma
        self._r: Richiesta | None = None          # la richiesta a cui si sta rispondendo (per la vista della storia)
        self.canali = canali
        self.azioni = Azioni(canali)
        self.stampa = stampa
        self.generazione = 0                      # cambia quando si torna indietro: le risposte vecchie non scrivono più

    def nuova(self):
        self.storia.clear()
        self.attesa.clear()
        self.attesa_di = None
        self.generazione += 1

    def copia(self):
        return len(self.storia), list(self.attesa), self.attesa_di

    def ripristina(self, copia):
        """Torna a prima dell'ultima richiesta (alla voce: era solo una pausa a metà frase)."""
        n, attesa, self.attesa_di = copia
        self.generazione += 1
        del self.storia[n:]
        self.attesa[:] = attesa

    def rispondi(self, r: Richiesta, annullata=lambda: False):
        en = r.lingua == "en"
        modelli.conversazione(True)
        chi = r.persona.capitalize() if r.persona != "ospite" else "un ospite"
        self.storia.append({"role": "user", "content": r.testo, "_chi": r.persona.capitalize() if r.persona != "ospite" else "Ospite", "_spazio": r.spazio})
        self._r = r
        sua = self.attesa_di == r.spazio      # in una conversazione a più voci, conferma solo chi ha chiesto
        fisse, domande, esiti, usati = [], [], [], []
        pronta = None

        if self.attesa and sua and e_si(r.testo):
            for p in self.attesa:
                esito = self.azioni.conferma(p, r.persona)
                usati.append(p.azione)
                f = frase_esito(p.azione, p.parametri, esito, en)
                (fisse.append(f) if f else esiti.append(esito))
                self._nella_storia(p.azione, p.parametri, esito, p.spazio)
            self.attesa.clear()
            chiamate = []
        elif self.attesa and sua and e_no(r.testo):
            for p in self.attesa:
                self.azioni.rifiuta(p, r.persona)
            self.attesa.clear()
            chiamate = []
            fisse.append("Okay, I'll leave it." if en else "Va bene, lascio stare.")
        else:
            if sua:
                self.attesa.clear()    # chi aveva chiesto è passato ad altro; se parla un altro, le sue restano in attesa
            chiamate, pronta = self._una_richiesta(r, chi)

        for c in chiamate:
            nome, a = c["name"], c.get("arguments") or {}
            s = S.STRUMENTI.get(nome)
            if not s:
                continue
            spazio = s.spazio_per(r.spazio)
            if s.azione:
                manca = s.manca(a, en) if s.manca else None      # manca un parametro: si chiede (lo sa lo strumento)
                if manca:
                    domande.append(manca)
                    self._nella_storia(nome, a, f"NON eseguito: manca un dato, chiesto ({manca})", spazio)
                    continue
                p = PropostaAzione(azione=nome, parametri=a, spazio=spazio, provenienza=f"richiesta:{r.id}",
                                   livello_richiesto="propone", motivo=f"{chi} l'ha chiesto")
                esito = self.azioni.ricevi(p, r.certezza)
                if esito == "da_confermare":
                    if self.attesa_di != r.spazio:
                        self.attesa.clear()
                    self.attesa.append(p)
                    self.attesa_di = r.spazio
                    domande.append(domanda_di_conferma(p, en))
                    esito = "In attesa di conferma"
                elif esito.startswith("rifiutata"):
                    fisse.append(frase_rifiuto(esito, en))
                else:
                    f = frase_esito(nome, a, esito, en)
                    (fisse.append(f) if f else esiti.append(esito))
            else:
                esito, evento = s.esegui(a, spazio, f"richiesta:{r.id}")
                if evento:
                    self.canali.pubblica(evento)
                usati.append(nome)
                f = frase_esito(nome, a, esito, en)
                (fisse.append(f) if f else esiti.append(esito))
            self._nella_storia(nome, a, esito, spazio)

        gen = self.generazione
        detto = list(fisse)
        yield from fisse
        if esiti or pronta is not None or (not chiamate and not fisse):
            for f in self._parla(r, chi, esiti, usati, pronta):
                if annullata():
                    break
                detto.append(f)
                yield f
        if not annullata():
            detto += domande
            yield from domande
        if gen == self.generazione:
            self.storia.append({"role": "assistant", "content": " ".join(detto) + (" [interrotta]" if annullata() else "")})

    def _nella_storia(self, nome, a, esito, spazio):
        # resta nella storia, così il modello continua a usare gli strumenti invece di imitarli
        self.storia += [{"role": "assistant", "content": "", "_spazio": spazio,
                         "tool_calls": [{"function": {"name": nome, "arguments": a}}]},
                        {"role": "tool", "tool_name": nome, "content": esito, "_spazio": spazio}]

    def voci(self) -> set[str]:
        """Chi ha parlato in questa conversazione."""
        return {m["_chi"] for m in self.storia if "_chi" in m}

    def _storia(self) -> list[dict]:
        """La storia come la vede il modello mentre risponde a chi parla adesso (conversazione a più voci):
        * con più di una voce, ogni frase è preceduta dal nome di chi l'ha detta;
        * gli strumenti usati nello spazio personale di un altro (esiti mai letti ad alta voce) non si vedono.
          Ciò che Janice ha detto ad alta voce resta: chi è nella stanza l'ha sentito."""
        spazio = self._r.spazio if self._r else None
        piu_voci = len(self.voci()) > 1
        out = []
        for m in self.storia:
            sp = m.get("_spazio")
            if (m["role"] == "tool" or m.get("tool_calls")) and sp in casa.PERSONE and sp != spazio:
                continue
            v = {k: x for k, x in m.items() if not k.startswith("_")}
            if piu_voci and m["role"] == "user":
                v["content"] = f"[{m['_chi']}] {v['content']}"
            out.append(v)
        return out

    def _una_richiesta(self, r, chi):
        """(chiamate, pezzi): se il modello chiama strumenti, le chiamate; se risponde a parole, i pezzi già partiti."""
        sistema = self._istruzioni(r, chi, []) + "\n\n" + DECIDI.format(chi=chi, chi_vive=casa.chi_vive_in_casa())
        pezzi = modelli.chiedi("conversa_con_strumenti", [{"role": "system", "content": sistema}] + self._storia(),
                               strumenti=S.per_il_modello(), temperatura=0.2, trattieni=12)
        with gpu.turno:                       # in fila con la trascrizione, solo fino al primo pezzo
            primo = next(pezzi, None)
        for p in itertools.chain([primo] if primo else [], pezzi):
            if p["tipo"] == "strumenti":
                pezzi.close()
                return p["chiamate"], None
            if p["tipo"] in ("errore", "ceduto"):
                pezzi.close()
                raise OSError(p.get("errore", "ceduto"))
            if p["tipo"] == "testo":
                def resto(primo=p["testo"]):
                    try:
                        yield primo
                        for q in pezzi:
                            if q["tipo"] == "testo":
                                yield q["testo"]
                            elif q["tipo"] == "errore":
                                raise OSError(q["errore"])
                    finally:
                        pezzi.close()
                return [], resto()
        return [], None

    def _istruzioni(self, r, chi, esiti):
        ora = datetime.datetime.now()
        ist = casa.personalita()
        if len(self.voci()) > 1:
            ist += ("\nIn questa conversazione parlano più persone: ogni loro frase è preceduta dal nome tra parentesi "
                    "quadre. Rispondi a chi parla adesso, chiamandolo per nome quando serve a capire a chi ti rivolgi.")
        ist += f"\nAdesso parla {chi}, per iscritto. Oggi è {GIORNI[ora.weekday()]} {ora:%d/%m/%Y}, ore {ora:%H:%M}."
        ist += ("\nCiò che ti raccontano lo ricordi da sola, a fine conversazione: non serve fare nulla. "
                "Se ti dice qualcosa da ricordare, rispondi «me lo ricordo» o simili, non dire di aver salvato qualcosa.")
        if self.ricordi:
            ist += ("\nCose che ricordi da conversazioni passate (usale quando c'entrano, senza elencarle a caso; se ti chiede "
                    "cosa ricordi o cosa sai, raccontale con parole tue; se ciò che dice ora le contraddice, vale ciò che "
                    "dice ora):\n- " + "\n- ".join(self.ricordi))
        if esiti:
            ist += "\nHai appena usato uno strumento. Riferisci solo l'esito:\n" + "\n".join(esiti)
        else:
            ist += (f"\nQuello che racconta {chi} è vero e lo sa: non devi controllarlo. Non hai mani né occhi in casa. "
                    f"Se non è chiaro cosa vuole, chiedi. Sai fare: {S.SA_FARE}. Non sai ancora: {S.NON_SA_ANCORA}.")
        ist += "\nRispondi in " + ("inglese." if r.lingua == "en" else "italiano.")
        return ist

    def _parla(self, r, chi, esiti, usati, pronta):
        ist = self._istruzioni(r, chi, esiti)
        pezzi = pronta if pronta is not None and not esiti else self._testo(ist)
        try:
            for f in frasi_da(pezzi):
                if not usati and vanta(f):
                    # Dice di aver fatto qualcosa che non ha fatto: si rifà la risposta.
                    self.stampa(f"   [rifatta: diceva di aver fatto qualcosa] {f}")
                    pezzi.close()
                    testo = modelli.testo("conversa", [{"role": "system", "content": ist +
                                          "\nNon hai fatto né controllato nulla: rispondi partendo da quello che ti hanno detto."}] + self._storia())
                    if vanta(testo):
                        testo = "I haven't done anything yet." if r.lingua == "en" else "Non ho ancora fatto nulla. Cosa vuoi che faccia?"
                    yield from frasi_da([testo + " "])
                    return
                yield f
        finally:
            if hasattr(pezzi, "close"):
                pezzi.close()

    def _testo(self, ist):
        pezzi = modelli.chiedi("conversa", [{"role": "system", "content": ist}] + self._storia(), temperatura=0.4)
        try:
            with gpu.turno:
                primo = next(pezzi, None)
            for p in itertools.chain([primo] if primo else [], pezzi):
                if p["tipo"] == "testo":
                    yield p["testo"]
                elif p["tipo"] in ("errore", "ceduto"):
                    raise OSError(p.get("errore", "ceduto"))
        finally:
            pezzi.close()
