"""Drug-name normalisation so that a pharmacist anywhere finds the same drug.

Canonical names follow the US adopted names used in FDA labels, because that
is the largest open label corpus. International (INN / British) names map onto
them, so "paracetamol", "salbutamol" and "ciclosporin" all resolve.
"""
from __future__ import annotations

import re
import unicodedata

# International / British name -> name used in FDA labelling.
INTERNATIONAL_NAMES: dict[str, str] = {
    "paracetamol": "acetaminophen",
    "salbutamol": "albuterol",
    "levosalbutamol": "levalbuterol",
    "adrenaline": "epinephrine",
    "noradrenaline": "norepinephrine",
    "glibenclamide": "glyburide",
    "ciclosporin": "cyclosporine",
    "frusemide": "furosemide",
    "lignocaine": "lidocaine",
    "pethidine": "meperidine",
    "rifampicin": "rifampin",
    "colestyramine": "cholestyramine",
    "aciclovir": "acyclovir",
    "valaciclovir": "valacyclovir",
    "amoxycillin": "amoxicillin",
    "cefalexin": "cephalexin",
    "cefradine": "cephradine",
    "chlorphenamine": "chlorpheniramine",
    "glyceryl trinitrate": "nitroglycerin",
    "gtn": "nitroglycerin",
    "hydroxycarbamide": "hydroxyurea",
    "mesalazine": "mesalamine",
    "isoprenaline": "isoproterenol",
    "phenobarbitone": "phenobarbital",
    "dosulepin": "dothiepin",
    "sodium cromoglicate": "cromolyn",
    "beclometasone": "beclomethasone",
    "dexamfetamine": "dextroamphetamine",
    "tioguanine": "thioguanine",
    "ergometrine": "ergonovine",
    "methylthioninium chloride": "methylene blue",
    "colecalciferol": "cholecalciferol",
    "ergocalciferol": "ergocalciferol",
    "bendrofluazide": "bendroflumethiazide",
    "sulphasalazine": "sulfasalazine",
    "trimeprazine": "alimemazine",
    "tetracosactide": "cosyntropin",
    "metamizole": "dipyrone",
    "oxpentifylline": "pentoxifylline",
    "nicoumalone": "acenocoumarol",
    "thyroxine": "levothyroxine",
    "levothyroxine sodium": "levothyroxine",
    "co-trimoxazole": "sulfamethoxazole and trimethoprim",
    "cotrimoxazole": "sulfamethoxazole and trimethoprim",
    "co-amoxiclav": "amoxicillin and clavulanate potassium",
    "co-codamol": "acetaminophen and codeine",
    "co-careldopa": "carbidopa and levodopa",
    "co-beneldopa": "benserazide and levodopa",
    "dicycloverine": "dicyclomine",
    "clomifene": "clomiphene",
    "flupentixol": "flupenthixol",
    "lidocaine": "lidocaine",
    "St John's wort".lower(): "st. john's wort",
    "st johns wort": "st. john's wort",
    "hypericum": "st. john's wort",
}

# Salt / hydrate words dropped from the end of an ingredient name.
_SALTS = {
    "hydrochloride", "hcl", "dihydrochloride", "monohydrochloride", "hydrobromide",
    "sodium", "disodium", "potassium", "dipotassium", "calcium", "magnesium",
    "mesylate", "mesilate", "besylate", "besilate", "maleate", "tartrate", "bitartrate",
    "succinate", "citrate", "sulfate", "sulphate", "phosphate", "acetate", "fumarate",
    "bromide", "hyclate", "lactate", "gluconate", "tosylate", "napsylate", "pamoate",
    "monohydrate", "dihydrate", "trihydrate", "sesquihydrate", "hemihydrate", "anhydrous",
    "propionate", "dipropionate", "valerate", "decanoate", "enanthate", "xinafoate",
    "furoate", "embonate", "oxalate", "carbonate", "medoxomil", "axetil",
}
# Words that, alone, must never be treated as a drug.
_STOP = {"sodium", "potassium", "calcium", "magnesium", "water", "and", "or", "oral", "tablet"}


def fold(text: str) -> str:
    """Lowercase, strip accents and collapse whitespace/punctuation."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9.'\- ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def strip_salts(name: str) -> str:
    words = name.split()
    while len(words) > 1 and words[-1] in _SALTS:
        words.pop()
    return " ".join(words)


def canonical(name: str) -> str:
    """Map any user- or label-supplied ingredient name to DrugMule's key."""
    n = fold(name)
    if n in INTERNATIONAL_NAMES:
        return INTERNATIONAL_NAMES[n]
    n = strip_salts(n)
    return INTERNATIONAL_NAMES.get(n, n)


def split_ingredients(generic: str) -> list[str]:
    """'AMLODIPINE BESYLATE AND ATORVASTATIN CALCIUM' -> ['amlodipine', 'atorvastatin']."""
    parts = re.split(r",|;|/|\band\b|\bwith\b|\+", fold(generic))
    out = []
    for p in parts:
        c = canonical(p)
        if c and c not in _STOP and len(c) >= 3:
            out.append(c)
    return list(dict.fromkeys(out))


def is_matchable(name: str) -> bool:
    """Names safe to look for inside free label text (avoid false hits)."""
    return len(name) >= 4 and name not in _STOP and not name.isdigit()
