"""SQLite schema. Ingredients are referred to by canonical name (TEXT) rather
than numeric id so tables can be carried forward between weekly builds."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=OFF;
PRAGMA synchronous=OFF;

CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(kind, ref, title, body,
  tokenize='porter unicode61');


CREATE TABLE IF NOT EXISTS sources(
  id TEXT PRIMARY KEY, name TEXT, publisher TEXT, url TEXT, licence TEXT,
  status TEXT, records INTEGER, fetched_at TEXT, data_as_of TEXT, error TEXT);

CREATE TABLE IF NOT EXISTS ingredients(name TEXT PRIMARY KEY, origin TEXT);
CREATE TABLE IF NOT EXISTS synonyms(alias TEXT, name TEXT, kind TEXT,
  PRIMARY KEY(alias, name));

-- FDA Structured Product Labels (one row per set id, latest version only)
CREATE TABLE IF NOT EXISTS labels(
  set_id TEXT PRIMARY KEY, title TEXT, brand TEXT, generic TEXT, manufacturer TEXT,
  effective_date TEXT, version TEXT, product_type TEXT, route TEXT);
CREATE TABLE IF NOT EXISTS label_ingredients(set_id TEXT, name TEXT, PRIMARY KEY(set_id, name));
CREATE TABLE IF NOT EXISTS texts(hash TEXT PRIMARY KEY, text TEXT);
CREATE TABLE IF NOT EXISTS label_sections(set_id TEXT, section TEXT, hash TEXT,
  PRIMARY KEY(set_id, section));

-- Sentences quoted from label text, stored once.
CREATE TABLE IF NOT EXISTS snippets(id INTEGER PRIMARY KEY, text TEXT UNIQUE);
-- Direct mentions: a label text (hash) for `subject` names `object` in `section`.
-- Labels carrying that text are found through label_sections.hash.
CREATE TABLE IF NOT EXISTS mentions(
  subject TEXT, object TEXT, hash TEXT, section TEXT, snippet_id INTEGER,
  signal TEXT, matched TEXT);
-- Class mentions: the label of `subject` refers to e.g. "strong CYP3A inhibitors".
CREATE TABLE IF NOT EXISTS class_mentions(
  subject TEXT, hash TEXT, section TEXT, enzyme TEXT, role TEXT, strength TEXT,
  snippet_id INTEGER, signal TEXT);
-- FDA table of drugs that interact with CYP enzymes and transporters.
CREATE TABLE IF NOT EXISTS cyp_table(name TEXT, enzyme TEXT, role TEXT, strength TEXT,
  source_url TEXT);

-- Regulator safety communications (MHRA today; structure fits others).
CREATE TABLE IF NOT EXISTS notices(
  id TEXT PRIMARY KEY, source TEXT, kind TEXT, title TEXT, summary TEXT, body TEXT,
  url TEXT, published TEXT);
CREATE TABLE IF NOT EXISTS notice_ingredients(id TEXT, name TEXT, PRIMARY KEY(id, name));

-- EMA centrally authorised medicines.
CREATE TABLE IF NOT EXISTS ema_medicines(
  product_number TEXT PRIMARY KEY, name TEXT, inn TEXT, active_substance TEXT, atc TEXT,
  status TEXT, url TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS ema_ingredients(product_number TEXT, name TEXT,
  PRIMARY KEY(product_number, name));

-- PubMed literature indexed under the MeSH term "Drug Interactions".
CREATE TABLE IF NOT EXISTS literature(pmid TEXT PRIMARY KEY, title TEXT, journal TEXT,
  pubdate TEXT, url TEXT);
CREATE TABLE IF NOT EXISTS literature_ingredients(pmid TEXT, name TEXT, PRIMARY KEY(pmid, name));
"""

INDEXES = """
CREATE INDEX IF NOT EXISTS ix_syn_alias ON synonyms(alias);
CREATE INDEX IF NOT EXISTS ix_li_name ON label_ingredients(name);
CREATE INDEX IF NOT EXISTS ix_ls_hash ON label_sections(hash);
CREATE INDEX IF NOT EXISTS ix_m_pair ON mentions(subject, object);
CREATE INDEX IF NOT EXISTS ix_m_obj ON mentions(object);
CREATE INDEX IF NOT EXISTS ix_cm_subject ON class_mentions(subject);
CREATE INDEX IF NOT EXISTS ix_cyp_name ON cyp_table(name);
CREATE INDEX IF NOT EXISTS ix_ni_name ON notice_ingredients(name);
CREATE INDEX IF NOT EXISTS ix_ei_name ON ema_ingredients(name);
CREATE INDEX IF NOT EXISTS ix_lit_name ON literature_ingredients(name);
"""

# Tables owned by each source: used to carry data forward if a fetch fails.
SOURCE_TABLES = {
    "openfda": ["labels", "label_ingredients", "texts", "label_sections", "snippets",
                "mentions", "class_mentions"],
    "fda_cyp": ["cyp_table"],
    "mhra": ["notices", "notice_ingredients"],
    "ema": ["ema_medicines", "ema_ingredients"],
    "pubmed": ["literature", "literature_ingredients"],
    "nhs_dmd": [],  # contributes synonyms only
}


def connect(path: Path | str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def create(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def finish(conn: sqlite3.Connection) -> None:
    conn.executescript(INDEXES)
    conn.commit()


def add_ingredient(conn, name: str, origin: str) -> None:
    conn.execute("INSERT OR IGNORE INTO ingredients(name, origin) VALUES(?,?)", (name, origin))


def add_synonym(conn, alias: str, name: str, kind: str) -> None:
    if alias and name and alias != name:
        conn.execute("INSERT OR IGNORE INTO synonyms(alias,name,kind) VALUES(?,?,?)",
                     (alias, name, kind))


def snippet_id(conn, text: str) -> int:
    row = conn.execute("SELECT id FROM snippets WHERE text=?", (text,)).fetchone()
    if row:
        return row[0]
    return conn.execute("INSERT INTO snippets(text) VALUES(?)", (text,)).lastrowid
