-- Copyright 2026 gli autori di Janice
-- SPDX-License-Identifier: Apache-2.0
--
-- Memoria minima di Janice (passo 3 dell'architettura software): PROVA, non la scelta del database.
-- Il modello a cinque elementi (architettura logica, blocco 5):
-- ciò che esiste, episodi, testimonianze, riflessioni, tratti. I collegamenti sono righe (proposta non approvata).
-- In questa prova si scrivono solo episodi e testimonianze; le altre tabelle ci sono perché lo schema sia intero.
--
-- Regole che lo schema rispetta:
--   * ogni riga sa di chi è: spazio (uno per persona di casa, comune, ospiti; li controlla casa.SPAZI) e da quale episodio viene;
--   * una testimonianza superata non si cancella: ha «valida_da» e «superata_da»;
--   * si cancella davvero solo su richiesta del proprietario dello spazio (DELETE, con le righe collegate);
--   * dei dialoghi si conserva solo ciò che arriva dopo l'attivazione (lo garantisce chi scrive).
-- Le date sono testi ISO 8601 in ora locale con fuso, per esempio 2026-12-12T15:04:05+01:00.

PRAGMA foreign_keys = ON;

-- Ciò che esiste: persone, luoghi, oggetti, progetti e Janice stessa.
CREATE TABLE IF NOT EXISTS esistenti (
    id          INTEGER PRIMARY KEY,
    spazio      TEXT NOT NULL CHECK (spazio <> ''),
    tipo        TEXT NOT NULL CHECK (tipo IN ('persona', 'luogo', 'oggetto', 'progetto', 'janice', 'altro')),
    nome        TEXT NOT NULL,
    descrizione TEXT,
    creato      TEXT NOT NULL,
    UNIQUE (spazio, tipo, nome)
);

-- Episodi: i dialoghi, con data e partecipanti. Il testo è quello dopo l'attivazione.
CREATE TABLE IF NOT EXISTS episodi (
    id          INTEGER PRIMARY KEY,
    spazio      TEXT NOT NULL CHECK (spazio <> ''),
    inizio      TEXT NOT NULL,
    fine        TEXT,
    canale      TEXT NOT NULL CHECK (canale IN ('voce', 'app', 'email', 'telefono')),
    stanza      TEXT,
    riassunto   TEXT,                                             -- il filo del discorso, in poche frasi (13/12/2026)
    da_rileggere TEXT,                                            -- perché va riletto di notte; NULL = no
    riletto     TEXT                                              -- quando è stato riletto
);

CREATE TABLE IF NOT EXISTS partecipanti (
    episodio    INTEGER NOT NULL REFERENCES episodi(id) ON DELETE CASCADE,
    esistente   INTEGER NOT NULL REFERENCES esistenti(id) ON DELETE CASCADE,
    certezza    TEXT NOT NULL CHECK (certezza IN ('certo', 'incerto', 'sconosciuto', 'non_verificata')),
    PRIMARY KEY (episodio, esistente)
);

-- Le battute di un episodio, in ordine.
CREATE TABLE IF NOT EXISTS battute (
    id          INTEGER PRIMARY KEY,
    episodio    INTEGER NOT NULL REFERENCES episodi(id) ON DELETE CASCADE,
    n           INTEGER NOT NULL,
    chi         INTEGER NOT NULL REFERENCES esistenti(id),
    ora         TEXT NOT NULL,
    testo       TEXT NOT NULL,
    lingua      TEXT NOT NULL DEFAULT 'it',
    UNIQUE (episodio, n)
);

-- Testimonianze: chi pensa o dice cosa, su chi, e da quale episodio viene.
-- Una riflessione è una testimonianza la cui autrice è Janice (tipo = 'riflessione'), collegata alle fonti.
CREATE TABLE IF NOT EXISTS testimonianze (
    id          INTEGER PRIMARY KEY,
    spazio      TEXT NOT NULL CHECK (spazio <> ''),
    tipo        TEXT NOT NULL DEFAULT 'testimonianza' CHECK (tipo IN ('testimonianza', 'riflessione')),
    autore      INTEGER NOT NULL REFERENCES esistenti(id),        -- chi lo dice o lo pensa
    soggetto    INTEGER REFERENCES esistenti(id),                 -- su chi o su cosa
    testo       TEXT NOT NULL,                                    -- il fatto, in una frase
    episodio    INTEGER REFERENCES episodi(id) ON DELETE CASCADE, -- da dove viene (NULL solo per le riflessioni)
    battuta     INTEGER REFERENCES battute(id) ON DELETE SET NULL,
    valida_da   TEXT NOT NULL,
    superata_da TEXT,                                             -- NULL = vale ancora
    superata_per INTEGER REFERENCES testimonianze(id) ON DELETE SET NULL,  -- quale testimonianza la sostituisce
    delicato    INTEGER NOT NULL DEFAULT 0,                       -- salute, famiglia, dolori: solo se ne parla prima la persona
    CHECK (tipo = 'riflessione' OR episodio IS NOT NULL)
);

-- Da quali testimonianze nasce una riflessione (personalita.md: mai solo da altre riflessioni, lo controlla il programma).
CREATE TABLE IF NOT EXISTS fonti_riflessione (
    riflessione INTEGER NOT NULL REFERENCES testimonianze(id) ON DELETE CASCADE,
    fonte       INTEGER NOT NULL REFERENCES testimonianze(id) ON DELETE CASCADE,
    PRIMARY KEY (riflessione, fonte)
);

-- Tratti: come Janice si comporta con una persona, con le riflessioni e le regole che li spiegano.
CREATE TABLE IF NOT EXISTS tratti (
    id          INTEGER PRIMARY KEY,
    spazio      TEXT NOT NULL CHECK (spazio <> ''),
    persona     INTEGER REFERENCES esistenti(id),                 -- NULL = carattere di fondo comune
    testo       TEXT NOT NULL,
    origine     TEXT NOT NULL CHECK (origine IN ('regola_utente', 'imparato')),
    valida_da   TEXT NOT NULL,
    superata_da TEXT
);

CREATE TABLE IF NOT EXISTS motivi_tratto (
    tratto      INTEGER NOT NULL REFERENCES tratti(id) ON DELETE CASCADE,
    testimonianza INTEGER NOT NULL REFERENCES testimonianze(id) ON DELETE CASCADE,
    PRIMARY KEY (tratto, testimonianza)
);

CREATE INDEX IF NOT EXISTS testimonianze_valide ON testimonianze (spazio, soggetto) WHERE superata_da IS NULL;
CREATE INDEX IF NOT EXISTS battute_episodio ON battute (episodio, n);

-- Ricerca per parole (dentro SQLite, FTS5). La ricerca per significato si aggiunge con sqlite-vec,
-- in una tabella virtuale creata dal programma (serve l'estensione caricata).
CREATE VIRTUAL TABLE IF NOT EXISTS parole_testimonianze USING fts5 (testo, content='testimonianze', content_rowid='id');
CREATE VIRTUAL TABLE IF NOT EXISTS parole_battute USING fts5 (testo, content='battute', content_rowid='id');
