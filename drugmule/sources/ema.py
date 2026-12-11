"""European Medicines Agency: centrally authorised medicines (names, INN,
active substance, ATC code, status, link to the product information).
Reuse permitted with acknowledgement of EMA as the source."""
from __future__ import annotations

import json
from pathlib import Path

from .. import db
from ..config import EMA_MEDICINES_JSON
from ..http import download
from ..normalize import canonical, split_ingredients

INFO = {
    "id": "ema",
    "name": "EMA centrally authorised medicines",
    "publisher": "European Medicines Agency",
    "url": "https://www.ema.europa.eu/en/about-us/about-website/download-website-data-json-data-format",
    "licence": "© European Medicines Agency; reuse with acknowledgement",
}


def fetch(raw: Path, s) -> None:
    download(s, EMA_MEDICINES_JSON, raw / "ema" / "medicines.json")


def _rows(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


def _get(row: dict, *keys) -> str:
    for k in keys:
        v = row.get(k)
        if v:
            return ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    return ""


def _iso(d: str) -> str:
    """EMA files use dd/mm/yyyy; store ISO so dates sort correctly."""
    import datetime as dt
    d = (d or "").strip()[:10]
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(d, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return ""


def load(conn, raw: Path):
    data = json.loads((raw / "ema" / "medicines.json").read_text(encoding="utf-8-sig"))
    count, latest = 0, ""
    for row in _rows(data):
        if _get(row, "category").lower() not in ("", "human"):
            continue
        number = _get(row, "ema_product_number") or _get(row, "name_of_medicine")
        inn = _get(row, "international_non_proprietary_name_common_name", "inn")
        substance = _get(row, "active_substance")
        updated = _iso(_get(row, "last_updated_date"))
        latest = max(latest, updated)
        name = _get(row, "name_of_medicine", "medicine_name")
        conn.execute("INSERT OR REPLACE INTO ema_medicines VALUES(?,?,?,?,?,?,?,?)",
                     (number, name, inn, substance, _get(row, "atc_code_human", "atc_code"),
                      _get(row, "medicine_status"), _get(row, "medicine_url", "url"), updated))
        ingr = split_ingredients(inn or substance)
        for n in ingr:
            conn.execute("INSERT OR IGNORE INTO ema_ingredients VALUES(?,?)", (number, n))
            db.add_ingredient(conn, n, "ema")
        if len(ingr) == 1 and name:
            db.add_synonym(conn, canonical(name), ingr[0], "brand-eu")
        count += 1
    conn.commit()
    return count, latest
