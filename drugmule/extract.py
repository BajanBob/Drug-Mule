"""Find drug names and enzyme-class phrases inside official label text.

No AI model is involved: matching is exact, dictionary-based and
reproducible, and every hit keeps the sentence it came from so the verifier
(and the pharmacist) can check it against the source."""
from __future__ import annotations

import re

from .normalize import INTERNATIONAL_NAMES, canonical, fold, is_matchable

_SENT = re.compile(r"(?<=[.:])\s+(?=[A-Z0-9(•\-])|\n+|•")
_HEADING = re.compile(r"^\(?\d+(\.\d+)*\)?\s+[^.]{0,70}\.?$")
_WORD = re.compile(r"[a-z0-9][a-z0-9'\-.]*[a-z0-9]|[a-z0-9]")

SIGNALS = ["contraindicated", "avoid", "adjust", "monitor", "mentioned"]
SIGNAL_RANK = {s: i for i, s in enumerate(SIGNALS)}
_SIGNAL_PATTERNS = [
    ("contraindicated", re.compile(r"\bcontraindicat", re.I)),
    ("avoid", re.compile(
        r"\bavoid\b|\bdo not (co-?administer|use|take|combine)|\bnot recommended"
        r"|\bshould not be (used|co-?administered|taken|combined)|\bmust not\b", re.I)),
    ("adjust", re.compile(
        r"\b(reduce|decrease|lower|increase|adjust|limit)\w*\s+(the\s+)?(\w+\s+)?(dose|dosage)"
        r"|\bdose (adjustment|reduction|modification)|\bdo not exceed|\bmaximum (daily )?dose", re.I)),
    ("monitor", re.compile(r"\bmonitor|\bmeasure .{0,30}(levels?|concentrations?|inr)\b"
                           r"|\bask a doctor or pharmacist", re.I)),
]

_ENZYME = (r"(CYP\s?\d[A-Z]\d{0,2}(?:/\d)?|P-?gp|P-glycoprotein|BCRP|OATP1B[13]"
           r"|OATP1B1/1B3|OAT[13]|OCT2|MATE[12]?-?K?|UGT1A1)")
_CLASS = re.compile(
    r"\b(?:(strong|moderate|weak|potent)(?:\s+(?:or|and|to|/)\s+(?:strong|moderate|weak))?\s+)?"
    + _ENZYME + r"\s+(inhibitors?|inducers?|substrates?)", re.I)


# Same idea, written the other way round: "inhibitors of CYP2C9".
_CLASS_OF = re.compile(
    r"\b(?:(strong|moderate|weak|potent)\s+)?(inhibitors?|inducers?|substrates?)\s+of\s+"
    + _ENZYME, re.I)


def class_phrases(sentence: str):
    """Yield (enzyme, role, strength) for every enzyme-class phrase."""
    for m in _CLASS.finditer(sentence):
        yield (norm_enzyme(m.group(2)), norm_role(m.group(3)),
               (m.group(1) or "any").lower().replace("potent", "strong"))
    for m in _CLASS_OF.finditer(sentence):
        yield (norm_enzyme(m.group(3)), norm_role(m.group(2)),
               (m.group(1) or "any").lower().replace("potent", "strong"))


def signal_of(sentence: str) -> str:
    for name, pat in _SIGNAL_PATTERNS:
        if pat.search(sentence):
            return name
    return "mentioned"


def strongest(signals) -> str:
    sigs = [s for s in signals if s]
    return min(sigs, key=lambda s: SIGNAL_RANK.get(s, 99)) if sigs else "mentioned"


def norm_enzyme(e: str) -> str:
    e = e.upper().replace(" ", "")
    if e in ("PGP", "P-GP", "P-GLYCOPROTEIN"):
        return "P-GP"
    if e.startswith("CYP3A"):
        return "CYP3A"  # FDA groups CYP3A4/5 together
    return e


def norm_role(r: str) -> str:
    r = r.lower().rstrip("s")
    return {"inhibitor": "inhibitor", "inducer": "inducer", "substrate": "substrate"}[r]


def sentences(text: str) -> list[str]:
    """Split label text into sentences, keeping numbered headings such as
    '7.2 Amlodipine.' attached to the sentence that follows them."""
    out, carry = [], ""
    for part in _SENT.split(text):
        part = (part or "").strip()
        if len(part) <= 3:
            continue
        if _HEADING.match(part):
            carry += part + " "
            continue
        out.append(carry + part)
        carry = ""
    if carry.strip():
        out.append(carry.strip())
    return out


class Matcher:
    """Finds known ingredient names (1–4 word phrases) in free text."""

    def __init__(self, names: set[str], aliases: dict[str, str] | None = None):
        self.lookup: dict[tuple, str] = {}
        for n in names:
            if is_matchable(n):
                self.lookup[tuple(n.split())] = n
        for alias, target in {**INTERNATIONAL_NAMES, **(aliases or {})}.items():
            target = canonical(target)
            if is_matchable(alias) and target in names:
                self.lookup.setdefault(tuple(alias.split()), target)
        self.max_len = max((len(k) for k in self.lookup), default=1)

    def find(self, text: str) -> dict[str, str]:
        """Return {canonical name: the words actually matched}."""
        toks = _WORD.findall(fold(text))
        hits: dict[str, str] = {}
        i = 0
        while i < len(toks):
            for L in range(min(self.max_len, len(toks) - i), 0, -1):
                key = tuple(toks[i:i + L])
                if key in self.lookup:
                    hits.setdefault(self.lookup[key], " ".join(key))
                    i += L - 1
                    break
            i += 1
        return hits


def scan_section(text: str, subjects: list[str], matcher: Matcher):
    """Yield ('direct', object, snippet, signal, matched) and
    ('class', enzyme, role, strength, snippet, signal) records.

    The action word often sits in the next sentence ("...increase bleeding
    risk. Avoid concomitant use."), so when the next sentence names no other
    drug it is read together with this one."""
    subj = set(subjects)
    sents = sentences(text)
    hits = [matcher.find(x) for x in sents]
    for i, sent in enumerate(sents):
        found = {o: m for o, m in hits[i].items() if o not in subj}
        classes = list(dict.fromkeys(class_phrases(sent)))
        if not found and not classes:
            continue
        quote = sent
        if i + 1 < len(sents) and not hits[i + 1] and signal_of(sent) == "mentioned" \
                and len(sents[i + 1]) < 300:
            quote = sent + " " + sents[i + 1]
        sig = signal_of(quote)
        for obj, matched in found.items():
            yield ("direct", obj, quote[:700], sig, matched)
        for enzyme, role, strength in classes:
            yield ("class", enzyme, role, strength, quote[:700], sig)
