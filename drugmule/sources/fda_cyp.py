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


def _role_strength(header: str):
    h = header.lower()
    role = ("inhibitor" if "inhibit" in h else "inducer" if "induc" in h
            else "substrate" if "substrate" in h else None)
    strength = next((w for w in ("strong", "moderate", "weak", "sensitive") if w in h), "any")
    if strength == "sensitive":
        strength = "moderate" if "moderate" in h else "sensitive"
    return role, strength


def _names(cell: str) -> list[str]:
    cell = re.sub(r"\([^)]*\)", " ", cell)          # drop notes in brackets
    out = []
    for part in re.split(r",|;|\n|\band\b", cell):
        part = re.sub(r"\s+[a-h]\d?$|\*+$|\d+$", "", part.strip())  # footnote markers
        name = canonical(part)
        if is_matchable(name) and not _ENZ.search(name) and len(name.split()) <= 4:
            out.append(name)
    return out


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
            col_roles = [_role_strength(c) for c in cols]
            if not any(r for r, _ in col_roles):
                continue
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
                        conn.execute("INSERT INTO cyp_table VALUES(?,?,?,?,?)",
                                     (name, enzyme, role, strength, url))
                        db.add_ingredient(conn, name, "fda_cyp")
                        count += 1
    # Remove duplicates produced by the two overlapping FDA pages.
    conn.execute("""DELETE FROM cyp_table WHERE rowid NOT IN (
        SELECT min(rowid) FROM cyp_table GROUP BY name, enzyme, role, strength)""")
    conn.commit()
    return count, ""
