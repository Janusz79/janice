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
import re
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
    # Strumenti che possono metterci un po' (escono di casa): la frase da dire se l'esito tarda, perché chi ha chiesto
    # non resti nel silenzio. None = si aspetta in silenzio.
    attesa: Callable[[dict, bool], str] | None = None
    # Strumenti che riportano testo scritto da altri (mail, inviti, pagine): la fonte. L'orchestratore mette quel testo
    # nella cornice fissa e il guardiano guarda se le azioni seguenti ne nascono (janice/esterno.py). None = niente.
    esterno: str | None = None
    # Il livello più alto ammesso per questi parametri (per esempio dipende da chi riceve una mail): «solo_app»,
    # «propone», «agisce_con_conferma» o «agisce_da_sola». Il blocco 7 tiene il più basso tra questo e livelli.json.
    livello_per: Callable[[dict], str] | None = None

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
        t = re.sub(r" Fonte: Open-Meteo[^.]*\.", " Fonte: Open-Meteo." if not en else " Source: Open-Meteo.", esito[7:])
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
              "definizioni. Trova il passaggio che risponde, anche in mezzo alla voce. Non per fatti di casa né su persone "
              "che la famiglia conosce", {
        "argomento": {"type": "string", "description": "di cosa si parla, come titolo di una voce: per esempio Leonardo da Vinci"},
        "domanda": {"type": "string", "description": "la domanda precisa, con parole sue: per esempio in che anno è morto Leonardo da Vinci"},
        "lingua": {"type": "string", "enum": ["it", "en"]}},
        rischio="basso", spazio="fuori", azione=True, esegui=lambda a, s, c: _fuori().cerca_enciclopedia(a, s, c),
        sa_fare="cercare su Wikipedia", esterno="wikipedia",
        attesa=lambda a, en: "Looking it up on Wikipedia." if en else "Cerco su Wikipedia.",
        conferma=lambda a, en: (f"Shall I look up \"{a.get('argomento') or a.get('domanda')}\" on Wikipedia?" if en
                                else f"Cerco su Wikipedia «{a.get('argomento') or a.get('domanda')}»?"),
        esito=_esito_fuori),
    Strumento("meteo", "Previsioni del tempo per un luogo, da oggi a sei giorni: cielo per fasce del giorno, temperature, "
              "a che ora piove e quanto, probabilità, vento; per oggi anche la pioggia delle prossime ore", {
        "luogo": {"type": "string", "description": "la città detta dalla persona; non_detto se non l'ha detta"},
        "giorno": {"type": "string", "description": "oggi, domani, dopodomani o un giorno della settimana"}},
        rischio="basso", spazio="fuori", azione=True, esegui=lambda a, s, c: _fuori().meteo(a, s, c), sa_fare="meteo",
        conferma=lambda a, en: _manca_luogo(a, en) or (f"Shall I check the weather for {a.get('luogo')}, {a.get('giorno')}?" if en
                                                        else f"Guardo il meteo di {a.get('luogo')}, {a.get('giorno') or 'oggi'}?"),
        esito=_esito_fuori, manca=_manca_luogo,
        attesa=lambda a, en: "Checking the forecast." if en else "Guardo le previsioni."),
    Strumento("leggi_calendario", "Dice gli impegni nel calendario Google di chi parla, per un giorno o per qualche giorno "
              "di seguito. Sola lettura: non crea né sposta eventi", {
        "giorno": {"type": "string", "description": "il primo giorno: oggi, domani, dopodomani, un giorno della settimana o una data come 20 dicembre"},
        "giorni": {"type": "integer", "description": "quanti giorni di seguito guardare, da 1 a 14; 1 se la persona chiede di un giorno solo"}},
        rischio="basso", spazio="chi_parla", azione=True, conferma_identita=True, dati_di=_PROPRIETARIO_GOOGLE,
        esegui=lambda a, s, c: _calendario().leggi_calendario(a, s, c),
        conferma=lambda a, en: (f"I didn't recognise your voice. {_NOME_GOOGLE}, confirm it's you: shall I check your calendar for "
                                f"{a.get('giorno') or 'today'}?" if en else f"Non ho riconosciuto bene la voce. {_NOME_GOOGLE}, "
                                f"confermami che sei tu: guardo il tuo calendario di {a.get('giorno') or 'oggi'}?"),
        sa_fare="leggere il calendario (se è collegato)", esterno="calendario",
        attesa=lambda a, en: "Checking your calendar." if en else "Guardo il calendario.", esito=lambda a, esito, en: (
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
        attesa=lambda a, en: "Adding it to the calendar." if en else "Lo metto in calendario.",
        manca=lambda a, en: _calendario().manca_per_evento(a, en),
        conferma=lambda a, en: (f"Shall I add {_calendario().descrivi_evento(a, en)}?" if en
                                else f"Metto in calendario {_calendario().descrivi_evento(a, en)}. Confermi?"),
        esito=lambda a, esito, en: ("Done, it's in the calendar." if en else "Fatto, è in calendario.")
        if esito.startswith("Evento creato") else ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "."
        if esito.startswith("NON fatto: ") else None),
    Strumento("cerca_posta", "Cerca nella posta (Gmail) di chi parla: mail di un mittente, su un argomento, o le ultime "
              "arrivate. Sola lettura", {
        "cosa": {"type": "string", "description": "parole da cercare nell'oggetto o nel testo, per esempio dentista o fattura luce; non_detto per le ultime arrivate"},
        "da": {"type": "string", "description": "il mittente, nome o indirizzo, se l'ha detto; non_detto altrimenti"},
        "giorni": {"type": "integer", "description": "quanti giorni indietro guardare; 0 se non l'ha detto"},
        "leggi_testo": {"type": "boolean", "description": "true solo se la persona chiede cosa dice la mail, non solo se c'è"}},
        rischio="basso", spazio="chi_parla", azione=True, conferma_identita=True, dati_di=_PROPRIETARIO_GOOGLE,
        esegui=lambda a, s, c: _posta().cerca_posta(a, s, c),
        conferma=lambda a, en: (f"I didn't recognise your voice. {_NOME_GOOGLE}, confirm it's you: shall I look in your mail?" if en
                                else f"Non ho riconosciuto bene la voce. {_NOME_GOOGLE}, confermami che sei tu: guardo nella tua posta?"),
        sa_fare="cercare nella posta (se è collegata)", esterno="posta",
        attesa=lambda a, en: "Looking in your mail." if en else "Guardo nella posta.", esito=lambda a, esito, en: (
            ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "." if esito.startswith("NON fatto: ") else None)),
    Strumento("apri_allegato", "Apre sul computer un allegato di una mail appena trovata con cerca_posta (lo scarica solo adesso)", {
        "mail": {"type": "integer", "description": "il numero della mail nell'ultima ricerca, 1 se ce n'era una sola"},
        "allegato": {"type": "string", "description": "il nome dell'allegato, o una sua parte; non_detto se ce n'è uno solo"}},
        rischio="basso", spazio="chi_parla", azione=True, conferma_identita=True, dati_di=_PROPRIETARIO_GOOGLE,
        esegui=lambda a, s, c: _posta().apri_allegato(a, s, c),
        conferma=lambda a, en: (f"I didn't recognise your voice. {_NOME_GOOGLE}, confirm it's you: shall I open the attachment?" if en
                                else f"Non ho riconosciuto bene la voce. {_NOME_GOOGLE}, confermami che sei tu: apro l'allegato?"),
        sa_fare="aprire gli allegati delle mail",
        attesa=lambda a, en: "Opening it." if en else "Lo apro.", esito=lambda a, esito, en: (
            ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "." if esito.startswith("NON fatto: ") else
            ("It's open on the computer." if en else "L'ho aperto sul computer.") if esito.startswith("Allegato") else None)),
    Strumento("cerca_posta_janice", "Cerca nella casella email di Janice (non in quella di chi parla): chi ha "
              "scritto a Janice, su cosa, le ultime arrivate. Sola lettura", {
        "cosa": {"type": "string", "description": "parole da cercare nell'oggetto o nel testo; non_detto per le ultime arrivate"},
        "da": {"type": "string", "description": "il mittente, nome o indirizzo, se l'ha detto; non_detto altrimenti"},
        "giorni": {"type": "integer", "description": "quanti giorni indietro guardare; 0 se non l'ha detto"},
        "leggi_testo": {"type": "boolean", "description": "true solo se la persona chiede cosa dice la mail, non solo se c'è"}},
        rischio="basso", spazio="chi_parla", azione=False, esegui=lambda a, s, c: _casella().cerca_posta_janice(a, s, c),
        sa_fare="leggere la propria casella email", esterno="casella",
        esito=lambda a, esito, en: (("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "."
                                    if esito.startswith("NON fatto: ") else None)),
    Strumento("scrivi_mail", "Manda una mail dalla casella di Janice, firmata come assistente AI, quando la persona lo "
              "chiede («scrivi a Marco che...», «mandami per mail la lista»). Mai a nome della persona", {
        "a_chi": {"type": "string", "description": "a chi: il nome come l'ha detto, oppure l'indirizzo email. Per una "
                  "persona di casa basta il nome; se chi parla dice «a me» o «a te», il nome di chi parla"},
        "oggetto": {"type": "string", "description": "l'oggetto della mail, breve"},
        "testo": {"type": "string", "description": "il testo della mail, in prima persona come Janice, senza firma (la aggiunge il programma)"}},
        rischio="medio", spazio="chi_parla", azione=True, solo_spazi=casa.ATTIVE,
        esegui=lambda a, s, c: _casella().scrivi_mail(a, s, c),
        livello_per=lambda a: _casella().livello_per_scrivere(a),
        sa_fare="scrivere mail dalla propria casella",
        attesa=lambda a, en: "Sending it." if en else "La spedisco.",
        conferma=lambda a, en: (f"Shall I email {a.get('a_chi')}? Subject: {a.get('oggetto')}. Text: {a.get('testo')}" if en
                                else f"Scrivo a {a.get('a_chi')}, oggetto «{a.get('oggetto')}»: «{a.get('testo')}». Confermi?"),
        esito=lambda a, esito, en: ("Sent." if en else "Fatto, l'ho spedita.") if esito.startswith("Mail inviata")
        else ("I couldn't: " if en else "Non ho potuto: ") + esito[11:] + "." if esito.startswith("NON fatto: ") else None),
]}


def _posta():
    from . import posta
    return posta


def _casella():
    from . import casella
    return casella


def _calendario():
    from . import calendario
    return calendario


def _fuori():
    from . import fuori
    return fuori

SA_FARE = ", ".join(dict.fromkeys(s.sa_fare for s in STRUMENTI.values() if s.sa_fare))   # dal registro
# Ciò che non c'è nel registro non si può ricavare: si scrive qui, e si toglie quando lo strumento arriva.
NON_SA_ANCORA = "luci, musica, notizie, cercare su internet oltre a Wikipedia"


def per_il_modello() -> list[dict]:
    return [s.per_il_modello() for s in STRUMENTI.values()]
