# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""I tre messaggi base di Janice: Richiesta, Evento, Proposta d'azione.

Sono il contratto tra i blocchi: docs/contratto-messaggi.md del progetto, versione 1.0.
Ogni messaggio viaggia come una riga JSON.
Versioni: i campi facoltativi nuovi alzano il secondo numero e i lettori ignorano i campi che non
conoscono; un primo numero diverso si rifiuta.
"""
from __future__ import annotations

import datetime
import json
import uuid
from dataclasses import asdict, dataclass, field, fields

from . import casa

VERSIONE = "1.0"

SPAZI = casa.SPAZI              # uno spazio per ogni persona di casa (persone.json), più comune e ospiti
# certo / incerto / sconosciuto vengono dal blocco identità. «non_verificata» vale solo finché il blocco
# non esiste, e il blocco 7 la tratta come «incerto» (contratto 1.0).
CERTEZZE = ("certo", "incerto", "sconosciuto", "non_verificata")
LIVELLI = ("propone", "agisce_con_conferma", "agisce_da_sola")
CANALI = ("voce", "app", "email", "telefono")


def adesso() -> str:
    """Ora locale con fuso, al millisecondo."""
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def nuovo_id() -> str:
    return uuid.uuid4().hex


class MessaggioNonValido(ValueError):
    pass


def _controlla(cond: bool, testo: str) -> None:
    if not cond:
        raise MessaggioNonValido(testo)


@dataclass
class _Base:
    def in_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def da_dict(cls, d: dict):
        noti = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in noti})


@dataclass
class Richiesta(_Base):
    """Una cosa detta o scritta a Janice da una persona."""
    testo: str
    lingua: str                 # "it" o "en"
    canale: str                 # voce, app, email, telefono
    stanza: str | None          # dove si trova il microfono, se c'è
    persona: str                # chi parla: una persona di casa (persone.json) o "ospite"
    spazio: str                 # in quale spazio di dati vive la richiesta
    certezza: str               # quanto è sicura l'identità
    provenienza: str            # "persona" (detta da chi parla) o "terzi:<fonte>"
    firma: str | None = None    # firma persona+spazio del blocco identità; vuota finché non esiste
    conversazione: str | None = None   # id della conversazione in corso (contratto 1.0)
    id: str = field(default_factory=nuovo_id)
    ora: str = field(default_factory=adesso)
    tipo: str = "richiesta"
    versione: str = VERSIONE

    def __post_init__(self):
        _controlla(self.tipo == "richiesta", "tipo sbagliato")
        _controlla(bool(self.testo.strip()), "testo vuoto")
        _controlla(self.canale in CANALI, f"canale sconosciuto: {self.canale}")
        _controlla(self.spazio in SPAZI, f"spazio sconosciuto: {self.spazio}")
        _controlla(self.certezza in CERTEZZE, f"certezza sconosciuta: {self.certezza}")
        _controlla(self.provenienza == "persona" or self.provenienza.startswith("terzi:"),
                   "provenienza: 'persona' o 'terzi:<fonte>'")
        # Principio: chi non è riconosciuto con certezza è un ospite.
        if self.certezza in ("incerto", "sconosciuto"):
            _controlla(self.persona == "ospite" and self.spazio == "ospiti",
                       "identità non certa: persona e spazio devono essere ospite/ospiti")


@dataclass
class Evento(_Base):
    """Un fatto accaduto, pubblicato sul canale del suo spazio. Dice cosa è successo, non ordina nulla."""
    spazio: str
    tipo_evento: str            # per esempio "luce.cambiata", "spesa.aggiornata"
    fatto: dict                 # i dettagli del fatto
    prodotto_da: str            # il blocco che l'ha prodotto
    causa: str | None = None    # "richiesta:<id>", "proposta:<id>" o "evento:<id>" da cui nasce (contratto 1.0)
    id: str = field(default_factory=nuovo_id)
    ora: str = field(default_factory=adesso)
    tipo: str = "evento"
    versione: str = VERSIONE

    def __post_init__(self):
        _controlla(self.tipo == "evento", "tipo sbagliato")
        _controlla(self.spazio in SPAZI, f"spazio sconosciuto: {self.spazio}")
        _controlla(bool(self.tipo_evento), "tipo_evento vuoto")
        _controlla(isinstance(self.fatto, dict), "fatto deve essere un oggetto")
        _controlla(self.causa is None or self.causa.split(":", 1)[0] in ("richiesta", "proposta", "evento"),
                   "causa: 'richiesta:<id>', 'proposta:<id>' o 'evento:<id>'")


@dataclass
class PropostaAzione(_Base):
    """Un'azione che Janice vorrebbe fare. Il servizio azioni decide se e come, secondo il livello."""
    azione: str                 # nome dello strumento
    parametri: dict
    spazio: str
    provenienza: str            # id della richiesta o dell'evento da cui nasce: "richiesta:<id>"
    livello_richiesto: str      # livello attuale di quell'azione: propone, agisce_con_conferma, agisce_da_sola
    motivo: str                 # perché, in una frase
    id: str = field(default_factory=nuovo_id)
    ora: str = field(default_factory=adesso)
    tipo: str = "proposta_azione"
    versione: str = VERSIONE

    def __post_init__(self):
        _controlla(self.tipo == "proposta_azione", "tipo sbagliato")
        _controlla(self.spazio in SPAZI, f"spazio sconosciuto: {self.spazio}")
        _controlla(self.livello_richiesto in LIVELLI, f"livello sconosciuto: {self.livello_richiesto}")
        _controlla(self.provenienza.split(":", 1)[0] in ("richiesta", "evento"),
                   "provenienza: 'richiesta:<id>' o 'evento:<id>'")
        _controlla(isinstance(self.parametri, dict), "parametri deve essere un oggetto")


_TIPI = {"richiesta": Richiesta, "evento": Evento, "proposta_azione": PropostaAzione}


def leggi(riga: str):
    """Da una riga JSON al messaggio giusto. Solleva MessaggioNonValido se qualcosa non torna."""
    try:
        d = json.loads(riga)
    except json.JSONDecodeError as e:
        raise MessaggioNonValido(f"JSON non valido: {e}") from e
    _controlla(isinstance(d, dict), "il messaggio deve essere un oggetto")
    _controlla(str(d.get("versione", "")).split(".")[0] == VERSIONE.split(".")[0],
               f"versione non supportata: {d.get('versione')}")
    cls = _TIPI.get(d.get("tipo"))
    _controlla(cls is not None, f"tipo sconosciuto: {d.get('tipo')}")
    try:
        return cls.da_dict(d)
    except TypeError as e:  # manca un campo obbligatorio
        raise MessaggioNonValido(f"campo mancante: {e}") from e


class CanaliEventi:
    """Un canale per spazio. Nelle prove basta una coda in memoria (architettura: «basta una coda interna»)."""

    def __init__(self, stampa=print):
        self.storico: dict[str, list[Evento]] = {s: [] for s in SPAZI}
        self.ascoltatori: list = []
        self.stampa = stampa

    def pubblica(self, e: Evento) -> None:
        self.storico[e.spazio].append(e)
        self.stampa(f"   [evento · {e.spazio}] {e.tipo_evento} {json.dumps(e.fatto, ensure_ascii=False)}")
        for f in self.ascoltatori:
            f(e)


if __name__ == "__main__":
    # Prova veloce: ogni messaggio va in JSON e torna uguale; quelli sbagliati vengono rifiutati.
    r = Richiesta(testo="ciao Janice, accendi la luce in cucina", lingua="it", canale="voce", stanza="studio",
                  persona="ospite", spazio="comune", certezza="non_verificata", provenienza="persona")
    e = Evento(spazio="comune", tipo_evento="luce.cambiata", fatto={"stanza": "cucina", "stato": "accesa"},
               prodotto_da="strumenti")
    p = PropostaAzione(azione="imposta_luce", parametri={"stanza": "cucina", "stato": "accesa"}, spazio="comune",
                       provenienza=f"richiesta:{r.id}", livello_richiesto="propone", motivo="l'ha chiesto chi parla")
    for m in (r, e, p):
        assert leggi(m.in_json()) == m, m
        print(m.in_json())
    for sbagliato in ('{"tipo":"richiesta","versione":"1.0","testo":"x"}',
                      Richiesta(testo="x", lingua="it", canale="voce", stanza=None, persona="ospite", spazio="ospiti",
                                certezza="incerto", provenienza="persona").in_json().replace('"ospiti"', '"comune"')):
        try:
            leggi(sbagliato)
            raise SystemExit("ERRORE: messaggio sbagliato accettato")
        except MessaggioNonValido as x:
            print("rifiutato come previsto:", x)
    print("messaggi: tutto a posto")
