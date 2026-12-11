"""NHS Dictionary of medicines and devices (dm+d), from NHS England TRUD.
Adds UK medicine names as search synonyms. Optional: needs a free TRUD
account and API key in TRUD_API_KEY. Open Government Licence."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .. import db
from ..config import TRUD_API, TRUD_API_KEY, TRUD_DMD_ITEM
from ..http import download, get_json
from ..normalize import canonical, split_ingredients

INFO = {
    "id": "nhs_dmd",
    "name": "NHS dm+d medicine names",
    "publisher": "NHS England (NHSBSA / TRUD)",
    "url": "https://isd.digital.nhs.uk/trud/",
    "licence": "Open Government Licence v3.0 (via TRUD registration)",
}


class Skipped(Exception):
    """Raised when an optional source is not configured."""


def fetch(raw: Path, s) -> None:
    if not TRUD_API_KEY:
        raise Skipped("TRUD_API_KEY not set — NHS dm+d names not added this week")
    rel = get_json(s, f"{TRUD_API}/keys/{TRUD_API_KEY}/items/{TRUD_DMD_ITEM}/releases",
                   {"latest": ""})["releases"][0]
    download(s, rel["archiveFileUrl"], raw / "nhs_dmd" / "dmd.zip")


def _vtm_xml(path: Path) -> bytes | None:
    def search(z: zipfile.ZipFile):
        for n in z.namelist():
            if re.search(r"f_vtm2?_\S*\.xml$", n, re.I):
                return z.read(n)
            if n.endswith(".zip"):
                found = search(zipfile.ZipFile(io.BytesIO(z.read(n))))
                if found:
                    return found
        return None
    return search(zipfile.ZipFile(path))


def load(conn, raw: Path):
    folder = raw / "nhs_dmd"
    xml = (folder / "vtm.xml").read_bytes() if (folder / "vtm.xml").exists() else None
    if xml is None and (folder / "dmd.zip").exists():
        xml = _vtm_xml(folder / "dmd.zip")
    if xml is None:
        raise Skipped("no dm+d file available")
    count = 0
    for vtm in ET.fromstring(xml).iter("VTM"):
        nm = vtm.findtext("NM") or ""
        if vtm.findtext("INVALID") == "1" or not nm:
            continue
        uk = canonical(nm)
        parts = split_ingredients(nm)
        if len(parts) == 1:
            db.add_ingredient(conn, parts[0], "nhs_dmd")
            if uk != parts[0]:
                db.add_synonym(conn, uk, parts[0], "uk")
        count += 1
    conn.commit()
    return count, ""
