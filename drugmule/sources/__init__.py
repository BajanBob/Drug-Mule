"""Data sources. Each module exposes INFO plus fetch(raw_dir, session) and
load(conn, raw_dir) -> (records, data_as_of)."""
from . import ema, fda_cyp, mhra, nhs_dmd, openfda, pubmed

# Order matters: openFDA builds the ingredient vocabulary the others match against.
ALL = [openfda, nhs_dmd, fda_cyp, mhra, ema, pubmed]
