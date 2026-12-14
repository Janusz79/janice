# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Le frasi che scrive il programma, non il modello: conferme, esiti delle azioni, controlli di onestà.

Le frasi sulle azioni le scrive il programma, così dicono sempre il vero (dalle prove dell'11-12/12/2026).
"""
from __future__ import annotations

import re

from .. import casa
from .. import strumenti as S
from ..messaggi import PropostaAzione

_SONO = "".join(f"|sono {re.escape(n.lower())}" for n in casa.nomi())      # «sì, sono Anna»: dai nomi di casa
SI = re.compile(r"^(janice )?(s[iì]|ok|okay|va bene|certo|perfetto|confermo|esatto|procedi|fallo|sono io|sì sono io|yes|sure|its me)"
                r"( (s[iì]|janice|grazie|confermo|va bene|perfetto|pure|fallo|procedi|aggiungi|togli|sono io" + _SONO + r"|please|do it|its me))*$", re.I)
NO = re.compile(r"^(janice )?(no|non|lascia stare|lascia perdere|annulla|niente|no grazie|nope|cancel|never mind)\b", re.I)


def _pulito(t):
    return re.sub(r"[^\w\s]", "", t).strip()


def e_si(t):
    return bool(SI.match(_pulito(t)))


def e_no(t):
    return bool(NO.match(_pulito(t)))


VANTO = re.compile(r"\b(ho|abbiamo) (già |appena )?(aggiunt|tolt|rimoss|acces|spent|impostat|cancellat|aggiornat|inviat|prenotat|salvat)[oaie]\b"
                   r"|è (stat[oa] )?(fatt[oa]|aggiornat[oa])|\bi('ve| have) (already |just )?(added|removed|turned|set|sent|updated)", re.I)


def vanta(t):
    """Vero se la frase dice di aver fatto o controllato qualcosa."""
    if VANTO.search(t) or re.search(r"\bho (già |appena )?(controllat|verificat|guardat|cercat)[oaie]\b", t, re.I):
        return True
    return bool(re.search(r"(?<!hai )\b(aggiunt|tolt|rimoss|acces|spent)[oaie]\b|\b(added|removed)\b", t, re.I)) and \
        not re.search(r"\b(non|not|vuoi|preferisci)\b|n't", t, re.I)


def domanda_di_conferma(p: PropostaAzione, en: bool) -> str:
    s = S.STRUMENTI.get(p.azione)               # la domanda la conosce lo strumento (strumenti/__init__.py)
    if s and s.conferma:
        return s.conferma(p.parametri, en)
    return "Shall I go ahead?" if en else "Procedo?"


def frase_rifiuto(motivo: str, en: bool) -> str:
    if "solo dall'app" in motivo:
        return ("I can only do that once you approve it in the app. I've noted it down." if en
                else "Questo lo faccio solo se lo approvi dall'app. L'ho annotato.")
    if "identità" in motivo:
        return ("I can't do that: I'm not sure who you are." if en
                else "Questo non posso farlo: non sono sicura di chi sei.")
    return "I can't do that." if en else "Questo non posso farlo."


def frase_esito(nome, a, esito, en):
    """La frase d'esito la conosce lo strumento; None vuol dire che la dice il modello."""
    s = S.STRUMENTI.get(nome)
    return s.esito(a, esito, en) if s and s.esito else None


FINE_FRASE = re.compile(r"([.!?…]+[»\"')]*)\s+")


def frasi_da(pezzi):
    """Riceve la risposta a pezzi e restituisce frasi intere appena sono complete."""
    buf = ""
    for p in pezzi:
        buf += p
        while True:
            taglio = next((m for m in FINE_FRASE.finditer(buf) if m.end(1) >= 12), None)
            if not taglio:
                break
            yield buf[:taglio.end(1)].strip()
            buf = buf[taglio.end():]
    if buf.strip():
        yield buf.strip()
