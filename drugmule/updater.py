"""Download the newest weekly database from GitHub Releases.
Standard library only. After one download DrugMule works fully offline."""
from __future__ import annotations

import gzip
import json
import shutil
import urllib.request
from pathlib import Path

from .config import RELEASE_REPO, USER_AGENT

API = "https://api.github.com/repos/{repo}/releases/tags/{tag}"
TAG = "data-latest"


def tls_context():
    import ssl
    try:
        import certifi  # bundled in the Windows and Android builds
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=60, context=tls_context())


def latest_info(repo: str = RELEASE_REPO, edition: str = "full") -> dict:
    with _get(API.format(repo=repo, tag=TAG)) as r:
        rel = json.load(r)
    name = "drugmule.db.gz" if edition == "full" else "drugmule-lite.db.gz"
    asset = next(a for a in rel["assets"] if a["name"] == name)
    manifest = next((a for a in rel["assets"] if a["name"] == "manifest.json"), None)
    built = ""
    if manifest:
        with _get(manifest["browser_download_url"]) as m:
            built = json.load(m).get("built_at", "")
    return {"url": asset["browser_download_url"], "size": asset["size"], "built_at": built}


def current_built_at(db_path: Path) -> str:
    if not db_path.exists():
        return ""
    import sqlite3
    try:
        c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        row = c.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()
        c.close()
        return row[0] if row else ""
    except sqlite3.Error:
        return ""


def update(db_path: Path, repo: str = RELEASE_REPO, edition: str = "full",
           force: bool = False, progress=None) -> dict:
    info = latest_info(repo, edition)
    have = current_built_at(db_path)
    if have and info["built_at"] and have >= info["built_at"] and not force:
        return {"updated": False, "built_at": have}
    db_path.parent.mkdir(parents=True, exist_ok=True)
    gz = db_path.with_suffix(".download.gz")
    with _get(info["url"]) as r, open(gz, "wb") as fh:
        done = 0
        while chunk := r.read(1 << 20):
            fh.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, info["size"])
    tmp = db_path.with_suffix(".new")
    with gzip.open(gz, "rb") as fi, open(tmp, "wb") as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
    gz.unlink()
    tmp.replace(db_path)  # atomic: the old database is used until the new one is complete
    return {"updated": True, "built_at": current_built_at(db_path)}
