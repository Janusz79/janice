# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Fila minima alla scheda video tra trascrizione e modello, nello stesso processo.

Sul PC di casa la scheda da 12 GB è quasi piena: se trascrizione e modello lavorano nello stesso istante,
Windows sposta memoria e tutto rallenta di molte volte (prove del 12/12/2026: da 1 a 24 s). Le richieste
in streaming tengono la fila solo fino al primo pezzo, così mentre Janice parla si sente ancora «basta».
"""
import threading

turno = threading.Lock()
