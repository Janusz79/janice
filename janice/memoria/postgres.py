# Copyright 2026 gli autori di Janice
# SPDX-License-Identifier: Apache-2.0
"""Il database della memoria: Postgres con pgvector, sul PC di casa (architettura, blocco 5).

Due basi, come deciso per gli spazi:
  * la base principale (janice) tiene gli spazi personali e il comune, separati per spazio come sempre;
  * la base degli ospiti (janice_ospiti) tiene solo lo spazio ospiti, isolato: ha un suo utente, che non entra
    nella base principale, e i suoi numeri (episodi, testimonianze...) partono da OSPITI_DA, così un numero dice
    da solo in quale base sta.

Postgres gira in un contenitore Docker (immagine ufficiale di pgvector, IMMAGINE) con i dati in un volume Docker, e
si raggiunge solo da 127.0.0.1. Docker lo riaccende da solo; se è spento lo accende Janice quando le serve.
Utenti e password stanno solo nella casa (CASA\\credenziali\\postgres.json). Le copie di sicurezza (pg_dump) vanno
in CASA\\dati\\copie-memoria.

  python -m janice postgres prepara        crea il contenitore, gli utenti e le due basi (una volta)
  python -m janice postgres avvia | ferma | stato
  python -m janice postgres copia          copia di sicurezza delle due basi (pg_dump), tiene le ultime 7
  python -m janice postgres migra          porta in Postgres la memoria SQLite di prima (dati\\memoria.db)
"""
from __future__ import annotations

import datetime
import glob
import json
import os
import secrets
import socket
import subprocess
import sys
import time

from .. import casa

# Il programma è l'immagine Docker di Postgres con pgvector; i dati stanno in un volume Docker sul PC.
IMMAGINE = "pgvector/pgvector:0.8.7-pg18-trixie"
CONTENITORE = "janice-postgres"
VOLUME = "janice-postgres-dati"
PORTA = 5433
OSPITI_DA = 1_000_000_000          # i numeri della base degli ospiti partono da qui
TABELLE_CON_NUMERO = ("esistenti", "episodi", "battute", "testimonianze", "tratti")
TIENI_COPIE = 7


def _file_credenziali() -> str:
    # Il collaudo gira in una casa temporanea ma usa lo stesso Postgres (con basi sue): può indicare il file.
    return os.environ.get("JANICE_PG_CREDENZIALI") or os.path.join(casa.CASA, "credenziali", "postgres.json")


def credenziali() -> dict:
    p = _file_credenziali()
    if not os.path.exists(p):
        raise OSError(f"Postgres non è preparato (manca {p}): python -m janice postgres prepara")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def nomi_basi(base: str | None = None) -> tuple[str, str]:
    """(principale, ospiti). JANICE_PG_BASE cambia il nome, per il collaudo."""
    b = base or os.environ.get("JANICE_PG_BASE", "janice")
    return b, f"{b}_ospiti"


def _docker(*args, **kw):
    return subprocess.run(["docker", *args], **kw)


def connetti(base: str, ospiti: bool = False, admin: bool = False, sola_lettura: bool = False):
    import psycopg
    from psycopg.rows import dict_row
    c = credenziali()
    u = c["admin"] if admin else c["ospiti"] if ospiti else c["janice"]
    conn = psycopg.connect(host="127.0.0.1", port=c["porta"], dbname=base, user=u["utente"], password=u["password"],
                           autocommit=True, row_factory=dict_row, connect_timeout=5)
    if sola_lettura:
        conn.execute("SET default_transaction_read_only = on")
    return conn


def acceso() -> bool:
    try:
        c = credenziali()
    except OSError:
        return False
    try:                                   # basta che la porta risponda: è più svelto di chiedere a Docker
        socket.create_connection(("127.0.0.1", c["porta"]), timeout=0.5).close()
        return True
    except OSError:
        return False


def _pronto(c) -> bool:
    r = _docker("exec", c["contenitore"], "pg_isready", "-q", "-U", c["admin"]["utente"], capture_output=True)
    return r.returncode == 0


def avvia(attesa=60) -> bool:
    """Accende il contenitore di Postgres se è spento (serve Docker Desktop acceso)."""
    if acceso():
        return False
    c = credenziali()
    r = _docker("start", c["contenitore"], capture_output=True, text=True)
    if r.returncode:
        raise OSError(f"Postgres non si accende (è acceso Docker Desktop?): {r.stderr.strip()}")
    fine = time.monotonic() + attesa
    while time.monotonic() < fine:
        if _pronto(c) and acceso():
            return True
        time.sleep(0.5)
    raise OSError(f"Postgres non risponde: docker logs {c['contenitore']}")


def ferma():
    _docker("stop", credenziali()["contenitore"], check=False)


# ---------------------------------------------------------------------- preparazione

def prepara(porta=PORTA, stampa=print):
    """Una volta: contenitore, utenti con password nella casa, le due basi con pgvector e lo schema."""
    p = _file_credenziali()
    if os.path.exists(p):
        stampa(f"Già preparato ({p}). Controllo utenti e basi.")
        c = credenziali()
    else:
        if _docker("container", "inspect", CONTENITORE, capture_output=True).returncode == 0:
            raise SystemExit(f"Il contenitore {CONTENITORE} c'è già ma mancano le credenziali: non tocco niente.")
        c = {"porta": porta, "contenitore": CONTENITORE, "volume": VOLUME, "immagine": IMMAGINE,
             "admin": {"utente": "janice_admin", "password": secrets.token_urlsafe(24)},
             "janice": {"utente": "janice", "password": secrets.token_urlsafe(24)},
             "ospiti": {"utente": "janice_ospiti", "password": secrets.token_urlsafe(24)}}
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:              # prima le credenziali: se qualcosa va storto restano
            json.dump(c, f, indent=1)
        env = dict(os.environ, POSTGRES_PASSWORD=c["admin"]["password"])
        # La password passa per l'ambiente, non sulla riga di comando; la porta si apre solo su 127.0.0.1.
        _docker("run", "-d", "--name", CONTENITORE, "--restart", "unless-stopped",
                "-p", f"127.0.0.1:{porta}:5432", "-v", f"{VOLUME}:/var/lib/postgresql",
                "-e", f"POSTGRES_USER={c['admin']['utente']}", "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_DB=postgres",
                "-e", "POSTGRES_INITDB_ARGS=--encoding=UTF8 --locale=C.UTF-8", IMMAGINE, check=True, env=env)
        stampa(f"Contenitore {CONTENITORE} creato (dati nel volume {VOLUME}); credenziali: {p}")
        time.sleep(3)
        fine = time.monotonic() + 90       # la prima volta Postgres prepara i dati e si riavvia: si aspetta che risponda
        while True:
            try:
                connetti("postgres", admin=True).close()
                break
            except Exception:
                if time.monotonic() > fine:
                    raise
                time.sleep(1)
    avvia()
    crea_basi(stampa=stampa)
    stampa("Postgres pronto.")

def crea_basi(base: str | None = None, nuove=False, stampa=print):
    """Utenti, basi, estensioni e schema. nuove=True cancella prima le basi (solo per il collaudo)."""
    from psycopg import sql
    c = credenziali()
    principale, ospiti = nomi_basi(base)
    a = connetti("postgres", admin=True)
    for chi in ("janice", "ospiti"):
        u = c[chi]
        if not a.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (u["utente"],)).fetchone():
            a.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(u["utente"]), sql.Literal(u["password"])))
    for nome, chi in ((principale, "janice"), (ospiti, "ospiti")):
        if nuove:
            a.execute(f'DROP DATABASE IF EXISTS "{nome}" WITH (FORCE)')
        if not a.execute("SELECT 1 FROM pg_database WHERE datname=%s", (nome,)).fetchone():
            a.execute(f'CREATE DATABASE "{nome}" OWNER "{c[chi]["utente"]}" ENCODING \'UTF8\' TEMPLATE template0')
            stampa(f"Base {nome} creata")
        a.execute(f'REVOKE ALL ON DATABASE "{nome}" FROM PUBLIC')
        a.execute(f'GRANT CONNECT ON DATABASE "{nome}" TO "{c[chi]["utente"]}"')
        b = connetti(nome, admin=True)
        b.execute("CREATE EXTENSION IF NOT EXISTS vector")
        b.execute("CREATE EXTENSION IF NOT EXISTS unaccent")
        b.close()
        crea_schema(nome, chi == "ospiti")
    a.close()


def crea_schema(nome: str, ospiti: bool):
    """Lo schema (schema.sql), poi il recinto della base: gli ospiti solo nella loro, gli altri mai lì."""
    conn = connetti(nome, ospiti=ospiti)
    nuova = conn.execute("SELECT to_regclass('public.episodi') IS NULL AS n").fetchone()["n"]
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql"), encoding="utf-8") as f:
        conn.execute(f.read())
    if nuova:
        regola = "spazio = 'ospiti'" if ospiti else "spazio <> 'ospiti'"
        for t in ("esistenti", "episodi", "testimonianze", "tratti"):
            conn.execute(f"ALTER TABLE {t} ADD CONSTRAINT {t}_recinto CHECK ({regola})")
        if ospiti:
            for t in TABELLE_CON_NUMERO:
                conn.execute(f"ALTER TABLE {t} ALTER COLUMN id RESTART WITH {OSPITI_DA + 1}")
    conn.close()


def riallinea_numeri(conn, ospiti: bool):
    """Dopo un'importazione con i numeri originali, i prossimi numeri ripartono dopo il più alto."""
    minimo = OSPITI_DA if ospiti else 0
    for t in TABELLE_CON_NUMERO:
        conn.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), "
                     f"greatest((SELECT max(id) FROM {t}), {minimo}) + 1, false)")


# ---------------------------------------------------------------------- copie di sicurezza

def copia(motivo="copia", tieni=TIENI_COPIE, base: str | None = None) -> list[str]:
    """pg_dump delle due basi in dati\\copie-memoria; tiene le ultime `tieni` per motivo."""
    c = credenziali()
    cartella = casa.percorso("dati", "copie-memoria", "x")[:-2]
    ora = f"{datetime.datetime.now():%Y-%m-%dT%H%M%S}"
    fatte = []
    for nome in nomi_basi(base):
        dest = os.path.join(cartella, f"{nome}.{motivo}-{ora}.dump")
        with open(dest, "wb") as f:          # pg_dump dentro il contenitore, il file fuori, nella casa
            r = _docker("exec", c["contenitore"], "pg_dump", "-U", c["admin"]["utente"], "-Fc", nome,
                        stdout=f, stderr=subprocess.PIPE)
        if r.returncode or os.path.getsize(dest) == 0:
            os.remove(dest)
            raise OSError(f"copia di {nome} non riuscita: {r.stderr.decode(errors='replace').strip()}")
        fatte.append(dest)
        for vecchia in sorted(glob.glob(os.path.join(cartella, f"{nome}.{motivo}-*.dump")))[:-tieni]:
            os.remove(vecchia)
    return fatte


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:] if argv is None else argv
    cosa = argv[0] if argv else "stato"
    if cosa == "prepara":
        prepara()
    elif cosa == "avvia":
        print("acceso" if avvia() else "era già acceso")
    elif cosa == "ferma":
        ferma()
    elif cosa == "stato":
        print("acceso" if acceso() else "spento")
    elif cosa == "copia":
        avvia()
        for f in copia():
            print(f)
    elif cosa == "migra":
        from .migra import main as migra
        return migra(argv[1:])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
