# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Quando, detto a parole: «domani alle 8», «tra mezz'ora», «lunedì alle 15», «il 20 dicembre alle 9 e mezza».

Serve ai promemoria, che arrivano sul telefono all'ora giusta. Il «quando»
resta come la persona l'ha detto; qui lo si traduce in un'ora precisa, partendo da quando il promemoria è stato
creato. Niente modelli: regole semplici, che si possono leggere e correggere. Se la frase non si capisce, scadenza()
dà None e il promemoria resta com'era (si vede aprendo Janice).

Regole per i casi ambigui (proposta di Claude, da confermare con l'uso):
  * solo il giorno, senza ora: alle 9;
  * solo l'ora, senza giorno: oggi se è ancora da venire; se è passata, la stessa ora di sera se è ancora da venire
    («alle 8» detto alle 15 = alle 20), altrimenti domani;
  * un'ora da 1 a 7 senza «mattina» o «notte» è del pomeriggio («alle 3» = 15);
  * «stasera» senza ora: alle 20; «stamattina»: alle 9; «pomeriggio» senza ora: alle 15;
  * un giorno della settimana è il prossimo (detto di lunedì, «lunedì» è fra una settimana).
"""
from __future__ import annotations

import datetime as dt
import re

NUMERI = {"un": 1, "uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "sette": 7, "otto": 8,
          "nove": 9, "dieci": 10, "undici": 11, "dodici": 12, "tredici": 13, "quattordici": 14, "quindici": 15,
          "sedici": 16, "diciassette": 17, "diciotto": 18, "diciannove": 19, "venti": 20, "ventuno": 21,
          "ventidue": 22, "ventitré": 23, "ventitre": 23, "trenta": 30, "quaranta": 40, "quarantacinque": 45,
          "cinquanta": 50, "mezza": 30, "mezzo": 30}
GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]
_NUM = r"(\d{1,2}|" + "|".join(sorted(NUMERI, key=len, reverse=True)) + r")"


def _n(x: str) -> int:
    return int(x) if x.isdigit() else NUMERI[x]


def _pulisci(t: str) -> str:
    t = t.lower().strip().replace("’", "'")
    for senza, con in (("lunedi", "lunedì"), ("martedi", "martedì"), ("mercoledi", "mercoledì"),
                       ("giovedi", "giovedì"), ("venerdi", "venerdì")):
        t = re.sub(rf"\b{senza}\b", con, t)
    return re.sub(r"\s+", " ", t)


def _tra(t: str, base: dt.datetime) -> dt.datetime | None:
    """«tra 10 minuti», «fra un'ora», «tra mezz'ora», «tra un quarto d'ora», «tra due ore e mezza», «tra 3 giorni»."""
    if not re.search(r"\b(tra|fra)\b", t):
        return None
    if re.search(r"\b(tra|fra) (un )?quarto d'ora", t):
        return base + dt.timedelta(minutes=15)
    if re.search(r"\b(tra|fra) mezz'ora", t) or re.search(r"\b(tra|fra) mezza ora", t):
        return base + dt.timedelta(minutes=30)
    m = re.search(rf"\b(?:tra|fra) (?:un'|{_NUM} )(minut[oi]|or[ae]|giorn[oi]|settiman[ae])( e mezz[ao])?", t)
    if not m:
        return None
    n = _n(m.group(1)) if m.group(1) else 1
    unita = m.group(2)
    if unita.startswith("minut"):
        d = dt.timedelta(minutes=n)
    elif unita.startswith("or"):
        d = dt.timedelta(hours=n, minutes=30 if m.group(3) else 0)
    elif unita.startswith("giorn"):
        d = dt.timedelta(days=n)
    else:
        d = dt.timedelta(weeks=n)
    return base + d


def _ora(t: str) -> tuple[int, int] | None:
    """L'ora del giorno, se c'è: «alle 8», «alle 8:30», «alle 8 e mezza», «alle otto e un quarto», «a mezzogiorno»."""
    if "mezzogiorno" in t:
        return 12, 0
    if "mezzanotte" in t:
        return 0, 0
    m = re.search(rf"\b(?:alle|all'|verso le|per le|ore) ?{_NUM}(?:[:.](\d{{2}}))?"
                  rf"(?: e (mezza|un quarto|tre quarti|{_NUM}))?(?: meno (un quarto|{_NUM}))?", t)
    if not m:
        m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", t)
        if not m:
            return None
        return int(m.group(1)) % 24, int(m.group(2)) % 60
    h = _n(m.group(1))
    mi = int(m.group(2)) if m.group(2) else 0
    e = m.group(3)
    if e == "mezza":
        mi = 30
    elif e == "un quarto":
        mi = 15
    elif e == "tre quarti":
        mi = 45
    elif e:
        mi = _n(e)
    meno = m.group(5)
    if meno:
        togli = 15 if meno == "un quarto" else _n(meno)
        h, mi = (h - 1) % 24, 60 - togli
    if h > 23 or mi > 59:
        return None
    sera = re.search(r"\b(sera|stasera|pomeriggio|notte|stanotte)\b", t)
    mattina = re.search(r"\b(mattina|stamattina|mattino)\b", t)
    if h < 12 and sera and not (h <= 5 and "notte" in sera.group(1)):
        h += 12
    elif 1 <= h <= 7 and not mattina and not sera:
        h += 12
    return h, mi


def _giorno(t: str, base: dt.datetime) -> dt.date | None:
    oggi = base.date()
    if "dopodomani" in t:
        return oggi + dt.timedelta(days=2)
    if "domani" in t:
        return oggi + dt.timedelta(days=1)
    if re.search(r"\b(oggi|stasera|stamattina|stanotte|stamani|oggi pomeriggio)\b", t):
        return oggi
    for i, g in enumerate(GIORNI):
        if re.search(rf"\b{g}\b", t):
            avanti = (i - oggi.weekday()) % 7 or 7
            if re.search(rf"\b{g} prossim", t) or re.search(rf"\bprossim[oa] {g}", t):
                avanti = avanti if avanti > 0 else 7
            return oggi + dt.timedelta(days=avanti)
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)
    if m:
        anno = int(m.group(3)) if m.group(3) else oggi.year
        anno += 2000 if anno < 100 else 0
        try:
            d = dt.date(anno, int(m.group(2)), int(m.group(1)))
        except ValueError:
            return None
        return d if m.group(3) or d >= oggi else d.replace(year=anno + 1)
    m = re.search(r"\b(?:il |l')?(\d{1,2}|primo) (" + "|".join(MESI) + r")\b", t)
    if not m:
        m2 = re.search(r"\b(?:il |l')(\d{1,2})\b(?! ?[:.]\d)(?! (?:minut|or[ae]|giorn))", t)
        if m2 and not re.search(r"\b(alle|all'|ore) " + m2.group(1) + r"\b", t):
            g = int(m2.group(1))
            try:
                d = oggi.replace(day=g)
            except ValueError:
                return None
            if d < oggi:
                mese = oggi.month % 12 + 1
                try:
                    d = d.replace(month=mese, year=oggi.year + (1 if mese == 1 else 0))
                except ValueError:
                    return None
            return d
        return None
    g = 1 if m.group(1) == "primo" else int(m.group(1))
    try:
        d = dt.date(oggi.year, MESI.index(m.group(2)) + 1, g)
    except ValueError:
        return None
    return d if d >= oggi else d.replace(year=oggi.year + 1)


def scadenza(quando: str, base: dt.datetime) -> dt.datetime | None:
    """L'ora precisa di «quando», detto al momento «base» (con fuso orario). None se non si capisce."""
    t = _pulisci(quando or "")
    if not t:
        return None
    r = _tra(t, base)
    if r is not None:
        return r
    giorno, ora = _giorno(t, base), _ora(t)
    if giorno is None and ora is None:
        if re.search(r"\bstasera\b", t):
            giorno, ora = base.date(), (20, 0)
        else:
            return None
    if ora is None:
        if "stasera" in t or re.search(r"\bsera\b", t):
            ora = (20, 0)
        elif "pomeriggio" in t:
            ora = (15, 0)
        else:
            ora = (9, 0)
    if giorno is None:
        giorno = base.date()
        if dt.datetime.combine(giorno, dt.time(*ora), base.tzinfo) <= base:
            sera = dt.datetime.combine(giorno, dt.time((ora[0] + 12) % 24, ora[1]), base.tzinfo)
            if ora[0] < 12 and not re.search(r"\b(mattina|stamattina|mattino|notte)\b", t) and sera > base:
                ora = (ora[0] + 12, ora[1])          # «alle 8» detto alle 15: stasera alle 20
            else:
                giorno += dt.timedelta(days=1)
    return dt.datetime.combine(giorno, dt.time(*ora), base.tzinfo)


def detto(quando: str, en: bool = False, adesso: dt.datetime | None = None) -> str | None:
    """L'ora precisa di «quando», da dire alla persona: «domani alle 8:00», «oggi alle 16:30», «sabato 19 alle 9:00»."""
    adesso = adesso or dt.datetime.now().astimezone()
    s = scadenza(quando, adesso)
    if s is None:
        return None
    giorni = (s.date() - adesso.date()).days
    ora = f"{s.hour}" if s.minute == 0 else f"{s.hour}:{s.minute:02d}"
    if en:
        g = "today" if giorni == 0 else "tomorrow" if giorni == 1 else s.strftime("%A %d").replace(" 0", " ")
        return f"{g} at {ora}"
    g = "oggi" if giorni == 0 else "domani" if giorni == 1 else "dopodomani" if giorni == 2 else \
        f"{GIORNI[s.weekday()]} {s.day}" + ("" if s.month == adesso.month else f" {MESI[s.month - 1]}")
    return f"{g} " + ("all'" if s.hour == 1 else "alle ") + ("una" + ora[1:] if s.hour == 1 else ora)


def esito_promemoria(a: dict, en: bool = False) -> str:
    """La frase dopo aver salvato un promemoria: se l'ora si capisce, quando arriverà sul telefono."""
    d = detto(a.get("quando", ""), en)
    if d is None:
        return ("Reminder saved. I couldn't work out the exact time, so you'll see it when you open Janice." if en
                else "Promemoria salvato. Non ho capito l'ora precisa: lo vedi quando apri Janice.")
    return (f"Reminder saved: it will reach your phone {d}." if en
            else f"Promemoria salvato: ti arriva sul telefono {d}.")
