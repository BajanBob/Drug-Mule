# DrugMule

A searchable drug-interaction reference that rebuilds itself every week from
open data published by regulators and research bodies, and **verifies every
result before showing it**.

Built for pharmacists anywhere in the world: it understands US, UK and
international medicine names (paracetamol and acetaminophen, salbutamol and
albuterol, ciclosporin and cyclosporine) and brand names.

## Downloads

The three zips are in the [`downloads`](downloads) folder of this repository, and on each [release](../../releases):

| Zip | What it is |
| --- | --- |
| `DrugMule-Windows-Executable.zip` | `DrugMule.exe`, a single file with no installation. Double-click it to open DrugMule in your browser, or use it as a command-line tool. |
| `DrugMule-Windows-Desktop.zip` | The DrugMule Desktop app in its own window (uses the Edge WebView2 built into Windows 10 and 11). |
| `DrugMule-Android-APK.zip` | `DrugMule.apk` for Android phones and tablets. |

On first launch DrugMule asks you to accept its [disclaimer and terms of use](DISCLAIMER.md),
then downloads this week's database by itself (about 170 MB) and works offline.
It refreshes itself when the data is more than a week old. No internet on that PC? Download
[`drugmule.db.gz`](https://github.com/BajanBob/Drug-Mule/releases/download/data-latest/drugmule.db.gz)
elsewhere and use **Load database file…** in the app (or `drugmule import drugmule.db.gz`).

## Where the data comes from

| Source | Publisher | What DrugMule uses | Licence |
| --- | --- | --- | --- |
| [openFDA drug labels](https://open.fda.gov/apis/drug/label/) | US FDA | Interaction, contraindication, boxed-warning and warning sections of every current label (weekly) | Public domain (CC0) |
| [FDA CYP and transporter table](https://www.fda.gov/drugs/drug-interactions-labeling/healthcare-professionals-fdas-examples-drugs-interact-cyp-enzymes-and-transporter-systems) | US FDA | Which drugs are strong or moderate inhibitors, inducers or substrates of each enzyme | Public domain |
| [Drug Safety Update](https://www.gov.uk/drug-safety-update) and safety alerts | UK MHRA | Safety communications, matched to the drugs they name | Open Government Licence v3 |
| [EMA medicines data](https://www.ema.europa.eu/en/about-us/about-website/download-website-data-json-data-format) | European Medicines Agency | EU-authorised medicines, INNs, ATC codes and links to the EU product information | Reuse with acknowledgement |
| [PubMed](https://pubmed.ncbi.nlm.nih.gov/) | US National Library of Medicine | Citations indexed under the MeSH heading "Drug Interactions" (titles and links only) | NLM terms |
| [NHS dm+d](https://isd.digital.nhs.uk/trud/) (optional) | NHS England | UK medicine names, added as search synonyms | OGL, needs a free TRUD key |

**Not included:** Stockley's Drug Interactions, the BNF, Lexicomp, Micromedex,
the full DrugBank dataset and the Liverpool checkers are all proprietary. Their
content cannot be redistributed without a licence. The US NLM interaction API
that many free apps relied on was shut down in January 2024.

## The verifier

DrugMule uses no AI model to produce answers. Interactions are found by exact
dictionary matching in the official text, so the same question always gets the
same answer. Matching can still go wrong, so every finding passes through
`drugmule/verify.py` before it is shown:

1. **Evidence.** The quoted sentence is re-read from the stored source text,
   and the other medicine (or the enzyme class) must really appear in it.
2. **Provenance.** The label must belong to the medicine it is filed under.
3. **Cross-reference.** Independent support is counted: whether each drug's
   label names the other, labels from different manufacturers, the FDA enzyme
   table (as a mechanism), MHRA notices and PubMed publications.
4. **Freshness.** Labels more than 5 years old, sources that failed to update
   that week, and a database more than 14 days old are all flagged.

Each result is labelled:

* **Verified, cross-referenced:** two or more independent sources agree.
* **Verified, single source:** the quote is confirmed, but nothing
  independent backs it up.
* **Inferred:** a mechanism-only match. Check it in a full reference before
  acting on it.
* **Nothing found:** stated as *not* meaning the combination is safe.

Findings that fail step 1 or 2 are removed. They are listed under "failed
verification" so nothing is silently hidden. Unrecognised drug names are
reported, never skipped. A **Re-check against today's FDA label** button
confirms a quote against the live openFDA label.

Each weekly build also has to pass a **self-test**: interactions that every
regulator agrees on (for example simvastatin with clarithromycin, or
sildenafil with nitrates) must be found and verified. If any are missing,
that week's database is not published and users keep the previous one.

## Weekly update

`.github/workflows/weekly-data.yml` runs every Monday. It runs the tests,
fetches every source, and builds `drugmule.db` (full) and
`drugmule-lite.db` (phone edition, which keeps the verified quotes but not the
full label texts). It then runs the self-test and publishes the files to the
`data-latest` release, plus a dated copy. The last 8 weekly builds are kept.
If one publisher is down, its data is carried forward from the previous week
and marked as stale in the app.

Optional repository secrets: `NCBI_API_KEY` (faster PubMed) and
`TRUD_API_KEY` (adds NHS dm+d names).

## Building the apps

`.github/workflows/apps.yml` builds the three zips on GitHub's Windows and
Linux runners and attaches them to a release. Run it from the Actions tab, or
push a tag such as `v0.1.0`.

## Running from source

```bash
pip install .                 # the app needs only the Python standard library
drugmule update               # download this week's database
drugmule                      # open the web app
drugmule check warfarin clarithromycin "St John's wort"
drugmule sources              # where every number came from, and how fresh it is

pip install ".[build,dev]"    # to build the database yourself (needs internet)
drugmule build --release-dir release
pytest
```

Docker: `docker build -t drugmule . && docker run -p 8765:8765 -v drugmule:/data drugmule`

## Disclaimer

DrugMule is for healthcare professionals. It is information, not medical advice, and is not a
complete interaction database: "nothing found" never means a combination is safe. Read the full
[disclaimer and terms of use](DISCLAIMER.md).

## Limits

DrugMule is a quick reference, not a complete interaction database. Labels
describe interactions differently, some interactions are only described by
drug class (such as "NSAIDs"), and US labelling dominates the open text. Dose
limits and contraindications differ between countries. Always follow the
labelling approved where the patient is treated, and confirm anything
important in a full reference such as Stockley's or the BNF.
