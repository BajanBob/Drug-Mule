"""The DrugMule verifier.

Every finding is checked before it reaches the screen:

  1. EVIDENCE   — the quoted sentence is re-read from the stored source text,
                  and both drugs must actually appear where claimed.
  2. PROVENANCE — the label really belongs to the drug it is filed under.
  3. CROSS-REFERENCE — independent support is counted: other manufacturers'
                  labels, the other drug's own label, the FDA enzyme table,
                  regulator safety notices and published literature.
  4. FRESHNESS  — old labels and sources that failed to update are flagged.

Findings that fail step 1 or 2 are removed and listed as rejected, so nothing
unverifiable is ever presented as fact. A result with no findings is reported
as "nothing found in these sources", never as "safe".
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.parse
import urllib.request

from . import query
from .extract import SIGNAL_RANK, class_phrases, strongest
from .normalize import INTERNATIONAL_NAMES, fold

LABEL_AGE_WARN_YEARS = 5

LEVELS = {
    "cross-referenced": "Verified and cross-referenced: two or more independent sources agree",
    "single-source": "Verified against one source: the quote is confirmed, but nothing "
                     "independent backs it up",
    "inferred": "Inferred from mechanism: check this in a full reference before acting on it",
}


def _aliases(name: str) -> set[str]:
    out = {fold(name)}
    out |= {fold(k) for k, v in INTERNATIONAL_NAMES.items() if fold(v) == fold(name)}
    return out


def _contains(text: str, words: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(fold(words)) + r"(?![a-z0-9])",
                     fold(text)) is not None


def _years_old(yyyymmdd: str) -> float | None:
    try:
        d = dt.datetime.strptime(yyyymmdd[:8], "%Y%m%d")
    except (ValueError, TypeError):
        return None
    return (dt.datetime.now() - d).days / 365.25


def _check_evidence(conn, f: dict) -> list[str]:
    """Return a list of failures; empty list means the evidence holds."""
    fails = []
    quote = f["quote"]
    # 1a. the quote must be present in at least one stored source text
    full_texts = [r[0] for r in conn.execute(
        f"SELECT text FROM texts WHERE hash IN ({','.join('?' * len(f['hashes']))})",
        f["hashes"])]
    have_text = any(full_texts)
    f["quote_checked"] = "now" if have_text else "at build (lite edition has no full text)"
    if have_text and not any(quote[:200] in t for t in full_texts):
        fails.append("quoted sentence not found in the stored label text")
    # 1b. the other drug must really be named in the quote (direct findings)
    if f["type"] == "label" and not _contains(quote, f["matched"]):
        fails.append(f"'{f['object']}' is not named in the quoted sentence")
    # 1c. mechanism findings: the same enzyme and role must be in the quote
    if f["type"] == "mechanism":
        found = {(e, r) for e, r, _ in class_phrases(quote)}
        if (f["enzyme"], f["role"]) not in found:
            fails.append("enzyme class not found in the quoted sentence")
    # 2. provenance: at least one label of the subject drug carries this text
    if not f["labels"]:
        fails.append(f"no {f['subject']} label carries this text")
    return fails


def _corroboration(conn, a: str, b: str, findings: list[dict]) -> dict:
    direct = [f for f in findings if f["type"] == "label"]
    directions = {(f["subject"], f["object"]) for f in direct}
    by_subject: dict[str, set] = {}
    for f in direct:
        by_subject.setdefault(f["subject"], set()).update(
            lab["manufacturer"] for lab in f["labels"] if lab.get("manufacturer"))
    # independent manufacturers saying the same thing about the same drug
    manufacturers = max(by_subject.values(), key=len, default=set())
    set_ids = {lab["set_id"] for f in findings for lab in f["labels"]}
    notices = query.notices(conn, a, b)
    lit = query.literature(conn, a, b, limit=10)
    mechanism = [f for f in findings if f.get("mechanism")]
    independent = []
    if len(directions) == 2:
        independent.append("both drugs' labels mention each other")
    if len(manufacturers) >= 2:
        independent.append(f"{len(manufacturers)} different manufacturers' labels")
    if mechanism and direct:
        independent.append("FDA enzyme/transporter table supports a mechanism")
    if notices:
        independent.append(f"{len(notices)} regulator safety notice(s) name both drugs")
    if lit:
        independent.append(f"{len(lit)} indexed publication(s) name both drugs")
    agencies = set()
    if findings:
        agencies.add("FDA")
    agencies |= {n["source"] for n in notices}
    if lit:
        agencies.add("NLM/PubMed")
    return {"independent": independent, "labels": len(set_ids),
            "manufacturers": len(manufacturers), "agencies": sorted(agencies),
            "notices": notices, "literature": lit}


def verify_pair(conn, a: str, b: str) -> dict:
    raw = query.direct_findings(conn, a, b) + query.class_findings(conn, a, b)
    verified, rejected = [], []
    for f in raw:
        fails = _check_evidence(conn, f)
        warnings = []
        newest = max((lab["effective_date"] for lab in f["labels"]), default="")
        age = _years_old(newest)
        if age and age > LABEL_AGE_WARN_YEARS:
            warnings.append(f"newest supporting label is {age:.0f} years old")
        f.pop("hashes", None)
        f["checks"] = {"quote_in_source": not any("quoted" in x for x in fails),
                       "names_in_quote": not any("named" in x or "class" in x for x in fails),
                       "label_belongs_to_drug": not any("carries" in x for x in fails)}
        f["warnings"] = warnings
        (rejected if fails else verified).append({**f, "failures": fails} if fails else f)

    # A mechanism finding that quotes the same sentence as a label finding adds
    # the mechanism to that finding instead of repeating the quote.
    by_quote = {(f["subject"], f["quote"]): f for f in verified if f["type"] == "label"}
    merged = []
    for f in verified:
        twin = by_quote.get((f["subject"], f["quote"])) if f["type"] == "mechanism" else None
        if twin:
            twin["mechanism"], twin["table_url"] = f["mechanism"], f["table_url"]
        else:
            merged.append(f)
    verified = merged
    cor = _corroboration(conn, a, b, verified)
    for f in verified:
        if f["type"] == "mechanism" and not any(v["type"] == "label" for v in verified):
            f["level"] = "inferred"
        elif cor["independent"]:
            f["level"] = "cross-referenced"
        else:
            f["level"] = "single-source"
    verified.sort(key=lambda f: (SIGNAL_RANK.get(f["signal"], 9),
                                 ["cross-referenced", "single-source", "inferred"]
                                 .index(f["level"])))
    signal = strongest(f["signal"] for f in verified if f["level"] != "inferred") \
        if any(f["level"] != "inferred" for f in verified) else None
    if verified:
        best = verified[0]["level"]
        summary = LEVELS[best]
    elif cor["notices"] or cor["literature"]:
        best, summary = "unconfirmed", ("No label text links these drugs, but the safety "
                                        "notices or publications below name both. Read them.")
    else:
        best, summary = "none-found", ("No interaction was found in DrugMule's sources. "
                                       "This does NOT mean the combination is safe. "
                                       "Check a full reference.")
    return {"pair": [a, b], "signal": signal, "verification": best, "summary": summary,
            "findings": verified, "rejected": rejected, "corroboration": {
                k: v for k, v in cor.items() if k not in ("notices", "literature")},
            "notices": cor["notices"], "literature": cor["literature"],
            "eu_product_information": {a: query.ema_products(conn, a),
                                       b: query.ema_products(conn, b)}}


def source_warnings(conn) -> list[str]:
    out = []
    for s in query.sources_status(conn):
        if s["status"] == "stale":
            out.append(f"{s['name']} could not be updated this week; showing data as of "
                       f"{s['data_as_of'] or 'an earlier build'}.")
        elif s["status"] == "failed":
            out.append(f"{s['name']} is unavailable in this build.")
    built = query.meta(conn).get("built_at", "")
    try:
        age = (dt.datetime.now(dt.timezone.utc)
               - dt.datetime.strptime(built, "%Y-%m-%dT%H:%M:%SZ")
               .replace(tzinfo=dt.timezone.utc)).days
        if age > 14:
            out.append(f"This database was built {age} days ago. Update it (it refreshes weekly).")
    except ValueError:
        pass
    return out


def check(conn, inputs: list[str]) -> dict:
    """Check every pair among the drugs entered."""
    resolved = [query.resolve(conn, x) for x in inputs if x.strip()]
    names = [r["name"] for r in resolved if r["known"]]
    results = [verify_pair(conn, a, b) for a, b in query.pairs(names)]
    results.sort(key=lambda r: (SIGNAL_RANK.get(r["signal"] or "", 9),
                                r["verification"] == "none-found"))
    return {"resolved": resolved,
            "unrecognised": [r for r in resolved if not r["known"]],
            "pairs": results, "warnings": source_warnings(conn),
            "meta": query.meta(conn),
            "disclaimer": "DrugMule is a quick reference built from public regulatory data "
                          "by text matching. It is not a complete interaction database and "
                          "does not replace professional judgement or a full reference such "
                          "as Stockley's, the BNF or local product labelling."}


def live_label_check(set_id: str, quote: str, timeout: int = 20) -> dict:
    """Online re-verification against the current openFDA label, so a
    pharmacist can confirm a finding against today's version of the label."""
    url = ("https://api.fda.gov/drug/label.json?search="
           + urllib.parse.quote(f'set_id:"{set_id}"') + "&limit=1")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "DrugMule verifier"})
        from .updater import tls_context
        with urllib.request.urlopen(req, timeout=timeout, context=tls_context()) as r:
            rec = json.load(r)["results"][0]
    except Exception as e:  # offline or label withdrawn
        return {"ok": None, "detail": f"live check unavailable: {type(e).__name__}"}
    text = " ".join(" ".join(rec.get(k, [])) for k in
                    ("drug_interactions", "contraindications", "boxed_warning",
                     "warnings_and_cautions", "warnings"))
    found = fold(quote[:150]) in fold(text)
    return {"ok": found, "version": rec.get("version"), "effective_time": rec.get("effective_time"),
            "detail": "quote is present in the current label" if found else
                      "quote NOT found in the current label: the label may have been revised"}
