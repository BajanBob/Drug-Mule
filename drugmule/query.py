"""Read-side engine: resolve names, gather raw findings for a pair of drugs.
Pure standard library so it runs on Windows, Android and servers alike.
Raw findings are never shown directly — they go through verify.py first."""
from __future__ import annotations

import sqlite3
from itertools import combinations

from .normalize import canonical, fold

STRENGTH_RANK = {"weak": 1, "moderate": 2, "strong": 3}
DAILYMED = "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="


def resolve(conn: sqlite3.Connection, text: str) -> dict:
    raw = fold(text)
    c = canonical(text)
    if conn.execute("SELECT 1 FROM ingredients WHERE name=?", (c,)).fetchone():
        via = "exact" if c == raw else "international name" if raw != c else "exact"
        return {"input": text, "name": c, "via": via, "known": True, "candidates": []}
    row = conn.execute("SELECT name, kind FROM synonyms WHERE alias IN (?,?) "
                       "ORDER BY kind='international' DESC LIMIT 1", (raw, c)).fetchone()
    if row:
        return {"input": text, "name": row["name"], "via": f"{row['kind']} name",
                "known": True, "candidates": []}
    cands = [r[0] for r in conn.execute(
        "SELECT name FROM ingredients WHERE name LIKE ? ORDER BY length(name) LIMIT 8",
        (c[:5] + "%",))]
    return {"input": text, "name": None, "via": None, "known": False, "candidates": cands}


def suggest(conn, prefix: str, limit: int = 12) -> list[dict]:
    p = fold(prefix)
    if len(p) < 2:
        return []
    rows = conn.execute(
        """SELECT * FROM (
             SELECT name AS label, name, 'ingredient' AS kind FROM ingredients WHERE name LIKE ?1
             UNION SELECT alias, name, kind FROM synonyms WHERE alias LIKE ?1)
           ORDER BY length(label), label LIMIT ?2""", (p + "%", limit)).fetchall()
    return [dict(r) for r in rows]


def _labels_bulk(conn, hashes: set[str], subjects: tuple[str, ...]) -> dict:
    """All labels for many (hash, section, subject) keys in one query."""
    out: dict[tuple, list] = {}
    hashes = list(hashes)
    for i in range(0, len(hashes), 800):
        chunk = hashes[i:i + 800]
        rows = conn.execute(
            f"""SELECT DISTINCT ls.hash, ls.section, li.name AS subject, l.set_id, l.title,
                       l.manufacturer, l.effective_date,
                       (SELECT group_concat(x.name, ' + ') FROM label_ingredients x
                        WHERE x.set_id = l.set_id) AS ingredients
                FROM label_sections ls JOIN labels l ON l.set_id = ls.set_id
                JOIN label_ingredients li ON li.set_id = ls.set_id
                WHERE ls.hash IN ({','.join('?' * len(chunk))})
                  AND li.name IN ({','.join('?' * len(subjects))})""",
            (*chunk, *subjects)).fetchall()
        for r in rows:
            out.setdefault((r["hash"], r["section"], r["subject"]), []).append(
                {"set_id": r["set_id"], "title": r["title"], "manufacturer": r["manufacturer"],
                 "effective_date": r["effective_date"], "hash": r["hash"],
                 "ingredients": r["ingredients"],
                 "url": DAILYMED + r["set_id"]})
    return out


def _attach_labels(conn, findings: list[dict]) -> list[dict]:
    if not findings:
        return findings
    subjects = tuple({f["subject"] for f in findings})
    bulk = _labels_bulk(conn, {h for f in findings for h in f["hashes"]}, subjects)
    for f in findings:
        labs = {lab["set_id"]: lab for h in f["hashes"]
                for lab in bulk.get((h, f["section"], f["subject"]), [])}
        f["labels"] = sorted(labs.values(), key=lambda x: x["effective_date"] or "",
                             reverse=True)
    return findings


def direct_findings(conn, a: str, b: str) -> list[dict]:
    rows = conn.execute(
        """SELECT m.subject, m.object, m.section, m.signal, m.matched, m.snippet_id,
                  s.text AS snippet, group_concat(DISTINCT m.hash) AS hashes
           FROM mentions m JOIN snippets s ON s.id = m.snippet_id
           WHERE (m.subject=? AND m.object=?) OR (m.subject=? AND m.object=?)
           GROUP BY m.subject, m.object, m.section, m.snippet_id""", (a, b, b, a)).fetchall()
    return _attach_labels(conn, [{
        "type": "label", "source": "FDA drug label", "subject": r["subject"],
        "object": r["object"], "section": r["section"], "signal": r["signal"],
        "matched": r["matched"], "quote": r["snippet"], "hashes": r["hashes"].split(",")}
        for r in rows])


def class_findings(conn, a: str, b: str) -> list[dict]:
    out = []
    for subj, other in ((a, b), (b, a)):
        rows = conn.execute(
            """SELECT cm.section, cm.enzyme, cm.role, cm.strength AS label_strength,
                      cm.signal, s.text AS snippet, ct.strength AS table_strength,
                      ct.source_url, group_concat(DISTINCT cm.hash) AS hashes
               FROM class_mentions cm JOIN snippets s ON s.id = cm.snippet_id
               JOIN cyp_table ct ON ct.enzyme = cm.enzyme AND ct.role = cm.role
               WHERE cm.subject = ? AND ct.name = ?
               GROUP BY cm.section, cm.enzyme, cm.role, cm.snippet_id""",
            (subj, other)).fetchall()
        for r in rows:
            need = STRENGTH_RANK.get(r["label_strength"], 0)
            have = STRENGTH_RANK.get(r["table_strength"], 0)
            if need and have and have < need:
                continue  # label warns about strong inhibitors; this drug is weaker
            hashes = r["hashes"].split(",")
            out.append({
                "type": "mechanism", "source": "FDA label + FDA CYP/transporter table",
                "subject": subj, "object": other, "section": r["section"],
                "signal": r["signal"], "quote": r["snippet"], "hashes": hashes,
                "mechanism": f"{other} is listed by FDA as a {r['table_strength']} "
                             f"{r['enzyme']} {r['role']}; the {subj} label refers to "
                             f"{r['label_strength'] if r['label_strength'] != 'any' else ''} "
                             f"{r['enzyme']} {r['role']}s.".replace("  ", " "),
                "enzyme": r["enzyme"], "role": r["role"], "table_url": r["source_url"]})
    return _attach_labels(conn, out)


def notices(conn, a: str, b: str | None = None) -> list[dict]:
    if b:
        sql = """SELECT n.* FROM notices n WHERE n.id IN
                 (SELECT id FROM notice_ingredients WHERE name=? INTERSECT
                  SELECT id FROM notice_ingredients WHERE name=?) ORDER BY published DESC"""
        args = (a, b)
    else:
        sql = """SELECT n.* FROM notices n JOIN notice_ingredients ni ON ni.id=n.id
                 WHERE ni.name=? ORDER BY published DESC LIMIT 25"""
        args = (a,)
    return [{k: r[k] for k in ("id", "source", "kind", "title", "summary", "url", "published")}
            for r in conn.execute(sql, args)]


def literature(conn, a: str, b: str | None = None, limit: int = 15) -> list[dict]:
    if b:
        sql = """SELECT l.* FROM literature l WHERE l.pmid IN
                 (SELECT pmid FROM literature_ingredients WHERE name=? INTERSECT
                  SELECT pmid FROM literature_ingredients WHERE name=?)
                 ORDER BY pubdate DESC LIMIT ?"""
        args = (a, b, limit)
    else:
        sql = """SELECT l.* FROM literature l JOIN literature_ingredients li ON li.pmid=l.pmid
                 WHERE li.name=? ORDER BY pubdate DESC LIMIT ?"""
        args = (a, limit)
    return [dict(r) for r in conn.execute(sql, args)]


def ema_products(conn, name: str) -> list[dict]:
    return [dict(r) for r in conn.execute(
        """SELECT e.* FROM ema_medicines e JOIN ema_ingredients ei
           ON ei.product_number = e.product_number WHERE ei.name=? LIMIT 10""", (name,))]


def sources_status(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id")]


def meta(conn) -> dict:
    return {r[0]: r[1] for r in conn.execute("SELECT key, value FROM meta")}


def drug_profile(conn, name: str) -> dict:
    labels = [dict(r) for r in conn.execute(
        """SELECT l.set_id, l.title, l.manufacturer, l.effective_date FROM labels l
           JOIN label_ingredients li ON li.set_id=l.set_id WHERE li.name=?
           ORDER BY l.effective_date DESC LIMIT 20""", (name,))]
    for lab in labels:
        lab["url"] = DAILYMED + lab["set_id"]
    partners = [dict(r) for r in conn.execute(
        """SELECT other AS name, min(rank) AS rank, count(*) AS n FROM (
             SELECT object AS other, CASE signal WHEN 'contraindicated' THEN 0 WHEN 'avoid'
               THEN 1 WHEN 'adjust' THEN 2 WHEN 'monitor' THEN 3 WHEN 'caution' THEN 4 ELSE 5 END AS rank
             FROM mentions WHERE subject=?
             UNION ALL
             SELECT subject, CASE signal WHEN 'contraindicated' THEN 0 WHEN 'avoid'
               THEN 1 WHEN 'adjust' THEN 2 WHEN 'monitor' THEN 3 WHEN 'caution' THEN 4 ELSE 5 END
             FROM mentions WHERE object=?)
           GROUP BY other ORDER BY rank, n DESC LIMIT 200""", (name, name))]
    cyp = [dict(r) for r in conn.execute(
        "SELECT enzyme, role, strength, source_url FROM cyp_table WHERE name=?", (name,))]
    return {"name": name, "labels": labels, "interacts_with": partners, "cyp": cyp,
            "notices": notices(conn, name), "literature": literature(conn, name, limit=10),
            "ema": ema_products(conn, name)}


def fulltext(conn, q: str, limit: int = 30) -> list[dict]:
    terms = " ".join(f'"{t}"' for t in fold(q).split() if t)
    if not terms:
        return []
    rows = conn.execute(
        """SELECT kind, ref, title, snippet(search_fts, 3, '[', ']', ' … ', 24) AS snip
           FROM search_fts WHERE search_fts MATCH ? ORDER BY rank LIMIT ?""",
        (terms, limit)).fetchall()
    return [dict(r) for r in rows]


def pairs(names: list[str]):
    return list(combinations(dict.fromkeys(names), 2))
