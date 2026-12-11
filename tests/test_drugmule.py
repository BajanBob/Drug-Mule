"""End-to-end tests on fixture data shaped like each publisher's real files."""
import shutil
import sqlite3
from pathlib import Path

import pytest

from drugmule import db, query, verify
from drugmule.build import build, make_lite
from drugmule.extract import Matcher, scan_section, sentences, signal_of
from drugmule.normalize import canonical, split_ingredients

RAW = Path(__file__).parent / "fixtures" / "raw"


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("db") / "drugmule.db"
    report = build(out, RAW, offline=True, log=lambda *a: None)
    return out, report


@pytest.fixture
def conn(built):
    return db.connect(built[0], readonly=True)


# --- names --------------------------------------------------------------
def test_international_names_map_to_label_names():
    assert canonical("Paracetamol") == "acetaminophen"
    assert canonical("Rifampicin") == "rifampin"
    assert canonical("WARFARIN SODIUM") == "warfarin"
    assert split_ingredients("AMLODIPINE BESYLATE AND ATORVASTATIN CALCIUM") == \
        ["amlodipine", "atorvastatin"]


def test_resolve_brand_uk_and_unknown(conn):
    assert query.resolve(conn, "Zocor")["name"] == "simvastatin"
    assert query.resolve(conn, "ciclosporin")["name"] == "cyclosporine"
    r = query.resolve(conn, "notadrug")
    assert not r["known"] and r["name"] is None


# --- extraction -----------------------------------------------------------
def test_headings_stay_with_their_sentence():
    s = sentences("7.2 Amlodipine. Do not exceed 20 mg simvastatin daily with amlodipine.")
    assert s == ["7.2 Amlodipine. Do not exceed 20 mg simvastatin daily with amlodipine."]


def test_signals():
    assert signal_of("Use is contraindicated.") == "contraindicated"
    assert signal_of("Avoid concomitant use.") == "avoid"
    assert signal_of("Do not exceed 20 mg daily.") == "adjust"
    assert signal_of("Monitor INR closely.") == "monitor"


def test_action_in_following_sentence_is_kept():
    m = Matcher({"ibuprofen", "warfarin"})
    hits = list(scan_section("NSAIDs such as ibuprofen increase bleeding risk. "
                             "Avoid concomitant use.", ["warfarin"], m))
    assert hits[0][3] == "avoid"


def test_old_label_versions_are_ignored(conn):
    assert conn.execute("SELECT version FROM labels WHERE set_id='wfn-0001'").fetchone()[0] == "12"
    assert not conn.execute("SELECT 1 FROM mentions WHERE object='ketoconazole' "
                            "AND subject='warfarin'").fetchone()


# --- verifier -------------------------------------------------------------
def test_cross_referenced_contraindication(conn):
    p = verify.verify_pair(conn, "simvastatin", "clarithromycin")
    assert p["signal"] == "contraindicated"
    assert p["verification"] == "cross-referenced"
    assert any("each other" in x for x in p["corroboration"]["independent"])
    assert p["notices"] and p["literature"]
    assert all(all(f["checks"].values()) for f in p["findings"])


def test_single_source_is_labelled_as_such(conn):
    p = verify.verify_pair(conn, "acetaminophen", "warfarin")
    assert p["verification"] == "single-source"


def test_nothing_found_never_says_safe(conn):
    p = verify.verify_pair(conn, "simvastatin", "warfarin")
    assert p["verification"] == "none-found" and p["signal"] is None
    assert "does NOT mean" in p["summary"]


def test_mechanism_only_is_inferred(conn):
    # amlodipine's label warns about CYP3A inhibitors; diltiazem is one, but the
    # labels never name each other, so this must be marked "inferred".
    p = verify.verify_pair(conn, "amlodipine", "diltiazem")
    assert p["findings"] and {f["level"] for f in p["findings"]} == {"inferred"}
    assert p["signal"] is None  # inferred findings do not set the headline signal


def test_weaker_inhibitor_does_not_match_strong_warning(conn):
    # simvastatin's label warns about STRONG CYP3A inhibitors; diltiazem is moderate
    p = verify.verify_pair(conn, "simvastatin", "diltiazem")
    assert not [f for f in p["findings"] if f["type"] == "mechanism"]


def _tampered(built, tmp_path, sql):
    path = tmp_path / "tampered.db"
    shutil.copy(built[0], path)
    c = sqlite3.connect(path)
    c.execute(sql)
    c.commit()
    c.close()
    return db.connect(path, readonly=True)


def test_quote_missing_from_source_is_rejected(built, tmp_path):
    c = _tampered(built, tmp_path, "UPDATE snippets SET text = 'Clarithromycin is fine with "
                  "warfarin, no monitoring needed.' WHERE text LIKE 'Oral anticoagulants%'")
    p = verify.verify_pair(c, "clarithromycin", "warfarin")
    assert p["rejected"], "a fabricated quote must be rejected"
    assert all("Oral anticoagulants" not in f["quote"] for f in p["findings"])
    assert "not found in the stored label text" in p["rejected"][0]["failures"][0]


def test_wrong_drug_in_quote_is_rejected(built, tmp_path):
    c = _tampered(built, tmp_path, "UPDATE mentions SET matched='erythromycin' "
                  "WHERE subject='warfarin' AND object='clarithromycin'")
    p = verify.verify_pair(c, "warfarin", "clarithromycin")
    assert any("not named" in x for r in p["rejected"] for x in r["failures"])


def test_unrecognised_drug_is_reported_not_skipped(conn):
    r = verify.check(conn, ["warfarin", "flibbertigibbet"])
    assert r["unrecognised"][0]["input"] == "flibbertigibbet"


# --- build resilience -------------------------------------------------------
def test_failed_source_is_carried_forward_and_flagged(built, tmp_path):
    raw = tmp_path / "raw"
    shutil.copytree(RAW, raw)
    (raw / "mhra" / "notices.json").write_text("{broken")
    out = tmp_path / "next.db"
    report = build(out, raw, previous=built[0], offline=True, log=lambda *a: None)
    assert report["sources"]["mhra"]["status"] == "stale"
    c = db.connect(out, readonly=True)
    assert c.execute("SELECT count(*) FROM notices").fetchone()[0] == 2
    assert any("could not be updated" in w for w in verify.source_warnings(c))


def test_lite_edition_still_verifies(built, tmp_path):
    lite = tmp_path / "lite.db"
    make_lite(built[0], lite)
    c = db.connect(lite, readonly=True)
    p = verify.verify_pair(c, "simvastatin", "clarithromycin")
    assert p["verification"] == "cross-referenced" and not p["rejected"]
    assert c.execute("SELECT count(*) FROM texts WHERE text != ''").fetchone()[0] == 0


def test_sources_report(built):
    rep = built[1]["sources"]
    assert rep["openfda"]["status"] == "ok" and rep["fda_cyp"]["records"] > 10
    assert rep["ema"]["records"] == 2  # veterinary medicine skipped


def test_fulltext(conn):
    kinds = {r["kind"] for r in query.fulltext(conn, "rhabdomyolysis")}
    assert {"label", "notice", "literature"} <= kinds
