# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 7 · Azioni e autonomia. L'unico blocco che comanda gli strumenti che cambiano qualcosa.

Regole (principi e decisione del 10/12/2026; contratto dei messaggi 1.0 del 12/12/2026):
  * ogni azione parte dal livello «propone»; il livello lo decidono gli utenti (livelli.json nella casa);
  * se una proposta chiede un livello più alto di quello deciso, vale quello deciso, e si scrive nel registro;
  * con identità non certa (incerto, sconosciuto, e per ora non_verificata) niente azioni negli spazi personali;
  * ogni proposta, conferma, rifiuto ed esecuzione va nel registro dello spazio: registri/<spazio>/azioni.jsonl;
  * gli strumenti che toccano dati personali (conferma_identita): se la voce è riconosciuta con certezza si procede;
    se no si chiede al proprietario dei dati di confermare che è lui, e vale solo il suo «sì» riconosciuto con certezza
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


class Azioni:
    def __init__(self, canali: CanaliEventi):
        self.canali = canali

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

    def ricevi(self, p: PropostaAzione, certezza: str) -> str:
        """Una proposta arriva dall'orchestratore. Restituisce «rifiutata», «da_confermare» o l'esito dell'esecuzione."""
        motivo = self.ammessa(p, certezza)
        if motivo:
            registra(p.spazio, "rifiutata", proposta=p.id, azione=p.azione, motivo=motivo)
            return "rifiutata: " + motivo
        deciso = livello_deciso(p.azione)
        if ORDINE.index(p.livello_richiesto) > ORDINE.index(deciso):
            registra(p.spazio, "livello_abbassato", proposta=p.id, chiesto=p.livello_richiesto, deciso=deciso)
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
        if S.STRUMENTI[p.azione].conferma_identita and certezza != "certo":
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
