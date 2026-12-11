"""US FDA drug labels (Structured Product Labeling) via openFDA bulk downloads.
Public domain (CC0). Refreshed weekly by FDA."""
from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

from .. import db
from ..config import LABEL_SECTIONS, OPENFDA_MANIFEST
from ..extract import Matcher, scan_section
from ..http import download, get_json
from ..normalize import canonical, split_ingredients

INFO = {
    "id": "openfda",
    "name": "FDA drug labels (openFDA)",
    "publisher": "U.S. Food and Drug Administration",
    "url": "https://open.fda.gov/apis/drug/label/",
    "licence": "Public domain (CC0) — https://open.fda.gov/license/",
}


def fetch(raw: Path, s) -> None:
    manifest = get_json(s, OPENFDA_MANIFEST)
    parts = manifest["results"]["drug"]["label"]["partitions"]
    out = raw / "openfda"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.zip"):
        old.unlink()
    for p in parts:
        url = p["file"].replace("http://", "https://")
        download(s, url, out / url.rsplit("/", 1)[-1])
    (out / "export_date.txt").write_text(
        manifest["results"]["drug"]["label"].get("export_date", ""))


def _records(raw: Path):
    folder = raw / "openfda"
    for f in sorted(folder.glob("*")):
        if f.suffix == ".zip":
            with zipfile.ZipFile(f) as z:
                for member in z.namelist():
                    if member.endswith(".json"):
                        with z.open(member) as fh:
                            yield from json.load(fh).get("results", [])
        elif f.suffix == ".json":
            yield from json.loads(f.read_text()).get("results", [])


def _first(rec: dict, *keys) -> str:
    for k in keys:
        v = rec.get(k) or rec.get("openfda", {}).get(k)
        if v:
            return v[0] if isinstance(v, list) else str(v)
    return ""


def _ingredients(rec: dict) -> list[str]:
    of = rec.get("openfda", {})
    names: list[str] = []
    for sub in of.get("substance_name", []):
        names += split_ingredients(sub)
    if not names:
        for g in of.get("generic_name", []):
            names += split_ingredients(g)
    return list(dict.fromkeys(names))


def load(conn, raw: Path):
    # Pass 1 — keep the newest version of each label and store its sections once.
    count = 0
    for rec in _records(raw):
        set_id = rec.get("set_id")
        ingr = _ingredients(rec)
        if not set_id or not ingr:
            continue
        sections = {k: "\n".join(rec[k]) for k in LABEL_SECTIONS if rec.get(k)}
        if not sections:
            continue
        version = str(rec.get("version", "0"))
        prev = conn.execute("SELECT version FROM labels WHERE set_id=?", (set_id,)).fetchone()
        if prev and int(prev[0] or 0) >= int(version or 0):
            continue
        of = rec.get("openfda", {})
        conn.execute("DELETE FROM label_sections WHERE set_id=?", (set_id,))
        conn.execute("DELETE FROM label_ingredients WHERE set_id=?", (set_id,))
        conn.execute(
            "INSERT OR REPLACE INTO labels VALUES(?,?,?,?,?,?,?,?,?)",
            (set_id, _first(rec, "brand_name") or _first(rec, "generic_name"),
             ", ".join(of.get("brand_name", [])), ", ".join(of.get("generic_name", [])),
             _first(rec, "manufacturer_name"), rec.get("effective_time", ""), version,
             _first(rec, "product_type"), ", ".join(of.get("route", []))))
        for n in ingr:
            conn.execute("INSERT OR IGNORE INTO label_ingredients VALUES(?,?)", (set_id, n))
            db.add_ingredient(conn, n, "openfda")
        if len(ingr) == 1:  # brand names only for single-ingredient products
            for b in of.get("brand_name", []):
                db.add_synonym(conn, canonical(b), ingr[0], "brand")
        for sec, text in sections.items():
            h = hashlib.sha1(text.encode()).hexdigest()
            conn.execute("INSERT OR IGNORE INTO texts VALUES(?,?)", (h, text))
            conn.execute("INSERT OR REPLACE INTO label_sections VALUES(?,?,?)", (set_id, sec, h))
        count += 1
    conn.commit()

    as_of_file = raw / "openfda" / "export_date.txt"
    as_of = as_of_file.read_text().strip() if as_of_file.exists() else ""
    if not as_of:
        as_of = conn.execute("SELECT max(effective_date) FROM labels").fetchone()[0] or ""
    return count, as_of


def scan(conn) -> None:
    """Pass 2, run after every source has added its drug names, so names known
    only to the FDA enzyme table, EMA or NHS dm+d are still recognised."""
    conn.execute("DELETE FROM mentions")
    conn.execute("DELETE FROM class_mentions")
    conn.execute("DELETE FROM snippets")
    names = {r[0] for r in conn.execute("SELECT name FROM ingredients")}
    aliases = {r[0]: r[1] for r in conn.execute(
        "SELECT alias, name FROM synonyms WHERE kind IN ('international','uk')")
        if r[0] not in names}  # brand names are too often ordinary words to match in text
    matcher = Matcher(names, aliases)
    groups = conn.execute(
        """SELECT ls.hash, ls.section, group_concat(DISTINCT li.name) AS subjects
           FROM label_sections ls JOIN label_ingredients li ON li.set_id = ls.set_id
           GROUP BY ls.hash, ls.section""").fetchall()
    for g in groups:
        text = conn.execute("SELECT text FROM texts WHERE hash=?", (g["hash"],)).fetchone()[0]
        subjects = g["subjects"].split(",")
        for hit in scan_section(text, subjects, matcher):
            sid = db.snippet_id(conn, hit[2] if hit[0] == "direct" else hit[4])
            for subj in subjects:
                if hit[0] == "direct":
                    conn.execute("INSERT INTO mentions VALUES(?,?,?,?,?,?,?)",
                                 (subj, hit[1], g["hash"], g["section"], sid, hit[3], hit[4]))
                else:
                    conn.execute("INSERT INTO class_mentions VALUES(?,?,?,?,?,?,?,?)",
                                 (subj, g["hash"], g["section"], hit[1], hit[2], hit[3], sid,
                                  hit[5]))
    conn.commit()
