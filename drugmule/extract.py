"""Find drug names and enzyme-class phrases inside official label text.

No AI model is involved: matching is exact, dictionary-based and
reproducible, and every hit keeps the sentence it came from so the verifier
(and the pharmacist) can check it against the source."""
from __future__ import annotations

import re

from .normalize import INTERNATIONAL_NAMES, canonical, fold, is_matchable

_SENT = re.compile(r"(?<=[.:\]])\s+(?=[A-Z0-9(•\-\[])|\s+(?=\d{1,2}\.\d{1,2}\s+[A-Z])|\n+|•")
# OTC "Drug Facts" panels run their headings together without punctuation.
_OTC_HEADINGS = re.compile(
    r"\s+(?=(?:When using this product|Stop use and ask a doctor|Ask a doctor or pharmacist before use"
    r"|Ask a doctor before use|Do not use|Keep out of reach|If pregnant or breast-feeding"
    r"|Directions|Other information|Inactive ingredients)\b)")
# Lead-ins that introduce the next line ("Ask a doctor before use if you are:")
_LEADIN = re.compile(r"(:|\bif you are|\bif you have|\bbefore use if|\bdo not use|\bif you)\s*$",
                     re.I)
_ABBREV = re.compile(r"(?:\b(?:St|Sr|Dr|No|Nos|vs|approx|Fig|Figs|Ref|al|etc|Inc|Ltd|Co|mg|mcg|min|max)"
                     r"|\be\.g|\bi\.e|\bU\.S|\bcf)\.$", re.I)
_HEADING = re.compile(r"^\(?\d+(\.\d+)*\)?\s+[^.]{0,70}\.?$")
_WORD = re.compile(r"[a-z0-9][a-z0-9'\-.]*[a-z0-9]|[a-z0-9]")

SIGNALS = ["contraindicated", "avoid", "adjust", "monitor", "caution", "mentioned"]
SIGNAL_RANK = {s: i for i, s in enumerate(SIGNALS)}
_SIGNAL_PATTERNS = [
    ("contraindicated", re.compile(r"\bcontraindicat", re.I)),
    ("avoid", re.compile(
        r"\bavoid\b|\bdo not (co-?administer|use|take|combine)|\bnot recommended"
        r"|\bshould not be (used|co-?administered|taken|combined)|\bmust not\b"
        r"|\bdiscontinue (the )?(consumption|use|intake) of|\bdo not (drink|consume)", re.I)),
    ("adjust", re.compile(
        r"\b(reduce|decrease|lower|increase|adjust|limit)\w*\s+(the\s+)?(\w+\s+)?(dose|dosage)"
        r"|\bdose (adjustment|reduction|modification)|\bdo not exceed|\bmaximum (daily )?dose", re.I)),
    ("monitor", re.compile(r"\bmonitor|\bmeasure .{0,30}(levels?|concentrations?|inr)\b"
                           r"|\bask a doctor or pharmacist", re.I)),
    ("caution", re.compile(
        r"\bcaution|\buse with care|\bincreas\w* (the )?risk|\brisk of|\brisk (is|was|may be) increased"
        r"|\bserotonin syndrome"
        r"|\bmay (increase|potentiate|enhance|reduce|decrease)", re.I)),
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


_XREF = re.compile(r"[\[(]\s*see\b[^\])]*[\])]?|\(\s*\d+(\.\d+)*\s*\)", re.I)


def strip_refs(text: str) -> str:
    """Remove label cross-references such as '[see Contraindications (4)]'
    or '( 5.1 )': they name sections, they are not advice."""
    return _XREF.sub(" ", text)


def signal_of(sentence: str) -> str:
    sentence = strip_refs(sentence)
    for name, pat in _SIGNAL_PATTERNS:
        if pat.search(sentence):
            return name
    return "mentioned"


NEAR_CHARS = 220  # an action word must be this close to one of the drugs


def signal_near(sentence: str, names: list[str]) -> str:
    """The action word closest to the drug names in the sentence, if it is
    within NEAR_CHARS. Long sentences and flattened label tables often name
    several drugs with different advice; this stops 'contraindicated' meant
    for drug X being credited to drug Y."""
    low = fold(strip_refs(sentence))
    spots = [m.start() for n in names if n
             for m in re.finditer(r"(?<![a-z0-9])" + re.escape(fold(n)) + r"(?![a-z0-9])", low)]
    if not spots:
        return signal_of(sentence)
    best = None  # (distance, rank, name)
    for rank, (name, pat) in enumerate(_SIGNAL_PATTERNS):
        for m in pat.finditer(low):
            d = min(abs(m.start() - p) for p in spots)
            if d <= NEAR_CHARS and (best is None or (d, rank) < best[:2]):
                best = (d, rank, name)
    return best[2] if best else "mentioned"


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
    parts = [q for p in _SENT.split(text) if p for q in _OTC_HEADINGS.split(p)]
    for part in parts:
        part = (part or "").strip()
        if len(part) <= 3:
            continue
        if out and not carry and _ABBREV.search(out[-1]):
            out[-1] = out[-1] + " " + part  # "St. John's wort", "e.g. ketoconazole"
            continue
        if _HEADING.match(part) or (len(part) < 120 and _LEADIN.search(part)):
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
                self.lookup[tuple(_WORD.findall(n))] = n
        for alias, target in {**INTERNATIONAL_NAMES, **(aliases or {})}.items():
            target = canonical(target)
            if is_matchable(alias) and target in names:
                self.lookup.setdefault(tuple(_WORD.findall(fold(alias))), target)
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


QUOTE_MAX = 700


def window(quote: str, words: str, size: int = QUOTE_MAX) -> str:
    """Cut a long sentence to `size` characters around the drug name, so
    the name is always inside the quote. Cuts are marked with '…'."""
    if len(quote) <= size:
        return quote
    m = re.search(re.escape(words.split()[0]), quote, re.I)
    centre = m.start() if m else 0
    start = max(0, min(centre - size // 2, len(quote) - size))
    end = start + size
    return ("…" if start else "") + quote[start:end] + ("…" if end < len(quote) else "")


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
                and len(sents[i + 1]) < 300 and not _OTC_HEADINGS.match(" " + sents[i + 1]):
            quote = sent + " " + sents[i + 1]
        for obj, matched in found.items():
            yield ("direct", obj, window(quote, matched), signal_near(quote, [matched]),
                   matched)
        for enzyme, role, strength in classes:
            yield ("class", enzyme, role, strength, quote[:QUOTE_MAX], signal_of(quote))
