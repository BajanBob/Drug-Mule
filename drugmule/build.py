"""Weekly build: fetch every source, load it, and write one SQLite file.

If a source fails this week, its tables are carried forward from the previous
database (when one is supplied) and the source is marked "stale" so the app
and the verifier can say so."""
from __future__ import annotations

import datetime as dt
import gzip
import shutil
import sqlite3
import traceback
from pathlib import Path

from . import db
from .config import VERSION
from .http import session
from .normalize import INTERNATIONAL_NAMES, NON_DRUG_INTERACTANTS, canonical
from .sources import ALL
from .sources.nhs_dmd import Skipped


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _carry_forward(conn, previous: Path | None, source_id: str) -> int:
    if not previous or not previous.exists():
        return 0
    conn.execute("ATTACH DATABASE ? AS prev", (str(previous),))
    n = 0
    try:
        for t in db.SOURCE_TABLES.get(source_id, []):
            conn.execute(f"DELETE FROM main.{t}")
            n += conn.execute(f"INSERT INTO main.{t} SELECT * FROM prev.{t}").rowcount
        if source_id == "openfda":
            conn.execute("INSERT OR IGNORE INTO main.ingredients SELECT * FROM prev.ingredients")
            conn.execute("INSERT OR IGNORE INTO main.synonyms SELECT * FROM prev.synonyms")
        conn.commit()
        return n
    finally:
        conn.execute("DETACH DATABASE prev")


def _index(conn) -> None:
    conn.execute("DELETE FROM search_fts")
    conn.execute("""INSERT INTO search_fts(kind, ref, title, body)
        SELECT 'label', ls.hash, group_concat(DISTINCT li.name) || ' — ' || ls.section, t.text
        FROM label_sections ls JOIN texts t ON t.hash = ls.hash
        JOIN label_ingredients li ON li.set_id = ls.set_id
        WHERE ls.section IN ('drug_interactions','contraindications','boxed_warning')
        GROUP BY ls.hash""")
    conn.execute("""INSERT INTO search_fts SELECT 'notice', id, title,
        coalesce(summary,'') || ' ' || coalesce(body,'') FROM notices""")
    conn.execute("""INSERT INTO search_fts SELECT 'literature', pmid, title, journal
        FROM literature""")
    conn.execute("""INSERT INTO search_fts SELECT 'ema', product_number, name,
        coalesce(inn,'') || ' ' || coalesce(active_substance,'') || ' ' || coalesce(atc,'')
        FROM ema_medicines""")


def build(out: Path, raw: Path, previous: Path | None = None, offline: bool = False,
          only: set[str] | None = None, log=print) -> dict:
    tmp = out.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    conn = db.connect(tmp)
    db.create(conn)
    for alias, name in INTERNATIONAL_NAMES.items():
        db.add_synonym(conn, alias, canonical(name), "international")
    for name in NON_DRUG_INTERACTANTS:
        db.add_ingredient(conn, name, "seed")
    s = session()
    report = {}
    for src in ALL:
        info = src.INFO
        if only and info["id"] not in only:
            continue
        status, records, as_of, error = "ok", 0, "", ""
        try:
            if not offline:
                log(f"[{info['id']}] fetching…")
                src.fetch(raw, s)
            log(f"[{info['id']}] loading…")
            records, as_of = src.load(conn, raw)
        except Skipped as e:
            status, error = "skipped", str(e)
        except Exception as e:  # never let one publisher break the weekly build
            conn.rollback()
            error = f"{type(e).__name__}: {e}"
            log(traceback.format_exc())
            carried = _carry_forward(conn, previous, info["id"])
            status = "stale" if carried else "failed"
            if carried:
                prev = sqlite3.connect(previous)
                row = prev.execute("SELECT data_as_of, records FROM sources WHERE id=?",
                                   (info["id"],)).fetchone()
                prev.close()
                as_of, records = (row or ("", carried))
        conn.execute("INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (info["id"], info["name"], info["publisher"], info["url"],
                      info["licence"], status, records, _now(), as_of, error[:500]))
        conn.commit()
        report[info["id"]] = {"status": status, "records": records, "as_of": as_of,
                              "error": error}
        log(f"[{info['id']}] {status}: {records} records {error}")
    if report.get("openfda", {}).get("status") == "ok":
        log("[openfda] scanning label text for interactions…")
        from .sources import openfda
        openfda.scan(conn)
    _index(conn)
    built = _now()
    for k, v in {"built_at": built, "app_version": VERSION, "schema": "1"}.items():
        conn.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, v))
    db.finish(conn)
    conn.execute("VACUUM")
    conn.close()
    tmp.replace(out)
    return {"built_at": built, "sources": report}


def make_lite(full: Path, lite: Path) -> None:
    """Phone-sized copy: keeps every finding and its quoted sentence, drops the
    full label texts. The verifier then checks against the quoted sentences."""
    shutil.copy(full, lite)
    conn = sqlite3.connect(lite)
    conn.execute("UPDATE texts SET text = ''")
    conn.execute("DELETE FROM search_fts WHERE kind = 'label'")
    conn.execute("INSERT INTO search_fts(search_fts) VALUES('optimize')")
    conn.execute("UPDATE notices SET body = ''")
    conn.execute("INSERT OR REPLACE INTO meta VALUES('edition','lite')")
    conn.commit()
    conn.execute("VACUUM")
    conn.close()


def gzip_file(src: Path, dest: Path) -> Path:
    with open(src, "rb") as fi, gzip.open(dest, "wb", compresslevel=9) as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
    return dest
