"""FDA's published examples of drugs that inhibit, induce or are substrates of
CYP enzymes and drug transporters. US Government work (public domain).

The page layout can change, so parsing is deliberately generic: every table
row is read as "enzyme | cell per role/strength column", and anything that
does not look like that is skipped and counted."""
from __future__ import annotations

import io
import re
from pathlib import Path

from .. import db
from ..config import FDA_CYP_URLS
from ..extract import norm_enzyme
from ..normalize import canonical, is_matchable

INFO = {
    "id": "fda_cyp",
    "name": "FDA examples of CYP and transporter interacting drugs",
    "publisher": "U.S. Food and Drug Administration",
    "url": FDA_CYP_URLS[0],
    "licence": "U.S. Government work, public domain",
}

_ENZ = re.compile(r"(CYP\s?\d[A-Z]\d{0,2}(?:/\d)?|P-?gp|BCRP|OATP1B[13]|OAT[13]|OCT2|MATE\S*)", re.I)


def fetch(raw: Path, s) -> None:
    out = raw / "fda_cyp"
    out.mkdir(parents=True, exist_ok=True)
    for i, url in enumerate(FDA_CYP_URLS):
        r = s.get(url, timeout=120)
        r.raise_for_status()
        (out / f"page{i}.html").write_text(r.text)
        (out / f"page{i}.url").write_text(url)


_ABBR = [("strg", "strong"), ("strong", "strong"), ("mod", "moderate"),
         ("moderate", "moderate"), ("wk", "weak"), ("weak", "weak"),
         ("sens", "sensitive"), ("sensitive", "sensitive")]


def _role_strength(text: str):
    h = text.lower()
    role = ("inhibitor" if re.search(r"inhibit|\binh\b", h) else
            "inducer" if re.search(r"induc|\bind\b", h) else
            "substrate" if re.search(r"substrate|\bsub\b", h) else None)
    strength = next((v for k, v in _ABBR if re.search(rf"\b{k}\b", h)), "any")
    if role == "substrate":
        strength = "sensitive" if "sens" in h and not re.search(r"\bmod", h) else \
            "moderate-sensitive" if "sens" in h else "any"
    return role, strength


_ENZ_TOKEN = re.compile(r"\b(CYP\s?)?(\d[A-Z]\d{0,2}(?:/\d)?)\b|"
                        r"(P-?gp|BCRP|OATP1B[13]|OAT[13]|OCT[12]|MATE-?2?-?K?1?)", re.I)


def _enzymes(cell: str) -> list[str]:
    out = []
    for m in _ENZ_TOKEN.finditer(cell):
        if m.group(2):
            out.append(norm_enzyme("CYP" + m.group(2)))
        elif m.group(3):
            out.append(norm_enzyme(m.group(3).rstrip(",")))
    return list(dict.fromkeys(out))


def _names(cell: str) -> list[str]:
    cell = re.sub(r"\([^)]*\)", " ", cell)          # drop notes in brackets
    out = []
    for part in re.split(r",|;|\n|\band\b", cell):
        part = re.sub(r"\s+[a-h]\d?$|\*+$|\d+$", "", part.strip())  # footnote markers
        name = canonical(part)
        if is_matchable(name) and not _ENZ.search(name) and len(name.split()) <= 4:
            out.append(name)
    return out


def _rows_drug_layout(t, cols, url):
    """FDA healthcare-professional table: one row per drug, each other cell
    like '2D6; 3A  weak  inhibitor'."""
    for _, row in t.iterrows():
        cells = ["" if str(v) == "nan" else str(v) for v in row.tolist()]
        drug = canonical(re.sub(r"\([^)]*\)", "", cells[0]))
        if not is_matchable(drug):
            continue
        for header, cell in zip(cols[1:], cells[1:]):
            if not cell.strip():
                continue
            role, strength = _role_strength(cell)
            h_role, h_strength = _role_strength(header)
            role = role or h_role
            strength = strength if strength != "any" else h_strength
            if not role:
                continue
            for enz in _enzymes(cell):
                yield drug, enz, role, strength, url


def _rows_enzyme_layout(t, cols, url):
    """Drug-development table: one row per enzyme, a cell of drugs per column."""
    col_roles = [_role_strength(c) for c in cols]
    for _, row in t.iterrows():
        cells = [str(v) for v in row.tolist()]
        enz = next((m.group(1) for c in cells[:2] if (m := _ENZ.search(c))), None)
        if not enz:
            continue
        enzyme = norm_enzyme(enz)
        for (role, strength), cell in zip(col_roles, cells):
            if not role or cell == "nan" or _ENZ.fullmatch(cell.strip()):
                continue
            for name in _names(cell):
                yield name, enzyme, role, strength, url


def load(conn, raw: Path):
    import pandas as pd

    folder = raw / "fda_cyp"
    count = 0
    for page in sorted(folder.glob("*.html")):
        url_file = page.with_suffix(".url")
        url = url_file.read_text() if url_file.exists() else INFO["url"]
        try:
            tables = pd.read_html(io.StringIO(page.read_text()))
        except ValueError:
            continue
        for t in tables:
            cols = [" ".join(str(x) for x in c) if isinstance(c, tuple) else str(c)
                    for c in t.columns]
            if not any(_role_strength(c)[0] for c in cols[1:]):
                continue
            drug_layout = re.search(r"drug|substance", cols[0], re.I) is not None
            rows = (_rows_drug_layout if drug_layout else _rows_enzyme_layout)(t, cols, url)
            for name, enzyme, role, strength, src in rows:
                conn.execute("INSERT INTO cyp_table VALUES(?,?,?,?,?)",
                             (name, enzyme, role, strength, src))
                db.add_ingredient(conn, name, "fda_cyp")
                count += 1
    # Remove duplicates produced by the two overlapping FDA pages.
    conn.execute("""DELETE FROM cyp_table WHERE rowid NOT IN (
        SELECT min(rowid) FROM cyp_table GROUP BY name, enzyme, role, strength)""")
    conn.commit()
    return count, ""
