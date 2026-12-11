"""PubMed (US National Library of Medicine): citations indexed under the MeSH
heading "Drug Interactions". Only bibliographic metadata and links are stored
(no abstracts), which NLM permits for reuse."""
from __future__ import annotations

import json
from pathlib import Path

from ..config import NCBI_API_KEY, PUBMED_DAYS, PUBMED_EUTILS
from ..extract import Matcher
from ..http import get_json

INFO = {
    "id": "pubmed",
    "name": "PubMed drug-interaction literature",
    "publisher": "U.S. National Library of Medicine",
    "url": "https://pubmed.ncbi.nlm.nih.gov/",
    "licence": "NLM citation data; titles and links only",
}


def fetch(raw: Path, s) -> None:
    key = {"api_key": NCBI_API_KEY} if NCBI_API_KEY else {}
    pause = 0.12 if NCBI_API_KEY else 0.4
    ids = get_json(s, f"{PUBMED_EUTILS}/esearch.fcgi", {
        "db": "pubmed", "term": '"Drug Interactions"[MeSH Terms]', "datetype": "edat",
        "reldate": PUBMED_DAYS, "retmax": 9999, "retmode": "json", **key},
        pause=pause)["esearchresult"]["idlist"]
    docs = []
    for i in range(0, len(ids), 200):
        res = get_json(s, f"{PUBMED_EUTILS}/esummary.fcgi", {
            "db": "pubmed", "id": ",".join(ids[i:i + 200]), "retmode": "json", **key},
            pause=pause)["result"]
        docs += [res[u] for u in res.get("uids", [])]
    out = raw / "pubmed"
    out.mkdir(parents=True, exist_ok=True)
    (out / "summaries.json").write_text(json.dumps(docs))


def load(conn, raw: Path):
    docs = json.loads((raw / "pubmed" / "summaries.json").read_text())
    names = {r[0] for r in conn.execute("SELECT name FROM ingredients")}
    aliases = {r[0]: r[1] for r in conn.execute(
        "SELECT alias, name FROM synonyms WHERE kind IN ('international','uk')")}
    matcher = Matcher(names, aliases)
    import datetime as dt
    fetched = raw / "pubmed" / "summaries.json"
    # journals post-date issues, so "as of" is when the citations were fetched
    latest = dt.datetime.fromtimestamp(fetched.stat().st_mtime, dt.timezone.utc).strftime("%Y-%m-%d")
    for d in docs:
        pmid = str(d.get("uid"))
        title = d.get("title", "")
        date = d.get("sortpubdate", d.get("pubdate", ""))[:10].replace("/", "-")
        conn.execute("INSERT OR REPLACE INTO literature VALUES(?,?,?,?,?)",
                     (pmid, title, d.get("fulljournalname", d.get("source", "")), date,
                      f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"))
        for name in matcher.find(title):
            conn.execute("INSERT OR IGNORE INTO literature_ingredients VALUES(?,?)", (pmid, name))
    conn.commit()
    return len(docs), latest
