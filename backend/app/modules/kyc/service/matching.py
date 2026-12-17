"""NLP + regex matching for KYC name and address screening (FR-03, FR-11).

Pure functions, no I/O, no logging. The plain sequence ratio in ``aml_engine.similarity`` stays as the base
score; the functions here add what a character ratio misses and return ``(score, signals)`` where ``signals``
names the techniques that fired (for the reviewer). A fuzzy score never reaches 1.0 on its own: only a
casefolded exact match is "exact" (handled by the caller).

Names
    normalise (NFKC, diacritics, honorifics, corporate suffixes, punctuation) -> token alignment where a token
    matches by fuzzy spelling, by initial (``D.`` ~ ``Desmond``) or by phonetic key (Double Metaphone), plus
    token-sort ratio for reordered tokens.
Addresses
    normalise street abbreviations, parse house number / street / locality with regex, compare per component.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

import jellyfish
from rapidfuzz import fuzz

FUZZY_CAP = 0.99  # a fuzzy (non-casefold-equal) score never claims an exact match

# ------------------------------------------------------------------ names
HONORIFICS = frozenset(
    [
        "mr",
        "mrs",
        "ms",
        "miss",
        "mx",
        "dr",
        "prof",
        "sir",
        "dame",
        "lord",
        "lady",
        "shri",
        "sri",
        "smt",
        "shrimati",
        "sh",
        "md",
    ]
)
# corporate suffix variants -> canonical form ("" drops the token)
SUFFIXES: dict[str, str] = {
    "ltd": "limited",
    "limited": "limited",
    "llc": "",
    "llp": "",
    "lp": "",
    "inc": "",
    "incorporated": "",
    "corp": "",
    "corporation": "",
    "co": "",
    "company": "",
    "plc": "",
    "gmbh": "",
    "sa": "",
    "ag": "",
    "pvt": "",
    "private": "",
    "hldgs": "holdings",
    "holding": "holdings",
    "holdings": "holdings",
    "intl": "international",
    "int": "international",
    "assoc": "associates",
    "bros": "brothers",
    "import": "imports",
    "imports": "imports",
}
TOKEN_SPLIT_RE = re.compile(r"[^\w]+|_+")
NAME_TOKEN_FUZZY = 0.86  # per-token spelling ratio that counts as the same word
INITIAL_TOKEN_SCORE = (
    0.85  # an initial matching a full word is weaker evidence than the word itself
)
PHONETIC_TOKEN_SCORE = 0.88
MIN_PHONETIC_LEN = 4  # short tokens collide too often on phonetic keys


def strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return unicodedata.normalize(
        "NFC", "".join(c for c in decomposed if not unicodedata.combining(c))
    )


def name_tokens(text: str) -> list[str]:
    """Casefolded tokens with diacritics, honorifics and punctuation removed and corporate suffixes unified."""
    folded = strip_diacritics(unicodedata.normalize("NFKC", text).casefold())
    tokens = [t for t in TOKEN_SPLIT_RE.split(folded) if t]
    out: list[str] = []
    for tok in tokens:
        if tok in HONORIFICS and len(tokens) > 1:
            continue
        canon = SUFFIXES.get(tok, tok)
        if canon:
            out.append(canon)
    return out or tokens


def _phonetic(token: str) -> str:
    try:
        return jellyfish.metaphone(token)
    except Exception:  # non-latin script or odd input: no phonetic key
        return ""


def _token_score(a: str, b: str) -> tuple[float, str]:
    """Score one token against another and say which signal produced it."""
    if a == b:
        return 1.0, "token"
    if len(a) == 1 and b.startswith(a):
        return INITIAL_TOKEN_SCORE, "initial"
    if len(b) == 1 and a.startswith(b):
        return INITIAL_TOKEN_SCORE, "initial"
    ratio = SequenceMatcher(None, a, b).ratio()
    if ratio >= NAME_TOKEN_FUZZY:
        return ratio, "spelling"
    if len(a) >= MIN_PHONETIC_LEN and len(b) >= MIN_PHONETIC_LEN:
        pa, pb = _phonetic(a), _phonetic(b)
        if pa and pa == pb and a[0] == b[0]:
            return PHONETIC_TOKEN_SCORE, "phonetic"
    return 0.0, ""


def _align(a: list[str], b: list[str]) -> tuple[float, set[str]]:
    """Greedy best one-to-one token alignment. Score = matched evidence / the longer name's token count."""
    if not a or not b:
        return 0.0, set()
    pairs = []
    for i, ta in enumerate(a):
        for j, tb in enumerate(b):
            s, sig = _token_score(ta, tb)
            if s > 0:
                pairs.append((s, i, j, sig))
    pairs.sort(reverse=True)
    used_a: set[int] = set()
    used_b: set[int] = set()
    total, signals, strong = 0.0, set(), 0
    for s, i, j, sig in pairs:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        total += s
        signals.add(sig)
        if sig != "initial":
            strong += 1
    if strong == 0:  # initials alone are never enough
        return 0.0, set()
    return total / max(len(a), len(b)), signals


def name_score(customer: str, listed: str) -> tuple[float, tuple[str, ...]]:
    """NLP score for a customer name against one listed name or alias, plus the signals that fired."""
    ta, tb = name_tokens(customer), name_tokens(listed)
    if not ta or not tb:
        return 0.0, ()
    best, signals = 0.0, set()
    if ta == tb:
        best, signals = FUZZY_CAP, {"normalised"}
    aligned, sig = _align(ta, tb)
    if aligned > best:
        best, signals = aligned, sig
    if len(ta) > 1 and len(tb) > 1:
        reorder = fuzz.token_sort_ratio(" ".join(ta), " ".join(tb)) / 100.0
        if reorder > best and reorder >= NAME_TOKEN_FUZZY:
            best, signals = reorder, {"token_order"}
    return min(best, FUZZY_CAP), tuple(sorted(signals))


# ------------------------------------------------------------------ addresses
STREET_ABBREVIATIONS: dict[str, str] = {
    "st": "street",
    "str": "street",
    "rd": "road",
    "ave": "avenue",
    "av": "avenue",
    "blvd": "boulevard",
    "ln": "lane",
    "ct": "court",
    "crt": "court",
    "cl": "close",
    "dr": "drive",
    "pl": "place",
    "sq": "square",
    "ter": "terrace",
    "terr": "terrace",
    "cres": "crescent",
    "cir": "circle",
    "hwy": "highway",
    "pkwy": "parkway",
    "est": "estate",
    "ind": "industrial",
    "bldg": "building",
    "fl": "floor",
    "apt": "apartment",
    "ste": "suite",
    "nr": "near",
    "opp": "opposite",
    "mt": "mount",
    "ft": "fort",
}
UNIT_WORDS = frozenset(
    {"apartment", "flat", "suite", "unit", "floor", "building", "no", "number", "room"}
)
STREET_TYPES = frozenset(
    [
        "street",
        "road",
        "avenue",
        "boulevard",
        "lane",
        "court",
        "close",
        "drive",
        "place",
        "square",
        "terrace",
        "crescent",
        "circle",
        "highway",
        "parkway",
        "way",
        "row",
        "walk",
        "mews",
        "rise",
        "yard",
        "gate",
        "steps",
        "hill",
        "wharf",
        "parade",
        "gardens",
        "estate",
        "quay",
    ]
)
HOUSE_NO_RE = re.compile(r"^\s*(\d+[a-z]?)\b")
POSTCODE_RE = re.compile(r"\b([a-z]{1,2}\d[a-z\d]?\s*\d[a-z]{2}|\d{5,6})\b")


def address_tokens(text: str) -> list[str]:
    folded = strip_diacritics(unicodedata.normalize("NFKC", text).casefold())
    folded = folded.replace("#", " no ")
    tokens = [t for t in TOKEN_SPLIT_RE.split(folded) if t]
    return [STREET_ABBREVIATIONS.get(t, t) for t in tokens]


def _is_unit_part(part: str) -> bool:
    toks = address_tokens(part)
    return bool(toks) and toks[0] in UNIT_WORDS and not any(t in STREET_TYPES for t in toks)


def _street_type(street: str) -> str:
    toks = street.split()
    return toks[-1] if toks and toks[-1] in STREET_TYPES else ""


def parse_address(text: str) -> dict[str, str]:
    """Split an address into house number, street, locality and postcode with regex. Missing parts are ''."""
    folded = strip_diacritics(unicodedata.normalize("NFKC", text).casefold())
    postcode = ""
    m = POSTCODE_RE.search(folded)
    if m:
        postcode = re.sub(r"\s+", "", m.group(1))
        folded = folded[: m.start()] + " " + folded[m.end() :]
    parts = [p.strip() for p in re.split(r"[,;\n]", folded) if p.strip()]
    while len(parts) > 1 and _is_unit_part(
        parts[0]
    ):  # "Flat 3, 12 Mercy Street": the unit is not the street
        parts = parts[1:]
    first = parts[0] if parts else ""
    rest = parts[1:]
    toks = address_tokens(first)
    number = ""
    hm = HOUSE_NO_RE.match(first)
    if hm:
        number = hm.group(1)
        if toks and toks[0] == number:
            toks = toks[1:]
    toks = [t for t in toks if t not in UNIT_WORDS and not (t.isdigit() and t != number)]
    street_tokens, locality_tokens = list(toks), []
    for i, tok in enumerate(
        toks
    ):  # "Harbour Quay Testport" with no commas: text after the street type is locality
        if tok in STREET_TYPES and i < len(toks) - 1:
            street_tokens, locality_tokens = toks[: i + 1], toks[i + 1 :]
            break
    for part in rest:
        locality_tokens += address_tokens(part)
    return {
        "number": number,
        "street": " ".join(street_tokens),
        "locality": " ".join(locality_tokens),
        "postcode": postcode,
    }


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return max(SequenceMatcher(None, a, b).ratio(), fuzz.token_sort_ratio(a, b) / 100.0)


def address_score(customer: str, listed: str) -> tuple[float, tuple[str, ...]]:
    """Component-wise address score. A different house number or postcode caps the score below any match."""
    ca, cb = parse_address(customer), parse_address(listed)
    if not (ca["street"] and cb["street"]):
        return 0.0, ()
    signals = ["components"]
    if ca["number"] and cb["number"] and ca["number"] != cb["number"]:
        return 0.0, ()
    if ca["postcode"] and cb["postcode"] and ca["postcode"] != cb["postcode"]:
        return 0.0, ()
    street = _ratio(ca["street"], cb["street"])
    ta, tb = _street_type(ca["street"]), _street_type(cb["street"])
    if ta and tb and ta != tb:  # Mill Road is not Mill Row
        street = min(street, 0.5)
    if ca["locality"] and cb["locality"]:
        locality = _ratio(ca["locality"], cb["locality"])
        if locality < 0.6:  # a different town or city is a different address
            return 0.0, ()
    else:
        # one side has no locality: judge it on the street and number alone, with a small discount
        locality = 0.9 if street >= 0.9 else 0.0
    number_ok = bool(ca["number"] and cb["number"] and ca["number"] == cb["number"])
    if ca["number"] != cb["number"] and (ca["number"] or cb["number"]):
        number_ok = False
    weight_number = 0.25 if (ca["number"] or cb["number"]) else 0.0
    score = (street * 0.5 + locality * 0.25 + (weight_number if number_ok else 0.0)) / (
        0.75 + weight_number
    )
    if number_ok:
        signals.append("house_number")
    if ca["postcode"] and ca["postcode"] == cb["postcode"]:
        signals.append("postcode")
        score = min(1.0, score + 0.05)
    return min(score, FUZZY_CAP), tuple(signals)
