"""Central settings. Every URL can be overridden with an environment variable so
the pipeline keeps working if a publisher moves a file."""
from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "DrugMule"
VERSION = "0.1.0"
USER_AGENT = os.getenv(
    "DRUGMULE_USER_AGENT",
    f"{APP_NAME}/{VERSION} (open drug-interaction index; +https://github.com/BajanBob/Drug-Mule)",
)

# Where the built database lives on a user's machine / server.
DATA_DIR = Path(os.getenv("DRUGMULE_DATA_DIR", Path.home() / ".drugmule"))
DB_PATH = Path(os.getenv("DRUGMULE_DB", DATA_DIR / "drugmule.db"))

# GitHub repository whose releases carry the weekly database.
RELEASE_REPO = os.getenv("DRUGMULE_REPO", "BajanBob/Drug-Mule")
RELEASE_ASSET = "drugmule.db.gz"

# --- Source endpoints -------------------------------------------------------
OPENFDA_MANIFEST = os.getenv("OPENFDA_MANIFEST", "https://api.fda.gov/download.json")
FDA_CYP_URLS = [
    os.getenv(
        "FDA_CYP_URL",
        "https://www.fda.gov/drugs/drug-interactions-labeling/"
        "healthcare-professionals-fdas-examples-drugs-interact-cyp-enzymes-and-transporter-systems",
    ),
    "https://www.fda.gov/drugs/drug-interactions-labeling/"
    "drug-development-and-drug-interactions-table-substrates-inhibitors-and-inducers",
]
GOVUK_SEARCH = os.getenv("GOVUK_SEARCH", "https://www.gov.uk/api/search.json")
GOVUK_CONTENT = os.getenv("GOVUK_CONTENT", "https://www.gov.uk/api/content")
MHRA_FORMATS = ["drug_safety_update", "medical_safety_alert"]
EMA_MEDICINES_JSON = os.getenv(
    "EMA_MEDICINES_JSON",
    "https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json",
)
PUBMED_EUTILS = os.getenv("PUBMED_EUTILS", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils")
PUBMED_DAYS = int(os.getenv("PUBMED_DAYS", "365"))
NCBI_API_KEY = os.getenv("NCBI_API_KEY", "")
TRUD_API_KEY = os.getenv("TRUD_API_KEY", "")  # NHS dm+d is optional: needs a free TRUD account
TRUD_DMD_ITEM = os.getenv("TRUD_DMD_ITEM", "24")
TRUD_API = os.getenv("TRUD_API", "https://isd.digital.nhs.uk/trud/api/v1")

# openFDA label fields that carry interaction-relevant text.
LABEL_SECTIONS = [
    "boxed_warning",
    "contraindications",
    "drug_interactions",
    "warnings_and_cautions",
    "warnings",
]
