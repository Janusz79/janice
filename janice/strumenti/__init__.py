# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Blocco 6 · Strumenti. Solo strumenti veri: ciò che fanno resta salvato nella cartella di casa.

Ogni strumento si descrive da sé, del tutto (architettura unica): nome, descrizione,
parametri, rischio, spazio, cosa dice di saper fare, la domanda di conferma, la frase d'esito e la domanda quando manca
un parametro. Aggiungere uno strumento vuol dire aggiungere una voce a STRUMENTI, qui: l'orchestratore non va toccato. Quelli che cambiano
qualcosa sono «azioni»: non si eseguono da qui, ma passano dal blocco 7 (janice.azioni) con una Proposta
d'azione. Quando uno strumento cambia qualcosa pubblica un Evento sul canale del suo spazio, con la causa.

Le luci e la posta delle prove qui non ci sono: non sono collegate a nulla di vero.
Gli strumenti che leggono fuori casa (enciclopedia, meteo) sono in fuori.py ed escono solo dal blocco 8.
Il calendario Google (sola lettura, dalla copia in casa) è in calendario.py; il token lo tiene il blocco 8.
"""
from __future__ import annotations

import datetime
import json
import os
import threading
from dataclasses import dataclass
from typing import Callable

from .. import casa
from ..messaggi import Evento
from . import quando as _quando

_lock = threading.Lock()


@dataclass
class Strumento:
    nome: str
    descrizione: str
    parametri: dict             # proprietà JSON Schema, tutte obbligatorie
    rischio: str                # nessuno, basso, medio, alto
    spazio: str                 # "comune", "chi_parla" oppure "fuori" (comune, ma gli ospiti e gli spazi non ancora attivi restano nei loro)
    azione: bool                # True se cambia qualcosa: passa dal blocco 7
    esegui: Callable[[dict, str, str | None], tuple[str, Evento | None]]   # (parametri, spazio, causa)
    sa_fare: str | None = None                                  # come entra in «Sai fare: ...»; None = non si elenca
    conferma: Callable[[dict, bool], str] | None = None         # (parametri, inglese) -> domanda di conferma
    esito: Callable[[dict, str, bool], str | None] | None = None   # (parametri, esito, inglese) -> frase, o None: la dice il modello
    manca: Callable[[dict, bool], str | None] | None = None     # (parametri, inglese) -> domanda se manca qualcosa, o None
    # Dati personali: se la voce di chi chiede è riconosciuta con certezza si
    # procede; se no Janice chiede al proprietario dei dati (dati_di) di confermare che è lui, e il «sì» vale solo se
    # viene da lui riconosciuto con certezza. Vale qualunque livello dica livelli.json.
    conferma_identita: bool = False
    dati_di: str | None = None
    solo_spazi: tuple | None = None    # gli spazi in cui lo strumento può agire (None = tutti)

    def per_il_modello(self) -> dict:
        return {"type": "function", "function": {
            "name": self.nome, "description": self.descrizione,
            "parameters": {"type": "object", "properties": self.parametri, "required": list(self.parametri)}}}

    def spazio_per(self, spazio_di_chi_parla: str) -> str:
        if self.conferma_identita and spazio_di_chi_parla not in casa.PERSONE and self.dati_di:
            return self.dati_di          # voce non riconosciuta: i dati restano del proprietario, che deve confermare
        if self.spazio == "chi_parla" or self.spazio == "fuori" and spazio_di_chi_parla not in casa.ATTIVE:
            return spazio_di_chi_parla
        return "comune"


def _ev(spazio, tipo, fatto, causa):
    return Evento(spazio=spazio, tipo_evento=tipo, fatto=fatto, prodotto_da="strumenti", causa=causa)


# ---------------------------------------------------------------- dati salvati

def _leggi(nome, predefinito):
    p = casa.dati(nome)
    if not os.path.exists(p):
        return predefinito
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def _scrivi(nome, valore):
    p = casa.dati(nome)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(valore, f, ensure_ascii=False, indent=1)
    os.replace(p + ".tmp", p)


def spesa() -> list[str]:
    return _leggi("spesa.json", [])


def promemoria(spazio: str) -> list[dict]:
    return _leggi(f"promemoria-{spazio}.json", [])


# Critiche a Janice e richieste di imparare: in attesa di finire nella memoria come testimonianze su Janice,
# a fine conversazione. Materiale per il System 3 (02-architettura.md, blocco 4, nota «tre sistemi»).
da_migliorare: list[dict] = []


# ---------------------------------------------------------------- esecuzione

def _aggiungi(a, spazio, causa):
    nuovi = [p.strip() for p in a.get("prodotti") or [] if p.strip()]
    with _lock:
        lista = spesa()
        lista += [p for p in nuovi if p.lower() not in (x.lower() for x in lista)]
        _scrivi("spesa.json", lista)
    return f"Lista aggiornata: {', '.join(lista)}", _ev(spazio, "spesa.aggiornata", {"aggiunti": nuovi, "lista": lista}, causa)


def _togli(a, spazio, causa):
    via = [p.strip().lower() for p in a.get("prodotti") or []]
    with _lock:
        lista = [] if "tutto" in via else [x for x in spesa() if not any(v and (v in x.lower() or x.lower() in v) for v in via)]
        _scrivi("spesa.json", lista)
    return f"Lista aggiornata: {', '.join(lista)}", _ev(spazio, "spesa.aggiornata", {"tolti": via, "lista": lista}, causa)


def _promemoria(a, spazio, causa):
    voce = {"cosa": a.get("cosa", ""), "quando": a.get("quando", ""),
            "creato": datetime.datetime.now().astimezone().isoformat(timespec="seconds")}
    with _lock:
        _scrivi(f"promemoria-{spazio}.json", promemoria(spazio) + [voce])
    return f"Promemoria salvato: {voce['cosa']}, {voce['quando']}", _ev(spazio, "promemoria.creato", voce, causa)


def _leggi_spesa(a, spazio, causa):
    lista = spesa()
    return (f"Nella lista: {', '.join(lista)}" if lista else "La lista della spesa è vuota"), None


def _non_so(a, spazio, causa):
    # Ogni cosa che Janice non sa fare è anche una richiesta implicita di imparare a farla.
    voce = {"tipo": "richiesta_implicita", "testo": f"Le hanno chiesto di {a.get('azione')}, che non sa ancora fare", "spazio": spazio}
    da_migliorare.append(voce)
    return f"NON fatto: {a.get('azione')}", _ev(spazio, "janice.da_migliorare", voce, causa)


def _annota(a, spazio, causa):
    voce = {"tipo": a.get("tipo", "critica"), "testo": a.get("testo", ""), "spazio": spazio}
    da_migliorare.append(voce)
    return "Annotato tra le cose da migliorare", _ev(spazio, "janice.da_migliorare", voce, causa)


# ---------------------------------------------------------------- frasi scritte dal programma (dicono sempre il vero)

def _elenco(a):
    return ", ".join(a.get("prodotti") or [])


def _esito_spesa(a, esito, en):
    if esito.startswith("Errore"):
        return None
    lista = ", ".join(spesa())
    return (f"Done. On the list: {lista}." if lista else "Done. The list is empty.") if en else \
        (f"Fatto. In lista: {lista}." if lista else "Fatto. La lista è vuota.")


def _esito_leggi_spesa(a, esito, en):
    lista = ", ".join(spesa())
    return f"On the list: {lista}." if en and lista else "The list is empty." if en else \
        f"Nella lista c'è: {lista}." if lista else "La lista della spesa è vuota."


def _esito_fuori(a, esito, en):
    if esito.startswith("Meteo: "):
        t = esito[7:].replace("%", " per cento").replace("Fonte: Open-Meteo.", "Lo dice Open-Meteo." if not en else "Source: Open-Meteo.")
        return t[:1].upper() + t[1:]
    if esito.startswith("NON fatto: "):
        return ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "."
    return None


def _manca_luogo(a, en):
    if not a.get("luogo") or a.get("luogo") == "non_detto":
        return "For which place?" if en else "Per quale città?"
    return None


# Di chi sono i dati Google quando la voce non è riconosciuta: la prima persona con Google in persone.json.
_PROPRIETARIO_GOOGLE = casa.GOOGLE[0] if casa.GOOGLE else None
_NOME_GOOGLE = casa.nome(_PROPRIETARIO_GOOGLE) if _PROPRIETARIO_GOOGLE else ""

STRUMENTI = {s.nome: s for s in [
    Strumento("aggiungi_spesa", "Aggiunge prodotti alla lista della spesa di casa", {
        "prodotti": {"type": "array", "items": {"type": "string"},
                     "description": 'un elemento per prodotto, con la quantità detta, per esempio "due cipolle"'}},
        rischio="basso", spazio="comune", azione=True, esegui=_aggiungi,
        sa_fare="lista della spesa (aggiungere, togliere, leggere)",
        conferma=lambda a, en: f"Shall I add {_elenco(a)}?" if en else f"Alla lista della spesa aggiungo: {_elenco(a)}. Confermi?",
        esito=_esito_spesa),
    Strumento("togli_spesa", "Toglie prodotti dalla lista della spesa di casa", {
        "prodotti": {"type": "array", "items": {"type": "string"}, "description": 'i prodotti da togliere, oppure ["tutto"]'}},
        rischio="basso", spazio="comune", azione=True, esegui=_togli,
        sa_fare="lista della spesa (aggiungere, togliere, leggere)",
        conferma=lambda a, en: f"Shall I remove {_elenco(a)}?" if en else f"Dalla lista della spesa tolgo: {_elenco(a)}. Confermi?",
        esito=_esito_spesa),
    Strumento("leggi_spesa", "Dice cosa c'è nella lista della spesa", {},
              rischio="nessuno", spazio="comune", azione=False, esegui=_leggi_spesa,
              sa_fare="lista della spesa (aggiungere, togliere, leggere)", esito=_esito_leggi_spesa),
    Strumento("imposta_promemoria", "Salva un promemoria per chi parla, con giorno e ora", {
        "cosa": {"type": "string", "description": "di cosa ricordarsi, breve"},
        "quando": {"type": "string", "description": "giorno e ora come li ha detti la persona, per esempio 'domani alle 8'"}},
        rischio="basso", spazio="chi_parla", azione=True, esegui=_promemoria, sa_fare="promemoria",
        conferma=lambda a, en: (f"Shall I set a reminder: {a.get('cosa')}, {a.get('quando')}?" if en
                                else f"Ti metto un promemoria: {a.get('cosa')}, {a.get('quando')}. Confermi?"),
        # all'ora giusta arriva sul telefono (interfacce/scadenze.py)
        esito=lambda a, esito, en: _quando.esito_promemoria(a, en) if esito.startswith("Promemoria") else None),
    Strumento("non_so_fare", "Da chiamare per ogni azione richiesta che nessun altro strumento copre, per esempio luci, "
              "musica, posta, notizie o riscaldamento, anche insieme ad altri strumenti", {
        "azione": {"type": "string", "description": "l'azione all'infinito, breve, nella lingua di chi parla, per esempio: accendere il riscaldamento"}},
        rischio="nessuno", spazio="chi_parla", azione=False, esegui=_non_so,
        esito=lambda a, esito, en: (f"I can't {a['azione']} yet." if en else f"Non so ancora {a['azione']}.")
        if a.get("azione") else None),
    Strumento("annota_per_migliorare", "Da chiamare quando la persona critica il comportamento di Janice (parla troppo, "
              "sbaglia, è lenta, non capisce) o le chiede di imparare a fare qualcosa di nuovo («devi imparare a leggere le email»). "
              "Non cambia nulla subito: annota, e qualcuno valuterà come migliorare", {
        "tipo": {"type": "string", "enum": ["critica", "richiesta"]},
        "testo": {"type": "string", "description": "in terza persona, breve, cosa va migliorato o imparato, per esempio: "
                  "Janice risponde in modo troppo lungo; Janice deve imparare a leggere le email"}},
        rischio="nessuno", spazio="chi_parla", azione=False, esegui=_annota,
        esito=lambda a, esito, en: ("Noted. I'll put it among the things to improve." if en else "Me lo segno tra le cose da migliorare.")
        if esito.startswith("Annotato") else None),
    Strumento("cerca_enciclopedia", "Cerca su Wikipedia, per domande generali su persone famose, luoghi, storia, scienza, "
              "definizioni. Non per fatti di casa né su persone che la famiglia conosce", {
        "domanda": {"type": "string", "description": "cosa cercare, breve, come titolo di una voce: per esempio Leonardo da Vinci"},
        "lingua": {"type": "string", "enum": ["it", "en"]}},
        rischio="basso", spazio="fuori", azione=True, esegui=lambda a, s, c: _fuori().cerca_enciclopedia(a, s, c),
        sa_fare="cercare su Wikipedia",
        conferma=lambda a, en: (f"Shall I look up \"{a.get('domanda')}\" on Wikipedia?" if en
                                else f"Cerco su Wikipedia «{a.get('domanda')}»?"),
        esito=_esito_fuori),
    Strumento("meteo", "Previsioni del tempo per un luogo, da oggi a sei giorni", {
        "luogo": {"type": "string", "description": "la città detta dalla persona; non_detto se non l'ha detta"},
        "giorno": {"type": "string", "description": "oggi, domani, dopodomani o un giorno della settimana"}},
        rischio="basso", spazio="fuori", azione=True, esegui=lambda a, s, c: _fuori().meteo(a, s, c), sa_fare="meteo",
        conferma=lambda a, en: _manca_luogo(a, en) or (f"Shall I check the weather for {a.get('luogo')}, {a.get('giorno')}?" if en
                                                        else f"Guardo il meteo di {a.get('luogo')}, {a.get('giorno') or 'oggi'}?"),
        esito=_esito_fuori, manca=_manca_luogo),
    Strumento("leggi_calendario", "Dice gli impegni nel calendario Google di chi parla, per un giorno o per qualche giorno "
              "di seguito. Sola lettura: non crea né sposta eventi", {
        "giorno": {"type": "string", "description": "il primo giorno: oggi, domani, dopodomani, un giorno della settimana o una data come 20 dicembre"},
        "giorni": {"type": "integer", "description": "quanti giorni di seguito guardare, da 1 a 14; 1 se la persona chiede di un giorno solo"}},
        rischio="basso", spazio="chi_parla", azione=True, conferma_identita=True, dati_di=_PROPRIETARIO_GOOGLE,
        esegui=lambda a, s, c: _calendario().leggi_calendario(a, s, c),
        conferma=lambda a, en: (f"I didn't recognise your voice. {_NOME_GOOGLE}, confirm it's you: shall I check your calendar for "
                                f"{a.get('giorno') or 'today'}?" if en else f"Non ho riconosciuto bene la voce. {_NOME_GOOGLE}, "
                                f"confermami che sei tu: guardo il tuo calendario di {a.get('giorno') or 'oggi'}?"),
        sa_fare="leggere il calendario (se è collegato)", esito=lambda a, esito, en: (
            ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "." if esito.startswith("NON fatto: ") else None)),
    Strumento("crea_evento", "Mette un appuntamento nel calendario Google di chi parla, quando lo chiede "
              "(«mettimi in calendario...», «prendi un appuntamento...»)", {
        "titolo": {"type": "string", "description": "cosa scrivere nell'appuntamento, breve; non_detto se non l'ha detto"},
        "giorno": {"type": "string", "description": "oggi, domani, un giorno della settimana o una data come 20 dicembre; non_detto se manca"},
        "ora": {"type": "string", "description": "l'ora come HH:MM, oppure «tutto il giorno»; non_detto se manca"},
        "durata_minuti": {"type": "integer", "description": "quanto dura, in minuti; 60 se non l'ha detto"},
        "calendario": {"type": "string", "description": "personale, Lavoro, Band, Family...; personale se non l'ha detto"},
        "luogo": {"type": "string", "description": "dove, se l'ha detto; non_detto altrimenti"}},
        rischio="medio", spazio="chi_parla", azione=True, solo_spazi=casa.GOOGLE,    # Google: solo chi l'ha in persone.json
        esegui=lambda a, s, c: _calendario().crea_evento(a, s, c),
        sa_fare="mettere appuntamenti nel calendario",
        manca=lambda a, en: _calendario().manca_per_evento(a, en),
        conferma=lambda a, en: (f"Shall I add {_calendario().descrivi_evento(a, en)}?" if en
                                else f"Metto in calendario {_calendario().descrivi_evento(a, en)}. Confermi?"),
        esito=lambda a, esito, en: ("Done, it's in the calendar." if en else "Fatto, è in calendario.")
        if esito.startswith("Evento creato") else ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "."
        if esito.startswith("NON fatto: ") else None),
]}


def _calendario():
    from . import calendario
    return calendario


def _fuori():
    from . import fuori
    return fuori

SA_FARE = ", ".join(dict.fromkeys(s.sa_fare for s in STRUMENTI.values() if s.sa_fare))   # dal registro
# Ciò che non c'è nel registro non si può ricavare: si scrive qui, e si toglie quando lo strumento arriva.
NON_SA_ANCORA = "luci, posta, musica, notizie, cercare su internet oltre a Wikipedia"


def per_il_modello() -> list[dict]:
    return [s.per_il_modello() for s in STRUMENTI.values()]
