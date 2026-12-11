"""Command line: drugmule [serve|check|drug|search|update|build|sources]"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import DATA_DIR, DB_PATH, VERSION

SIGNAL_WORDS = {"contraindicated": "CONTRAINDICATED", "avoid": "AVOID", "adjust": "ADJUST DOSE",
                "monitor": "MONITOR", "caution": "CAUTION", "mentioned": "MENTIONED", None: "NOTHING FOUND"}


def _conn(path):
    from . import db
    if not Path(path).exists():
        sys.exit(f"No database at {path}. Run: drugmule update")
    return db.connect(path, readonly=True)


def cmd_check(a):
    from . import verify
    res = verify.check(_conn(a.db), a.drugs)
    if a.json:
        return print(json.dumps(res, indent=1, default=str))
    for r in res["resolved"]:
        if not r["known"]:
            alt = f" Did you mean: {', '.join(r['candidates'])}?" if r["candidates"] else ""
            print(f"!  '{r['input']}' was not recognised.{alt}")
        elif r["via"] != "exact":
            print(f"   {r['input']} → {r['name']} ({r['via']})")
    for w in res["warnings"]:
        print(f"!  {w}")
    for p in res["pairs"]:
        print(f"\n== {p['pair'][0]} + {p['pair'][1]}: {SIGNAL_WORDS.get(p['signal'])} ==")
        print(f"   {p['summary']}")
        for x in p["corroboration"]["independent"]:
            print(f"   ✓ {x}")
        for f in p["findings"][:a.max]:
            lab = f["labels"][0] if f["labels"] else {}
            print(f"   [{f['level']}] {f['subject']} label, {f['section']}: “{f['quote']}”")
            if f.get("mechanism"):
                print(f"      mechanism: {f['mechanism']}")
            if lab:
                print(f"      source: {lab.get('title')} ({lab.get('manufacturer')}, "
                      f"{lab.get('effective_date')}) {lab.get('url')}")
            for w in f["warnings"]:
                print(f"      ! {w}")
        for n in p["notices"][:3]:
            print(f"   {n['source']} {n['published']}: {n['title']} {n['url']}")
        for lit in p["literature"][:3]:
            print(f"   PubMed {lit['pubdate']}: {lit['title']} {lit['url']}")
        if p["findings_total"] > len(p["findings"][:a.max]):
            print(f"   (showing {min(a.max, len(p['findings']))} of {p['findings_total']} "
                  f"verified findings)")
        if p["rejected_total"]:
            print(f"   ({p['rejected_total']} candidate finding(s) failed verification and "
                  f"were not shown)")
    print("\n" + res["disclaimer"])


def cmd_drug(a):
    from . import query
    c = _conn(a.db)
    r = query.resolve(c, a.name)
    if not r["known"]:
        sys.exit(f"Not recognised: {a.name}")
    print(json.dumps(query.drug_profile(c, r["name"]), indent=1, default=str))


def cmd_search(a):
    from . import query
    for r in query.fulltext(_conn(a.db), " ".join(a.terms)):
        print(f"[{r['kind']}] {r['title']}\n   {r['snip']}")


def cmd_sources(a):
    from . import query, verify
    c = _conn(a.db)
    print(json.dumps(query.meta(c), indent=1))
    for s in query.sources_status(c):
        print(f"{s['status']:8} {s['records']:>8}  {s['name']}  (data as of {s['data_as_of']})"
              + (f"\n         {s['error']}" if s["error"] else ""))
    for w in verify.source_warnings(c):
        print("! " + w)


def cmd_update(a):
    from . import updater
    res = updater.update(Path(a.db), repo=a.repo, edition=a.edition, force=a.force,
                         progress=lambda d, t: print(f"\r{d >> 20}/{t >> 20} MB", end=""))
    print("\n" + ("Updated: " if res["updated"] else "Already current: ") + res["built_at"])


def cmd_import(a):
    from . import updater
    res = updater.install_file(Path(a.file), Path(a.db))
    print("Loaded database built " + res["built_at"])


def cmd_build(a):
    from .build import build, gzip_file, make_lite
    out = Path(a.out)
    report = build(out, Path(a.raw), previous=Path(a.previous) if a.previous else None,
                   offline=a.offline, only=set(a.only.split(",")) if a.only else None)
    if a.release_dir:
        rd = Path(a.release_dir)
        rd.mkdir(parents=True, exist_ok=True)
        gzip_file(out, rd / "drugmule.db.gz")
        lite = out.with_name("drugmule-lite.db")
        make_lite(out, lite)
        gzip_file(lite, rd / "drugmule-lite.db.gz")
        (rd / "manifest.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    if report["sources"].get("openfda", {}).get("status") == "failed":
        sys.exit("openFDA labels unavailable and nothing to carry forward — build rejected")


# Pairs every regulator agrees on. A weekly build that cannot find and verify
# these is broken (a publisher changed format, matching failed, ...) and is
# not published.
SELFTEST = [
    ("simvastatin", "clarithromycin", {"contraindicated", "avoid"}),
    ("simvastatin", "itraconazole", {"contraindicated", "avoid"}),
    ("warfarin", "fluconazole", {"contraindicated", "avoid", "adjust", "monitor"}),
    ("sildenafil", "nitroglycerin", {"contraindicated", "avoid"}),
    ("clopidogrel", "omeprazole", {"contraindicated", "avoid", "adjust", "monitor"}),
]


def cmd_selftest(a):
    from . import verify
    c = _conn(a.db)
    failed = 0
    for x, y, allowed in SELFTEST:
        p = verify.verify_pair(c, x, y)
        ok = p["signal"] in allowed and p["verification"] in ("cross-referenced",
                                                               "single-source")
        failed += not ok
        print(f"{'PASS' if ok else 'FAIL'}  {x} + {y}: {p['signal']} / {p['verification']}")
    if failed:
        sys.exit(f"{failed} known interaction(s) not found and verified — build rejected")


def cmd_serve(a):
    from .server import serve
    serve(Path(a.db), a.host, a.port, open_browser=not a.no_browser, edition=a.edition)


def main(argv=None):
    p = argparse.ArgumentParser(prog="drugmule", description=f"DrugMule {VERSION}")
    p.add_argument("--db", default=str(DB_PATH), help="database file")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("serve", help="start the web app (default)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-browser", action="store_true")
    s.add_argument("--edition", choices=["full", "lite"], default="full")
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("check", help="check interactions between two or more drugs")
    s.add_argument("drugs", nargs="+")
    s.add_argument("--json", action="store_true")
    s.add_argument("--max", type=int, default=5)
    s.set_defaults(fn=cmd_check)

    s = sub.add_parser("drug", help="everything known about one drug (JSON)")
    s.add_argument("name")
    s.set_defaults(fn=cmd_drug)

    s = sub.add_parser("search", help="full-text search of labels, notices and literature")
    s.add_argument("terms", nargs="+")
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("sources", help="show data sources, dates and status")
    s.set_defaults(fn=cmd_sources)

    s = sub.add_parser("update", help="download this week's database")
    s.add_argument("--repo", default=None)
    s.add_argument("--edition", choices=["full", "lite"], default="full")
    s.add_argument("--force", action="store_true")
    s.set_defaults(fn=cmd_update)

    s = sub.add_parser("import", help="load a database file you already have (drugmule.db.gz)")
    s.add_argument("file")
    s.set_defaults(fn=cmd_import)

    s = sub.add_parser("build", help="build the database from source data (needs internet)")
    s.add_argument("--out", default=str(DATA_DIR / "drugmule.db"))
    s.add_argument("--raw", default=str(DATA_DIR / "raw"))
    s.add_argument("--previous", help="last week's database, used if a source fails")
    s.add_argument("--offline", action="store_true", help="reuse files already in --raw")
    s.add_argument("--only", help="comma-separated source ids")
    s.add_argument("--release-dir", help="also write release files (gz, lite, manifest)")
    s.set_defaults(fn=cmd_build)

    s = sub.add_parser("selftest", help="confirm well-known interactions are found and verified")
    s.set_defaults(fn=cmd_selftest)

    a = p.parse_args(argv)
    if getattr(a, "repo", "x") is None:
        from .config import RELEASE_REPO
        a.repo = RELEASE_REPO
    if not a.cmd:
        a = p.parse_args(["--db", a.db, "serve", *(argv or [])])
    a.fn(a)


if __name__ == "__main__":
    main()
