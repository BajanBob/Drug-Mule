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


def test_section_number_after_bracket_starts_new_sentence():
    s = sentences("clarithromycin is contraindicated with certain drugs [ See Contraindications.] "
                  "7.5 Clopidogrel Omeprazole is an inhibitor of CYP2C19 enzyme.")
    assert len(s) == 2 and s[1].startswith("7.5 Clopidogrel")


def test_action_word_far_from_drugs_is_not_credited():
    from drugmule.extract import signal_near
    text = ("Clarithromycin is contraindicated for co-administration with certain drugs "
            "as listed in the prescribing information for that product and its many "
            "companion products and kits, which are described in great detail elsewhere "
            "in labelling, together with dosing tables and other material, while separately "
            "clopidogrel is affected because omeprazole is an inhibitor of CYP2C19.")
    assert signal_near(text, ["clopidogrel", "omeprazole"]) == "mentioned"
    assert signal_near("Avoid use of clopidogrel with omeprazole.",
                       ["clopidogrel", "omeprazole"]) == "avoid"


def test_fda_drug_row_table_layout(conn):
    rows = set(conn.execute("SELECT name, enzyme, role, strength FROM cyp_table "
                            "WHERE name IN ('carbamazepine','omeprazole')").fetchall())
    rows = {tuple(r) for r in rows}
    assert ("carbamazepine", "CYP3A", "inducer", "strong") in rows
    assert ("carbamazepine", "CYP2C9", "inducer", "weak") in rows
    assert ("omeprazole", "CYP2C19", "inhibitor", "moderate") in rows


def test_abbreviations_do_not_split_sentences():
    s = sentences("Avoid products containing St. John's wort. Use e.g. barrier methods.")
    assert s[0] == "Avoid products containing St. John's wort."


def test_nearest_action_word_wins_in_flattened_tables():
    from drugmule.extract import signal_near
    row = ("Itraconazole, ketoconazole, clarithromycin: Contraindicated with simvastatin. "
           "Amiodarone: do not exceed 10 mg simvastatin. Grapefruit juice: Avoid grapefruit juice")
    assert signal_near(row, ["grapefruit juice"]) == "avoid"


def test_cross_references_are_not_advice():
    q = ("The risk is increased with concomitant use of other serotonergic drugs "
         "(including triptans, tramadol) and MAOIs [See Contraindications (4)].")
    assert signal_of(q) == "caution"


def test_verifier_matches_names_word_by_word():
    from drugmule.verify import _contains
    assert _contains("products containing St. John's wort.", "st john's wort")
    assert not _contains("clarithromycin", "erythromycin")


def test_long_sentences_are_cut_around_the_drug():
    from drugmule.extract import window
    q = "x" * 900 + " grapefruit juice " + "y" * 900
    w = window(q, "grapefruit juice")
    assert "grapefruit juice" in w and w.startswith("…") and w.endswith("…")


def test_lab_values_are_not_drugs():
    m = Matcher({"bilirubin", "febuxostat", "creatinine"})
    assert m.find("Obtain total bilirubin and creatinine before febuxostat.") == \
        {"febuxostat": "febuxostat"}


def test_discontinue_alcohol_is_avoid():
    assert signal_of("Discontinue consumption of alcohol during therapy.") == "avoid"


def test_otc_drug_facts_headings_split():
    s = sentences("Ask a doctor or pharmacist before use if you are taking the blood thinning "
                  "drug warfarin When using this product do not use more than directed")
    assert s[0].endswith("warfarin") and s[1].startswith("When using")


def test_combination_label_findings_are_only_inferred(conn):
    p = verify.verify_pair(conn, "acetaminophen", "clarithromycin")
    assert p["findings"] and all(f["level"] == "inferred" for f in p["findings"])
    assert any("combination-product" in w for f in p["findings"] for w in f["warnings"])
    assert p["signal"] is None


def test_otc_lead_in_carries_to_next_line():
    s = sentences("Ask a doctor or pharmacist before use if you are\ntaking the blood thinning drug "
                  "warfarin\nWhen using this product do not use more than directed")
    assert s[0].startswith("Ask a doctor") and s[0].endswith("warfarin")
    assert signal_of(s[0]) == "monitor"


def test_faceplate_preference_saved_on_device(built, tmp_path):
    import json as _json
    import shutil as _sh
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    from drugmule.server import App, make_handler
    dbp = tmp_path / "drugmule.db"
    _sh.copy(built[0], dbp)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(dbp)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"
    req = urllib.request.Request(base + "/api/prefs", data=b'{"face":"emerald"}', method="POST",
                                 headers={"Content-Type": "application/json"})
    assert _json.load(urllib.request.urlopen(req))["face"] == "emerald"
    assert _json.load(urllib.request.urlopen(base + "/api/prefs"))["face"] == "emerald"
    bad = urllib.request.Request(base + "/api/prefs", data=b'{"face":"<script>"}', method="POST")
    try:
        urllib.request.urlopen(bad)
        raise AssertionError("unknown faceplate accepted")
    except urllib.error.HTTPError as e:
        assert e.code == 400
    page = urllib.request.urlopen(base + "/").read().decode()
    assert all(f'data-face="{f}"' in page for f in ("lagoon", "clinic", "emerald"))
    httpd.shutdown()


def test_desktop_falls_back_to_browser_when_window_fails(monkeypatch):
    import sys as _sys
    import types
    from drugmule import desktop
    opened, messages = [], []
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **k: None

    def boom():
        raise RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize")
    fake.start = boom
    monkeypatch.setitem(_sys.modules, "webview", fake)
    monkeypatch.setattr(desktop, "start_background", lambda *a, **k: ("http://127.0.0.1:1/", None))
    monkeypatch.setattr(desktop.webbrowser, "open", opened.append)
    monkeypatch.setattr(desktop, "_message", lambda t, *a: messages.append(t))
    monkeypatch.setattr(desktop.os, "name", "nt")  # take the Windows path (no wait loop)
    monkeypatch.setattr(desktop, "unblock_own_files", lambda *a: 0)
    desktop.main()
    assert opened == ["http://127.0.0.1:1/"]
    assert "Runtime" in messages[0]


def _serve(app):
    import threading
    from http.server import ThreadingHTTPServer
    from drugmule.server import make_handler
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_port}"


def test_load_database_file_through_the_app(built, tmp_path):
    import gzip as _gz
    import json as _json
    import urllib.request
    from drugmule.server import App
    gzpath = tmp_path / "drugmule.db.gz"
    with open(built[0], "rb") as fi, _gz.open(gzpath, "wb") as fo:
        fo.write(fi.read())
    app = App(tmp_path / "data" / "drugmule.db", auto_update=False)
    assert app.conn is None
    httpd, base = _serve(app)
    assert _json.load(urllib.request.urlopen(base + "/api/meta"))["db"] is False
    req = urllib.request.Request(base + "/api/import", data=gzpath.read_bytes(), method="POST")
    assert _json.load(urllib.request.urlopen(req))["updated"] is True
    meta_ = _json.load(urllib.request.urlopen(base + "/api/meta"))
    assert meta_["db"] is True
    # loading again while the database is open must work (Windows file locking)
    req = urllib.request.Request(base + "/api/import", data=gzpath.read_bytes(), method="POST")
    assert _json.load(urllib.request.urlopen(req))["updated"] is True
    # a file that is not a DrugMule database is refused and the old one kept
    bad = urllib.request.Request(base + "/api/import", data=b"hello world", method="POST")
    try:
        urllib.request.urlopen(bad)
        raise AssertionError("bad file accepted")
    except urllib.error.HTTPError as e:
        assert e.code == 400
    assert _json.load(urllib.request.urlopen(base + "/api/meta"))["db"] is True
    httpd.shutdown()


def test_first_run_downloads_automatically(built, tmp_path, monkeypatch):
    import time
    from drugmule import updater
    from drugmule.server import App
    calls = []

    def fake_update(db_path, **kw):
        calls.append(db_path)
        return updater.install_file(built[0], db_path, kw.get("swap"))
    monkeypatch.setattr(updater, "update", fake_update)
    app = App(tmp_path / "fresh" / "drugmule.db")
    for _ in range(50):
        if app.conn is not None and not app.update_state["running"]:
            break
        time.sleep(0.05)
    assert calls and app.conn is not None
    assert "updated" in app.update_state["message"].lower()


def test_disclaimer_is_shipped_and_identical():
    from pathlib import Path as _P
    root = _P(__file__).parent.parent
    a = (root / "DISCLAIMER.md").read_text(encoding="utf-8")
    b = (root / "drugmule" / "static" / "disclaimer.md").read_text(encoding="utf-8")
    assert a == b, "DISCLAIMER.md and drugmule/static/disclaimer.md must match"
    for must in ("Not medical advice", "does not mean safe", "Not for emergencies",
                 "No warranty", "Limitation of liability", "healthcare professionals"):
        assert must.lower() in a.lower()
    page = (root / "drugmule" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'TERMS_VERSION="1.0"' in page and "Version 1.0" in a


def test_second_copy_takes_another_port(built):
    from drugmule.server import App, bind, make_handler
    h = make_handler(App(built[0], auto_update=False))
    first = bind("127.0.0.1", 0, h)
    port = first.server_port
    second = bind("127.0.0.1", port, h)
    assert second.server_port != port
    first.server_close(); second.server_close()
