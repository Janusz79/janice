# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Meteo: previsione di un giorno per un luogo, ora per ora, con quanto è sicura.

Fonte: Open-Meteo (open source, si può installare in casa: allora cambiano solo gli indirizzi). Tre letture:
  * geocodifica del luogo;
  * previsione ora per ora del giorno chiesto da due modelli: ICON-2I di ItaliaMeteo e ARPAE (2 km, solo Italia e
    dintorni, 3 giorni) e, dove ICON-2I non arriva, ECMWF IFS (9 km, tutto il mondo); per oggi anche la pioggia a
    passi di 15 minuti delle prossime ore;
  * ensemble (ICON-EU-EPS, 40 scenari, e ECMWF ENS, 51 scenari): la probabilità di pioggia è la parte degli scenari
    in cui cade almeno 1 mm, e quanto gli scenari sono d'accordo sulla massima dice se la previsione è sicura.
Se l'ensemble non risponde, la previsione si dà lo stesso, senza probabilità.
Esce solo dal blocco 8, e ciò che esce è il nome del luogo e le sue coordinate: nessun dato di chi chiede.
"""
from __future__ import annotations

import datetime
import re
import urllib.parse

from .. import uscita

MODELLI = ["italia_meteo_arpae_icon_2i", "ecmwf_ifs"]           # in ordine di preferenza, ora per ora
NOMI_MODELLI = {"italia_meteo_arpae_icon_2i": "ICON-2I di ItaliaMeteo", "ecmwf_ifs": "ECMWF"}
ENSEMBLE = ["icon_eu_eps", "ecmwf_ifs025"]
ORARIE = ["temperature_2m", "precipitation", "snowfall", "weather_code", "wind_speed_10m", "wind_gusts_10m"]
PIOGGIA_ORA = 0.2               # mm in un'ora: sotto non si conta
PIOGGIA_GIORNO = 1.0            # mm in un giorno: uno scenario «con pioggia»
RAFFICHE = 40                   # km/h: sopra si dice

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
# Codici WMO del tempo, come li usa Open-Meteo.
TEMPO = {0: "sereno", 1: "quasi sereno", 2: "poco nuvoloso", 3: "coperto", 45: "nebbia", 48: "nebbia con brina",
         51: "pioviggine leggera", 53: "pioviggine", 55: "pioviggine fitta", 56: "pioviggine gelata", 57: "pioviggine gelata",
         61: "pioggia leggera", 63: "pioggia", 65: "pioggia forte", 66: "pioggia gelata", 67: "pioggia gelata forte",
         71: "neve leggera", 73: "neve", 75: "neve forte", 77: "nevischio", 80: "rovesci leggeri", 81: "rovesci",
         82: "rovesci violenti", 85: "rovesci di neve", 86: "rovesci di neve forti", 95: "temporale",
         96: "temporale con grandine", 99: "temporale con grandine forte"}
FASCE = [("notte", 0, 6), ("mattina", 6, 12), ("pomeriggio", 12, 18), ("sera", 18, 24)]


class NonTrovato(Exception):
    pass


def giorno_da_testo(testo: str, oggi: datetime.date | None = None) -> int | None:
    """Quanti giorni da oggi: oggi 0, domani 1, dopodomani 2, un giorno della settimana, o tra N giorni."""
    oggi = oggi or datetime.date.today()
    t = (testo or "oggi").lower().strip()
    if "dopodomani" in t:
        return 2
    if "domani" in t or "tomorrow" in t:
        return 1
    if "oggi" in t or "today" in t or "adesso" in t or t in ("ora", "stasera", "stanotte", "stamattina"):
        return 0
    m = re.search(r"tra (\d) giorni", t)
    if m:
        return int(m.group(1))
    for i, g in enumerate(GIORNI):
        if g[:3] in t:
            return (i - oggi.weekday()) % 7
    return None


def _esci(url, parametri, *, spazio, domanda, causa):
    return uscita.esci(url + "?" + urllib.parse.urlencode(parametri), spazio=spazio, strumento="meteo",
                       domanda=domanda, causa=causa)


# ---------------------------------------------------------------------- letture

def luogo(nome: str, **u) -> dict:
    g = _esci("https://geocoding-api.open-meteo.com/v1/search", {"name": nome, "count": 1, "language": "it", "format": "json"},
              domanda=nome, **u)
    if not g.get("results"):
        raise NonTrovato(nome)
    return g["results"][0]


def orarie(p: dict, data: datetime.date, oggi: bool, **u) -> dict:
    """Le ore del giorno, ogni grandezza dal primo modello che ce l'ha; per oggi anche i 15 minuti."""
    par = {"latitude": p["latitude"], "longitude": p["longitude"], "timezone": "auto",
           "start_date": data.isoformat(), "end_date": data.isoformat(),
           "hourly": ",".join(ORARIE), "models": ",".join(MODELLI)}
    if oggi:
        par["minutely_15"] = "precipitation"
    r = _esci("https://api.open-meteo.com/v1/forecast", par, domanda=f"{p.get('name')} {data.isoformat()}", **u)
    h = r.get("hourly") or {}
    ore = h.get("time") or []
    unite, usati = {"ore": ore}, []
    # Se un solo modello ha dati per il luogo (fuori dall'Italia ICON-2I non ne ha), Open-Meteo dà i nomi senza
    # il suffisso del modello: sono di ECMWF, l'ultimo dell'elenco, che copre tutto il mondo.
    for v in ORARIE:
        valori = [None] * len(ore)
        for m in MODELLI:
            serie = h.get(f"{v}_{m}") or (h.get(v) if m == MODELLI[-1] else None) or []
            for i, x in enumerate(serie):
                if valori[i] is None and x is not None:
                    valori[i] = x
                    if m not in usati:
                        usati.append(m)
        unite[v] = valori
    unite["modelli"] = usati
    q = r.get("minutely_15") or {}
    if q.get("time"):
        pioggia = next((q[k] for k in q if k.startswith("precipitation") and any(x is not None for x in q[k])), None)
        unite["quarti"] = list(zip(q["time"], pioggia or [None] * len(q["time"])))
    return unite


def ensemble(p: dict, data: datetime.date, **u) -> dict | None:
    """Probabilità di pioggia e accordo sulla massima, dagli scenari dei modelli ensemble. None se non risponde."""
    try:
        r = _esci("https://ensemble-api.open-meteo.com/v1/ensemble",
                  {"latitude": p["latitude"], "longitude": p["longitude"], "timezone": "auto",
                   "start_date": data.isoformat(), "end_date": data.isoformat(),
                   "hourly": "precipitation,temperature_2m", "models": ",".join(ENSEMBLE)},
                  domanda=f"{p.get('name')} {data.isoformat()} ensemble", **u)
    except uscita.UscitaRifiutata:
        return None
    h = r.get("hourly") or {}
    piogge, massime = [], []
    for k, serie in h.items():
        m = re.fullmatch(r"(precipitation|temperature_2m)(_member\d+)?(_.+)?", k)
        if not m or not serie or any(x is None for x in serie):
            continue                    # scenari incompleti (il modello non arriva a quel giorno): si lasciano
        (piogge if m.group(1) == "precipitation" else massime).append(sum(serie) if m.group(1) == "precipitation" else max(serie))
    if len(piogge) < 10:
        return None
    massime.sort()
    dieci = massime[len(massime) // 10] if massime else None
    novanta = massime[(len(massime) * 9) // 10 - 1] if massime else None
    return {"scenari": len(piogge), "probabilita_pioggia": round(100 * sum(x >= PIOGGIA_GIORNO for x in piogge) / len(piogge)),
            "massima_da": dieci, "massima_a": novanta}


# ---------------------------------------------------------------------- dai numeri alle parole

def _ora(t: str) -> int:
    return int(t[11:13])


def riassumi(o: dict, ens: dict | None, dalle: int = 0) -> dict:
    """I fatti del giorno (dall'ora indicata in poi): cielo per fasce, temperature, pioggia, vento, sicurezza."""
    idx = [i for i, t in enumerate(o["ore"]) if _ora(t) >= dalle]
    temp = [o["temperature_2m"][i] for i in idx if o["temperature_2m"][i] is not None]
    cielo = []
    for nome, da, a in FASCE:
        codici = [o["weather_code"][i] for i in idx if da <= _ora(o["ore"][i]) < a and o["weather_code"][i] is not None]
        if codici:
            # il tempo più «forte» della fascia, ma solo se dura almeno due ore: un'ora di pioviggine non fa la sera
            frequenti = [c for c in set(codici) if codici.count(c) >= 2] or codici
            cielo.append((nome, TEMPO.get(int(max(frequenti)), "tempo incerto")))
    bagnate = [i for i in idx if (o["precipitation"][i] or 0) >= PIOGGIA_ORA]
    neve = sum(o["snowfall"][i] or 0 for i in idx)
    fatto = {"cielo": cielo,
             "minima": round(min(temp)) if temp else None, "massima": round(max(temp)) if temp else None,
             "pioggia_mm": round(sum(o["precipitation"][i] or 0 for i in idx), 1),
             "pioggia_dalle": _ora(o["ore"][bagnate[0]]) if bagnate else None,
             "pioggia_alle": _ora(o["ore"][bagnate[-1]]) + 1 if bagnate else None,
             "neve_cm": round(neve, 1) if neve >= 0.5 else 0,
             "raffiche": round(max((o["wind_gusts_10m"][i] or 0) for i in idx)) if idx else 0,
             "modelli": o.get("modelli", [])}
    if ens:
        fatto["probabilita_pioggia"] = ens["probabilita_pioggia"]
        if ens.get("massima_da") is not None:
            ampiezza = ens["massima_a"] - ens["massima_da"]
            fatto["sicurezza"] = "sicura" if ampiezza < 3 else "abbastanza sicura" if ampiezza < 6 else "incerta"
    return fatto


def prossime_ore(quarti: list, adesso: datetime.datetime, ore=3) -> str | None:
    """Pioggia a passi di 15 minuti nelle prossime ore: quando comincia o finisce."""
    fine = adesso + datetime.timedelta(hours=ore)
    passi = [(datetime.datetime.fromisoformat(t), p or 0) for t, p in quarti]
    passi = [(t, p) for t, p in passi if adesso - datetime.timedelta(minutes=15) <= t <= fine]
    if not passi:
        return None
    bagnati = [p >= 0.1 for _, p in passi]
    if not any(bagnati):
        return f"nelle prossime {ore} ore niente pioggia"
    if all(bagnati):
        return f"piove per tutte le prossime {ore} ore"
    if bagnati[0]:
        smette = passi[bagnati.index(False)][0]
        return f"adesso piove, smette verso le {smette:%H:%M}"
    comincia = passi[bagnati.index(True)][0]
    return f"comincia a piovere verso le {comincia:%H:%M}"


def _numero(x: float) -> str:
    """Per la voce: interi da 3 in su, se no un decimale con la virgola."""
    return str(round(x)) if x >= 3 else f"{x:.1f}".replace(".", ",").replace(",0", "")


def frase(luogo_: str, giorno: str, f: dict, ore: str | None = None) -> str:
    """Una risposta breve, da dire a voce."""
    cielo = f["cielo"]
    if not cielo:
        descr = "tempo incerto"
    elif len({c for _, c in cielo}) == 1:
        descr = cielo[0][1]
    else:
        pezzi, prima = [], None
        for nome, c in cielo:
            if c != prima:
                pezzi.append(f"{c} {'il' if nome == 'pomeriggio' else 'la'} {nome}")
            prima = c
        descr = ", poi ".join(pezzi)
    t = f"{giorno} a {luogo_} {descr}"
    if f["minima"] is not None:
        t += f", tra {f['minima']} e {f['massima']} gradi"
    t += "."
    if f.get("neve_cm"):
        t += f" Neve, circa {_numero(f['neve_cm'])} centimetri."
    if f["pioggia_dalle"] is not None and f["pioggia_mm"] >= PIOGGIA_GIORNO:
        alle = "mezzanotte" if f["pioggia_alle"] == 24 else f"le {f['pioggia_alle']}"
        t += f" Pioggia tra le {f['pioggia_dalle']} e {alle}, circa {_numero(f['pioggia_mm'])} millimetri"
        t += f", probabilità {f['probabilita_pioggia']} per cento." if "probabilita_pioggia" in f else "."
    elif f.get("probabilita_pioggia", 0) >= 20:
        t += f" Probabilità di pioggia {f['probabilita_pioggia']} per cento."
    elif "probabilita_pioggia" in f:
        t += " Pioggia improbabile."
    if f["raffiche"] >= RAFFICHE:
        t += f" Raffiche di vento fino a {f['raffiche']} chilometri orari."
    if ore:
        t += f" {ore[:1].upper() + ore[1:]}."
    if f.get("sicurezza") and f["sicurezza"] != "sicura":
        t += f" Previsione {f['sicurezza']}."
    return t
