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
from .extract import _WORD, SIGNAL_RANK, class_phrases, signal_near, strongest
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
    """Word-sequence match, using the same tokens as the extractor, so
    'St. John's wort' and 'St John's wort' compare equal but 'erythromycin'
    never matches 'clarithromycin'."""
    want = _WORD.findall(fold(words))
    have = _WORD.findall(fold(text))
    n = len(want)
    return n > 0 and any(have[i:i + n] == want for i in range(len(have) - n + 1))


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
    def squash(x: str) -> str:
        # letters and digits only: bullets, spacing and line breaks lost when
        # the label was split into sentences do not matter; words do
        return re.sub(r"[^a-z0-9]+", "", fold(x))
    # every piece of the quote (split at '…' cuts) must appear in the source
    pieces = [squash(p) for p in quote.split("…") if squash(p)]
    if have_text and not any(all(p in squash(t) for p in pieces) for t in full_texts):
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
    direct = [f for f in findings if f["type"] == "label" and not f.get("combination_only")]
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
    mechanism = [f for f in findings if f.get("mechanism") and not f.get("combination_only")]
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


SHOW_MAX = 15


def _merge_duplicates(findings: list[dict]) -> list[dict]:
    """Many labels (generics, OTC brands) say the same thing with trivial
    differences. Merge findings whose wording matches letter for letter."""
    merged: dict[tuple, dict] = {}
    for f in findings:
        key = (f["type"], f["subject"], f["section"], f["signal"],
               re.sub(r"[^a-z0-9]+", "", fold(f["quote"])))
        if key in merged:
            have = {lab["set_id"] for lab in merged[key]["labels"]}
            merged[key]["labels"] += [lab for lab in f["labels"] if lab["set_id"] not in have]
        else:
            merged[key] = f
    return list(merged.values())


def verify_pair(conn, a: str, b: str, show: int = SHOW_MAX) -> dict:
    raw = query.direct_findings(conn, a, b) + query.class_findings(conn, a, b)
    verified, rejected = [], []
    for f in raw:
        fails = _check_evidence(conn, f)
        warnings = []
        newest = max((lab["effective_date"] for lab in f["labels"]), default="")
        age = _years_old(newest)
        if age and age > LABEL_AGE_WARN_YEARS:
            warnings.append(f"newest supporting label is {age:.0f} years old")
        # Combination products (e.g. oxycodone + acetaminophen) carry one label
        # for several drugs; a sentence there may be about the other ingredient.
        f["combination_only"] = bool(f["labels"]) and all(
            " + " in (lab.get("ingredients") or "") for lab in f["labels"])
        if f["combination_only"]:
            warnings.append(f"found only in combination-product labels "
                            f"({f['labels'][0].get('ingredients')}); the statement may be "
                            f"about another ingredient")
        f.pop("hashes", None)
        f["checks"] = {"quote_in_source": not any("quoted" in x for x in fails),
                       "names_in_quote": not any("named" in x or "class" in x for x in fails),
                       "label_belongs_to_drug": not any("carries" in x for x in fails)}
        # Re-derive the action word independently: it must sit next to one of
        # the two drugs, not next to some other drug in the same sentence.
        if f["type"] == "label":
            names = [f["matched"]]
            near = signal_near(f["quote"], names)
            if SIGNAL_RANK.get(near, 9) > SIGNAL_RANK.get(f["signal"], 9):
                warnings.append(f"the word behind '{f['signal']}' is not next to these drugs "
                                f"in the sentence and may refer to another medicine; "
                                f"shown as '{near}'")
                f["signal"] = near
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
    solid = [v for v in verified if v["type"] == "label" and not v["combination_only"]]
    for f in verified:
        if f["combination_only"] or (f["type"] == "mechanism" and not solid):
            f["level"] = "inferred"
        elif cor["independent"]:
            f["level"] = "cross-referenced"
        else:
            f["level"] = "single-source"
    verified = _merge_duplicates(verified)
    order = ["cross-referenced", "single-source", "inferred"]
    verified.sort(key=lambda f: (order.index(f["level"]), SIGNAL_RANK.get(f["signal"], 9),
                                 -len(f["labels"])))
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
    for f in verified:
        f["label_count"] = len(f["labels"])
        f["labels"] = f["labels"][:5]  # newest five; the count says how many in all
    return {"pair": [a, b], "signal": signal, "verification": best, "summary": summary,
            "findings": verified[:show], "findings_total": len(verified),
            "rejected": rejected[:20], "rejected_total": len(rejected), "corroboration": {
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
