# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 7 · Azioni e autonomia. L'unico blocco che comanda gli strumenti che cambiano qualcosa.

Regole (principi e decisione del 10/12/2026; contratto dei messaggi 1.0 del 12/12/2026):
  * ogni azione parte dal livello «propone»; il livello lo decidono gli utenti (livelli.json nella casa);
  * se una proposta chiede un livello più alto di quello deciso, vale quello deciso, e si scrive nel registro;
  * con identità non certa (incerto, sconosciuto, e per ora non_verificata) niente azioni negli spazi personali;
  * ogni proposta, conferma, rifiuto ed esecuzione va nel registro dello spazio: registri/<spazio>/azioni.jsonl;
  * gli strumenti che toccano dati personali (conferma_identita): se la voce è riconosciuta con certezza si procede;
    se no si chiede al proprietario dei dati di confermare che è lui, e vale solo il suo «sì» riconosciuto con certezza;
  * contenuti esterni (principio 9, chiarimento del 14/12/2026): un'azione con dati presi da un testo
    scritto da altri non si esegue da sola, si chiede il sì (solo da voce certa o app); se quel testo conteneva
    istruzioni per l'assistente resta a «propone» e non si esegue. Fanno eccezione le ricerche su fonti pubbliche
    già ad «agisce da sola» (Wikipedia, meteo) quando il testo non è sospetto: il blocco 8 le filtra comunque.
"""
from __future__ import annotations

import json

from .. import casa
from .. import strumenti as S
from ..messaggi import CanaliEventi, PropostaAzione, adesso

ORDINE = ("propone", "agisce_con_conferma", "agisce_da_sola")


def livello_deciso(azione: str) -> str:
    return casa.leggi_json("livelli.json", {}).get(azione, "propone")


def registra(spazio: str, cosa: str, **dati):
    with open(casa.registro(spazio, "azioni.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ora": adesso(), "cosa": cosa, **dati}, ensure_ascii=False) + "\n")


def _annota_per_app(p: PropostaAzione):
    """Le azioni che si approvano solo dall'app finiscono in un elenco nella casa (dati/proposte-<spazio>.jsonl)."""
    with open(casa.dati(f"proposte-{p.spazio}.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ora": adesso(), "proposta": p.id, "azione": p.azione, "parametri": p.parametri,
                            "motivo": p.motivo}, ensure_ascii=False) + "\n")
    try:                     # l'elenco delle proposte nell'app non c'è ancora: almeno una notifica
        from ..interfacce import notifiche
        notifiche.avvisa(p.spazio, f"Proposta in attesa ({p.azione}): l'app non ha ancora il pulsante per approvarla. "
                                   f"Dettagli: {json.dumps(p.parametri, ensure_ascii=False)[:200]}", tipo="proposta")
    except Exception:        # noqa: BLE001 — la notifica è un di più
        pass


class Azioni:
    def __init__(self, canali: CanaliEventi):
        self.canali = canali
        self._esterne: set[str] = set()      # proposte con dati da testi esterni: il sì vale solo da identità certa

    def ammessa(self, p: PropostaAzione, certezza: str) -> str | None:
        """None se si può proporre; altrimenti il motivo per cui no."""
        s = S.STRUMENTI.get(p.azione)
        if not s or not s.azione:
            return "strumento sconosciuto"
        if s.solo_spazi is not None and p.spazio not in s.solo_spazi:
            return ("identità non certa: questo si fa solo nel proprio spazio" if p.spazio == "ospiti"
                    else "strumento non disponibile in questo spazio")
        if s.conferma_identita:
            if p.spazio not in casa.PERSONE:
                return "identità non certa: i dati personali sono solo per chi è riconosciuto"
            return None                  # voce non certa: si chiede la conferma (ricevi)
        if p.spazio in casa.PERSONE and certezza != "certo":
            return "identità non certa: niente azioni negli spazi personali"
        return None

    def ricevi(self, p: PropostaAzione, certezza: str, esterna: dict | None = None) -> str:
        """Una proposta arriva dall'orchestratore. Restituisce «rifiutata», «da_confermare», «propone_esterna» o l'esito
        dell'esecuzione. esterna: da quali testi di altri vengono i parametri (esterno.nata_da_esterno), o None."""
        motivo = self.ammessa(p, certezza)
        if motivo:
            registra(p.spazio, "rifiutata", proposta=p.id, azione=p.azione, motivo=motivo)
            return "rifiutata: " + motivo
        deciso = livello_deciso(p.azione)
        s = S.STRUMENTI[p.azione]
        if s.livello_per:                 # il livello dipende dai parametri (per esempio da chi riceve una mail)
            massimo = s.livello_per(p.parametri)
            if massimo == "solo_app":
                registra(p.spazio, "solo_app", proposta=p.id, azione=p.azione, parametri=p.parametri)
                _annota_per_app(p)
                return "rifiutata: si approva solo dall'app; l'ho annotata"
            if ORDINE.index(massimo) < ORDINE.index(deciso):
                deciso = massimo
        if ORDINE.index(p.livello_richiesto) > ORDINE.index(deciso):
            registra(p.spazio, "livello_abbassato", proposta=p.id, chiesto=p.livello_richiesto, deciso=deciso)
        if esterna:
            registra(p.spazio, "nata_da_esterno", proposta=p.id, azione=p.azione, **esterna)
            if esterna.get("sospetto"):
                registra(p.spazio, "proposta", proposta=p.id, azione=p.azione, parametri=p.parametri,
                         livello="propone", provenienza=p.provenienza, motivo=p.motivo + "; testo esterno con istruzioni")
                return "propone_esterna"
            if not (deciso == "agisce_da_sola" and S.STRUMENTI[p.azione].spazio == "fuori"):
                registra(p.spazio, "proposta", proposta=p.id, azione=p.azione, parametri=p.parametri,
                         livello=deciso, provenienza=p.provenienza, motivo=p.motivo)
                self._esterne.add(p.id)
                return "da_confermare"
        registra(p.spazio, "proposta", proposta=p.id, azione=p.azione, parametri=p.parametri,
                 livello=deciso, provenienza=p.provenienza, motivo=p.motivo)
        if S.STRUMENTI[p.azione].conferma_identita:      # dati personali
            if certezza == "certo":
                return self.esegui(p, "voce riconosciuta con certezza")
            return "da_confermare"
        if deciso == "agisce_da_sola":
            return self.esegui(p, "livello agisce_da_sola")
        return "da_confermare"      # «propone» e «agisce_con_conferma»: per ora si chiede sempre il sì

    def conferma(self, p: PropostaAzione, chi: str, certezza: str = "certo") -> str:
        s = S.STRUMENTI[p.azione]
        if s.livello_per and s.livello_per(p.parametri) == "solo_app":
            registra(p.spazio, "rifiutata", proposta=p.id, azione=p.azione, motivo="si approva solo dall'app")
            return "rifiutata: si approva solo dall'app"
        if (S.STRUMENTI[p.azione].conferma_identita or p.id in self._esterne) and certezza != "certo":
            registra(p.spazio, "rifiutata", proposta=p.id, azione=p.azione, motivo="conferma da identità non certa")
            return "rifiutata: identità non certa"
        return self.esegui(p, f"confermata da {chi}")

    def rifiuta(self, p: PropostaAzione, chi: str):
        registra(p.spazio, "annullata", proposta=p.id, da=chi)

    def esegui(self, p: PropostaAzione, perche: str) -> str:
        try:
            esito, evento = S.STRUMENTI[p.azione].esegui(p.parametri, p.spazio, f"proposta:{p.id}")
        except (KeyError, TypeError, AttributeError, OSError) as e:
            esito, evento = f"Errore: {e}", None
        registra(p.spazio, "eseguita", proposta=p.id, azione=p.azione, perche=perche, esito=esito)
        if evento:
            self.canali.pubblica(evento)
        return esito
