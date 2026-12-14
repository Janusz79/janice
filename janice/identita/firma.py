# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Verifica delle firme fatte dal telefono (ECDSA su P-256 con SHA-256), con la sola libreria standard.

La chiave del telefono sta nel Keystore di Android, legata al telefono e sbloccata da impronta o volto.
Il telefono firma; Janice qui verifica soltanto. Verificare usa solo dati pubblici (la chiave
pubblica, il messaggio, la firma), quindi non c'è nessun segreto da proteggere da misure di tempo.

Formati, quelli che Android produce da sé:
  * chiave pubblica: SubjectPublicKeyInfo in DER (KeyPair.getPublic().getEncoded()), in base64;
  * firma: «SHA256withECDSA», cioè la coppia (r, s) in DER.
"""
from __future__ import annotations

import base64
import hashlib

# Parametri della curva P-256 (secp256r1, FIPS 186-4, D.1.2.3)
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)

# SubjectPublicKeyInfo di una chiave P-256 non compressa: intestazione fissa di 26 byte, poi 04 || X || Y
_INTESTAZIONE_SPKI = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")


class FirmaNonValida(ValueError):
    pass


def _sulla_curva(p) -> bool:
    x, y = p
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


# Somma di punti in coordinate jacobiane (X, Y, Z), con (0, 1, 0) come punto all'infinito
def _doppio(p):
    x, y, z = p
    if y == 0 or z == 0:
        return (0, 1, 0)
    yy = y * y % P
    s = 4 * x * yy % P
    zz = z * z % P
    m = 3 * (x - zz) * (x + zz) % P            # vale perché A = -3
    x3 = (m * m - 2 * s) % P
    return x3, (m * (s - x3) - 8 * yy * yy) % P, 2 * y * z % P


def _somma(p, q):
    if p[2] == 0:
        return q
    if q[2] == 0:
        return p
    x1, y1, z1 = p
    x2, y2, z2 = q
    z1z1, z2z2 = z1 * z1 % P, z2 * z2 % P
    u1, u2 = x1 * z2z2 % P, x2 * z1z1 % P
    s1, s2 = y1 * z2 * z2z2 % P, y2 * z1 * z1z1 % P
    if u1 == u2:
        return _doppio(p) if s1 == s2 else (0, 1, 0)
    h, r = (u2 - u1) % P, (s2 - s1) % P
    hh = h * h % P
    hhh = h * hh % P
    v = u1 * hh % P
    x3 = (r * r - hhh - 2 * v) % P
    return x3, (r * (v - x3) - s1 * hhh) % P, h * z1 * z2 % P


def _per(k, p):
    q, a = (0, 1, 0), (p[0], p[1], 1)
    while k:
        if k & 1:
            q = _somma(q, a)
        a = _doppio(a)
        k >>= 1
    return q


def _affine(p):
    if p[2] == 0:
        return None
    zi = pow(p[2], -1, P)
    return p[0] * zi * zi % P, p[1] * zi * zi * zi % P


def chiave_da_spki(b64: str) -> tuple[int, int]:
    """Il punto pubblico da una chiave in base64 (SubjectPublicKeyInfo DER). Solleva FirmaNonValida se non è P-256."""
    try:
        der = base64.b64decode(b64, validate=True)
    except ValueError as e:
        raise FirmaNonValida("chiave non in base64") from e
    if len(der) != 91 or not der.startswith(_INTESTAZIONE_SPKI) or der[26] != 0x04:
        raise FirmaNonValida("la chiave non è una P-256 non compressa")
    q = int.from_bytes(der[27:59], "big"), int.from_bytes(der[59:91], "big")
    if not _sulla_curva(q):
        raise FirmaNonValida("la chiave non sta sulla curva")
    return q


def _intero_der(der: bytes, i: int) -> tuple[int, int]:
    if der[i] != 0x02:
        raise FirmaNonValida("firma DER non valida")
    n = der[i + 1]
    if n == 0 or n > 33 or i + 2 + n > len(der):
        raise FirmaNonValida("firma DER non valida")
    return int.from_bytes(der[i + 2:i + 2 + n], "big"), i + 2 + n


def _firma_da_der(der: bytes) -> tuple[int, int]:
    if len(der) < 8 or der[0] != 0x30 or der[1] != len(der) - 2:
        raise FirmaNonValida("firma DER non valida")
    r, i = _intero_der(der, 2)
    s, i = _intero_der(der, i)
    if i != len(der):
        raise FirmaNonValida("firma DER non valida")
    return r, s


def verifica(chiave_b64: str, messaggio: bytes, firma_b64: str) -> bool:
    """True se firma_b64 è una firma SHA256withECDSA di messaggio fatta con la chiave privata di chiave_b64."""
    try:
        q = chiave_da_spki(chiave_b64)
        r, s = _firma_da_der(base64.b64decode(firma_b64, validate=True))
    except (FirmaNonValida, ValueError):
        return False
    if not (1 <= r < N and 1 <= s < N):
        return False
    e = int.from_bytes(hashlib.sha256(messaggio).digest(), "big")
    w = pow(s, -1, N)
    punto = _affine(_somma(_per(e * w % N, G), _per(r * w % N, q)))
    return punto is not None and punto[0] % N == r
