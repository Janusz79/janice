# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Il solo collegamento con Ginevra, la voce di Janice: chiunque debba far parlare Janice passa da qui.

Accende voce_frasi.py come processo a parte, con lo stesso Python di chi lo chiede (un solo ambiente, architettura
unica), e gli manda le frasi. Il protocollo è descritto in voce_frasi.py.
Lo usano la conversazione a voce (principale.py) e la presentazione dei piani del System 3 (sistema_tre/leggi_piano.py):
cosa fare dell'audio che torna lo decide ognuno, perché la conversazione toglie l'eco e la presentazione no.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from ... import casa


def accendi(errori=None) -> subprocess.Popen:
    """Il processo della voce. errori: dove scrive i suoi problemi (un file aperto; None = da nessuna parte)."""
    env = dict(os.environ, JANICE_CASA=casa.CASA, JANICE_ZONOS=casa.ZONOS)
    return subprocess.Popen([sys.executable, "-m", "janice.interfacce.voce.voce_frasi"],
                            cwd=os.path.dirname(casa.CODICE), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=errori if errori is not None else subprocess.DEVNULL, text=True, encoding="utf-8")


def manda(p: subprocess.Popen, **k) -> bool:
    """Una riga JSON al processo della voce. False se il processo non c'è più."""
    try:
        p.stdin.write(json.dumps(k, ensure_ascii=False) + "\n")
        p.stdin.flush()
        return True
    except OSError:
        return False


def chiudi(p: subprocess.Popen):
    """Chiude l'ingresso: voce_frasi esce da sola e spegne il server di ZONOS3 che ha acceso. Se non esce, la si ferma."""
    try:
        p.stdin.close()
        p.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        p.terminate()
