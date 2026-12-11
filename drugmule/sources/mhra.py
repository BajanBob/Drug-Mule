"""UK MHRA Drug Safety Update articles and medical safety alerts, from the
public GOV.UK search and content APIs. Open Government Licence v3.0."""
from __future__ import annotations

import html
import json
import re
import time
from pathlib import Path

from .. import db
from ..config import GOVUK_CONTENT, GOVUK_SEARCH, MHRA_FORMATS
from ..extract import Matcher
from ..http import get_json

INFO = {
    "id": "mhra",
    "name": "MHRA Drug Safety Update and safety alerts",
    "publisher": "Medicines and Healthcare products Regulatory Agency (UK)",
    "url": "https://www.gov.uk/drug-safety-update",
    "licence": "Open Government Licence v3.0",
}


def _plain(h: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", h or "")).strip()


def fetch(raw: Path, s) -> None:
    items = []
    for fmt in MHRA_FORMATS:
        start = 0
        while True:
            page = get_json(s, GOVUK_SEARCH, {
                "filter_format": fmt, "count": 500, "start": start, "order": "-public_timestamp",
                "fields": ["title", "description", "link", "public_timestamp"]}, pause=0.3)
            results = page.get("results", [])
            for r in results:
                r["kind"] = fmt
            items += results
            start += len(results)
            if not results or start >= page.get("total", 0):
                break
    for it in items:  # full article text, politely
        try:
            c = get_json(s, GOVUK_CONTENT + it["link"], pause=0.15)
            it["body"] = _plain(c.get("details", {}).get("body", ""))
        except Exception:  # body is a bonus; title and summary still index
            it["body"] = ""
    out = raw / "mhra"
    out.mkdir(parents=True, exist_ok=True)
    (out / "notices.json").write_text(json.dumps(items))


def load(conn, raw: Path):
    items = json.loads((raw / "mhra" / "notices.json").read_text())
    names = {r[0] for r in conn.execute("SELECT name FROM ingredients")}
    aliases = {r[0]: r[1] for r in conn.execute(
        "SELECT alias, name FROM synonyms WHERE kind IN ('international','uk')")}
    matcher = Matcher(names, aliases)
    latest = ""
    for it in items:
        nid = "mhra:" + it["link"]
        url = "https://www.gov.uk" + it["link"]
        published = (it.get("public_timestamp") or "")[:10]
        latest = max(latest, published)
        conn.execute("INSERT OR REPLACE INTO notices VALUES(?,?,?,?,?,?,?,?)",
                     (nid, "MHRA", it.get("kind", ""), it.get("title", ""),
                      it.get("description", ""), it.get("body", ""), url, published))
        text = " ".join([it.get("title", ""), it.get("description", ""), it.get("body", "")])
        for name in matcher.find(text):
            conn.execute("INSERT OR IGNORE INTO notice_ingredients VALUES(?,?)", (nid, name))
    conn.commit()
    return len(items), latest
