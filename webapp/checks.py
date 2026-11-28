"""Read the seller's claims from a listing, match it to a catalogue model, and run the checks.

Everything works on text the user pasted: we never fetch the listing page.
"""
import functools
import html
import json
import os
import re
import unicodedata
from collections import Counter
from datetime import date

from . import colour_match
from .i18n import Msg, join, join_list
from .reference import (FIRST_YEAR, CABLE_DISC_YEARS, BRAND_ALIASES, CATEGORY_WORDS, DISCIPLINES, ELECTRONIC, FAMILY_DISCIPLINES, GENERATIONS, GENERATIONS_NOTE,
                        LINEAGES, LINEAGES_NOTE,
                        GENERIC_SIZE_CHART, GROUPSET_AGE_MAX_DROP, GROUPSET_AGE_STEP, GROUPSET_YEARS, GROUPSETS, NAME_WORDS, NO_MOTOR_GROUP, PART_TIERS, SIZE_CHARTS,
                        RIM_BRAKE_LAST_YEAR, SIZE_NOTE, TREK_DOTTED_LAST_YEAR, TREK_DOTTED_NAME, ALLOY_FAMILY_LAST_YEAR, SPEC_GROUPS, SPEC_LABELS, SPEC_PARTS, TIER_WEIGHTS,
                        WEIGHT_TIERS)

OK, WARN, BAD, UNKNOWN = "ok", "warn", "bad", "unknown"


# _plain and _tokens are pure and called for every catalogue model on every match (1,300 models times every
# ad a page lists), mostly on the same model names and spec lines: they are kept per text, so each is worked
# out once per process.
@functools.lru_cache(maxsize=65536)
def _plain(text):
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


@functools.lru_cache(maxsize=65536)
def _token_tuple(text):
    text = _plain(text).replace("+", " plus ")
    text = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text)
    return tuple(re.findall(r"[a-z]+|\d+", text))


def _tokens(text):
    """Lowercase word tokens, splitting 'sl6' into 'sl 6' and 'domane+' into 'domane plus'."""
    return list(_token_tuple(text))


# ---------------------------------------------------------------- claims

SIZE_LABELS = r"3xs|2xs|xxs|xs|s|m|l|xl|xxl|2xl"


ELECTRONIC_WORDS = ELECTRONIC + r"|\belektro?ni\w*|\belectroni\w*|\bwireless\b|\bdraadloos\b"
# "geen Di2", "niet elektronisch", "non-Di2", "zonder Di2", "Di2: nee": the ad says it is not electronic.
# Within one line only, so "Di2\nNo scratches" or "geen krassen\nDi2" isn't read as a negation.
_NEGATION = r"\b(?:geen|niet|not|no|non|zonder|without)\b[ \t-]*(?:\w+[ \t-]+){0,1}?"
NOT_ELECTRONIC = re.compile(rf"{_NEGATION}(?:{ELECTRONIC_WORDS})|(?:{ELECTRONIC_WORDS})[ \t]*[:=][ \t]*(?:nee|no)\b")


def says_electronic(text):
    """True when the ad says it shifts electronically, False when it says it doesn't ("geen Di2", "mechanisch"),
    None when it says neither. A negated mention doesn't count as electronic."""
    low = _plain(text)
    rest = NOT_ELECTRONIC.sub(" ", low)
    if re.search(ELECTRONIC_WORDS, rest):
        return True
    if rest != low or re.search(r"mechanis|mechanical", low):
        return False
    return None


def detect_groupset(text):
    found = _detect_groupset(text if isinstance(text, str) or text is None else str(text))
    return dict(found) if found else None  # a copy, so a caller changing it can't change the kept one


@functools.lru_cache(maxsize=16384)
def _detect_groupset(text):
    low = _plain(text)
    found = None
    for key, name, pattern, tier in GROUPSETS:
        if re.search(pattern, low):
            # Prefer the highest tier: "105 crankset, Ultegra shifters" reads as Ultegra.
            if found is None or tier > found["tier"]:
                found = {"key": key, "name": name, "tier": tier}
    if found:
        found["electronic"] = bool(says_electronic(low)) and bool(re.search(ELECTRONIC, NOT_ELECTRONIC.sub(" ", low)))
        found["label"] = found["name"] + (" (electronic)" if found["electronic"] else "")
    return found


# Parts that come in carbon on an aluminium or steel frame: "carbon vork", "zadelpen: carbon" is no frame claim.
NON_FRAME_PARTS = (r"vork|voorvork|fork|zadelpen|zadelpi[jg]p|seat\s*post|stuur|stuurpen|handlebars?|bars?|stem|"
                   r"wiel(?:en|set)?|wheels?(?:et)?|velgen|rims?(?![\s-]*brakes?)|cranks?(?:et|stel)?|crankarmen|"
                   r"zadel|saddle|kooitjes|bidonhouders?|cages?|spacers?")
NON_FRAME_CARBON = re.compile(rf"\b(?:full\s+)?(?:carbon|composite)[\s-]+(?:{NON_FRAME_PARTS})\b"
                              rf"|\b(?:{NON_FRAME_PARTS})\b\s*(?::|=|-|van|in|uit|of|is|zijn|made of)?\s*(?:volledig\s+)?"
                              rf"(?:carbon|composite)\b")


MATERIAL_WORDS = {"Carbon": r"\bcarbon\b|\boclv\b|\bcf\b|\bcomposite\b", "Aluminium": r"alumini?um|\balu\b|lichtmetaal|\balr\b|\baluxx\b",
                  "Steel": r"\bstaal\b|\bsteel\b"}


def detect_material(text, model_name=False):
    low = NON_FRAME_CARBON.sub(" ", _plain(text))
    for material, pattern in MATERIAL_WORDS.items():
        if re.search(pattern, low) or (material == "Aluminium" and model_name and re.search(r"\bal\b", low)):
            return material
    return None


# A frame's carbon (or aluminium) grade or series, as brands name it: Trek's "800 Series OCLV", Specialized's
# "FACT 10r", Canyon's "CF SLX", Giant's "Advanced SL-grade", Cannondale's "Hi-MOD", Scott's "HMX", Orbea's "OMX",
# Cube's "C:68X". Only names the frame tiers (PART_TIERS["frame"]) can rate; no "S-Works" (a seller's "S-Works
# crankset" is no frame).
FRAME_GRADE = (r"\b[1-9]00\s+series(?:\s+(?:oclv|alpha))?\b|\boclv\s*[1-9]00\b|\bfact\s*\d{1,2}r\b|\bcf\s*slx?\b|\bcfr\b"
               r"|\badvanced(?:\s+sl|\s+pro)?[\s-]+grade\b|\badvanced\s+(?:sl|pro)\b|\bhi-?mod\b|\bhm[xf]\b|\bom[xr]\b"
               r"|\bc:?6[28]x?\b|\blab\s*71\b|\b(?:pan|pitch)-based\b|\baluxx(?:\s+sl)?\b")
FRAME_GENERATION = r"\bgen(?:eration)?\s*\d+\b"


def frame_grade(text):
    """The frame grade a text names ("800 Series OCLV", "FACT 10r") as written, or None. A clause about another
    part ("Advanced SL-grade composite fork") is no frame grade, unless it names the frame too."""
    for clause in re.split(r"[,;.\n]+", html.unescape(text or "")):
        low = _plain(clause)
        if re.search(rf"\b(?:{NON_FRAME_PARTS})\b", low) and not re.search(r"\bframe", low):
            continue
        m = re.search(FRAME_GRADE, clause, re.I)
        if m:
            return m.group(0)
    return None


def frame_essentials(text):
    """What of a spec sheet's frame line we compare: the parts naming its material, carbon grade or series and its
    generation. "Ultralight 800 Series OCLV Carbon, Ride Tuned seatmast, internal cable routing, 142 x 12 mm" ->
    "Ultralight 800 Series OCLV Carbon"; "SuperSix EVO Carbon, Gen 5, integrated cable routing" -> "SuperSix EVO
    Carbon, Gen 5". The tube shapes, cable routing, axles and mounts are the brand's description of the frame, not
    something an ad names or a buyer can check, so they're left out. The whole line when no part names any of it."""
    patterns = [*MATERIAL_WORDS.values(), FRAME_GRADE, FRAME_GENERATION]
    keep = []
    for clause in re.split(r"[,;/]\s*|\s+\(|\)", text or ""):
        # Up to its last word that counts: "100 Series Alpha Aluminium taps toelopende balhoofdbuis" (no comma)
        # -> "100 Series Alpha Aluminium". _plain keeps the length, so its positions fit the clause.
        low = NON_FRAME_CARBON.sub(lambda m: " " * len(m.group(0)), _plain(clause))
        ends = [m.end() for p in patterns for m in re.finditer(p, low)] if len(low) == len(clause) else []
        if (keep and not re.search(FRAME_GRADE, low) and not re.search(FRAME_GENERATION, low)
                and detect_material(clause) == detect_material(", ".join(keep))):
            continue  # a later "carbon OSBB" names no more than the material we already have
        if ends:
            keep.append(clause[:max(ends)].strip())
    return ", ".join(keep) if keep else text


def detect_brakes(text):
    low = _plain(text)
    if re.search(r"schijf|\bdisc\b|hydraulisch|hydraulic", low):
        return "Disc"
    # Direct-mount calipers and Bontrager's Speed Stop are rim brakes; disc calipers are flat- or post-mount.
    if re.search(r"velgrem|\brim\b|rim brake|direct[\s-]?mount|speed\s*stop", low):
        return "Rim"
    return None


YEAR = r"(?:19[89]|20[0-3])\d"


def detect_year(text):
    """The model year the seller claims, and whether it reads as a purchase year instead. A year the ad ties to a
    word ("bouwjaar 2019", "frame ca. 2010") wins over a bare one ("2023 groep"), and one it calls the model year
    ("2017 model") over both."""
    low = _plain(text)
    # A year the seller calls the model year ("2017 model", "modeljaar 2017", "bouwjaar 2017", "MY17") wins over
    # every other year, also a purchase year or a part's year earlier in the ad ("gekocht in 2018, een 2017 model").
    stated = re.search(
        rf"\b(?:modeljaar|model\s*jaar|bouwjaar|model\s*year)[ \t]*:?[ \t]*({YEAR})\b(?![.,]\d)"
        rf"|(?<![€\d.,])\b({YEAR})[ \t]*[-']?[ \t]*(?:model|modeljaar|model\s*year|editie|edition)\b",
        low,
    )
    if stated:
        return int(stated.group(1) or stated.group(2)), False
    stated = re.search(r"\bmy'?(1\d|2\d)\b", low)  # "MY17", not "my 2019 bike"
    if stated:
        return 2000 + int(stated.group(1)), False
    keyed = re.search(
        r"(bouwjaar|modeljaar|model\s*jaar|model|jaar|year|uit|van|gekocht\s+in|aangeschaft\s+in|aankoop|frame"
        r"|\bca\b|circa|omstreeks|ongeveer)[^\d€]{0,12}"
        # Not a distance, price or other amount: "ongeveer 2000 km", "ca. 2100 euro", "van 2000,-".
        r"((?:19[89]|20[0-3])\d)\b(?![.,]\d|\s*(?:km|kilomet|euro|eur\b|,-|\.-|€|gram|gr\b|g\b|watt|w\b|mm|cm))",
        low,
    )
    if keyed:
        purchase = keyed.group(1).startswith(("gekocht", "aangeschaft", "aankoop"))
        return int(keyed.group(2)), purchase
    for m in re.finditer(r"(?<![€\d.,])\b((?:19[89]|20[0-3])\d)\b(?![.,]\d)", low):
        return int(m.group(1)), False
    return None, False


# Sizes sellers spell out: "Maat: Medium", "size Large", "extra small".
SIZE_WORDS = (("2xs", r"xx[\s-]?small|extra[\s-]?extra[\s-]?small"), ("xs", r"x[\s-]?small|extra[\s-]?small"),
              ("2xl", r"xx[\s-]?large|extra[\s-]?extra[\s-]?large"), ("xl", r"x[\s-]?large|extra[\s-]?large"),
              ("s", r"small"), ("m", r"medium"), ("l", r"large"))


def detect_size(text):
    low = _plain(text)
    # Check 133's "Maat: Medium": a size written out is the label, not a word the patterns below skip.
    for label, words in SIZE_WORDS:
        if re.search(rf"(?:maat|size|framemaat|frame\s*maat|frame)\s*:?\s*(?:{words})\b", low):
            return label.upper()
    m = re.search(r"(?:maat|size|framemaat|frame\s*maat|frame)\s*:?\s*(\d{2})(?:\s*cm)?\b", low)
    if m and 44 <= int(m.group(1)) <= 64:
        return m.group(1)
    m = re.search(rf"(?:maat|size|framemaat|frame)\s*:?\s*({SIZE_LABELS})\b", low)
    if m:
        return m.group(1).upper().replace("XXS", "2XS").replace("XXL", "2XL")
    # Not 2dehands' "Framehoogte: 53 tot 57 cm", a range of sizes the seller ticked.
    low = re.sub(r"\b\d{2}\s*(?:tot|-|à|a)\s*\d{2}\s*cm\b", " ", low)
    m = re.search(r"\b(4[4-9]|5\d|6[0-4])\s*cm\b", low)
    if m:
        return m.group(1)
    return None


# The condition the seller picked on Marktplaats or 2dehands, which fetch_ad appends as "Conditie: ...".
SITE_CONDITION = (("damaged", r"defect|kapot|niet werkend|beschadigd|damaged"),
                  ("like-new", r"nieuw|new"),
                  ("used", r"gebruikt|used"))


NUMBER_WORDS = {"een": 1, "één": 1, "anderhalf": 1.5, "twee": 2, "drie": 3, "vier": 4, "vijf": 5, "zes": 6,
                "zeven": 7, "acht": 8, "negen": 9, "tien": 10, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def detect_age(text):
    """The bike's age in years when the ad gives one instead of a year: "2j oud", "2 jaar oud", "nog maar 1,5 jaar
    jong", "twee jaar oud", "3 years old". None when it doesn't. Only with oud/jong/old after it, so "2 jaar garantie"
    or "2 jaar gereden" don't count."""
    low = _plain(text)
    number = r"(\d{1,2}(?:[.,]5)?|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r")"
    m = re.search(rf"(?<![\d.,€])\b{number}\s*(?:j|jr|jaar|jaren|y|yr|yrs|year|years)\.?\s*(?:oud|jong|old)\b", low)
    if not m:
        return None
    n = NUMBER_WORDS.get(m.group(1)) or float(m.group(1).replace(",", "."))
    return n if 0 < n <= 15 else None


def detect_condition(text):
    low = _plain(text)
    # The seller's own pick wins over words in the text, so "Conditie: Zo goed als nieuw" with a
    # "geen valschade" or "schadeverzekering" in the description still reads as like new.
    field = re.search(r"^\s*(?:conditie|staat|condition)\s*:\s*(.+)$", low, re.M)
    if field:
        for condition, pattern in SITE_CONDITION:
            if re.search(pattern, field.group(1)):
                return condition
    # "Geen schade" and "no cracks" say the opposite of damaged, also as one word ("geen valschade").
    damage = re.sub(r"\b(?:geen|zonder|no|without|nooit|never)\s+(?:\w+\s+){0,2}?\w*(?:schade|scheur\w*|crack\w*|defect\w*)"
                    r"|schadevrij|crash-?vrij", " ", low)
    if re.search(r"defect|kapot|schade|scheur|crack|niet werkend", damage):
        return "damaged"
    if re.search(r"nieuwstaat|als nieuw|zo goed als nieuw|z\.?g\.?a\.?n|like new|nauwelijks gebruikt"
                 r"|conditie:\s*nieuw", low):
        return "like-new"
    if re.search(r"gebruikssporen|krassen|sporen van gebruik|wear|conditie:\s*gebruikt", low):
        return "used"
    return None


def detect_brand(text):
    low = _plain(text)
    for alias, brand in BRAND_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", low):
            return brand
    return None


PART_WORDS = {"wheels": r"wiel|wheel|velg(?!rem)|laufrad", "tyres": r"band|tyre|tire", "crankset": r"crank",
              "saddle": r"\bzadel(?!pen|pi[jg]p|klem|tas|hoogte|steun|buis)|\bsaddle(?!\s*(?:bag|height|rail|post))"}
# Saddle makers, for a saddle the ad names but we can't rate ("een SQlab zadel"): the maker and the model words
# after it ("Fizik Antares R3", "Selle Italia Novus Boost").
SADDLE_BRANDS = (r"sq\s?lab|fi[sz]i:?k|selle\s+(?:italia|san\s+marco|smp|royal)|\bsmp\b|prologo|specialized|bontrager"
                 r"|ergon|brooks|fabric|repente|cadex|syncros|\bism\b|tioga|\bwtb\b|\bterry\b|\bpro\b|giant|canyon"
                 r"|rose|\bvelo\b|astute|berk|infinito\s*cx|gub|cube|natural\s*fit")
SADDLE_NAME = rf"((?i:{SADDLE_BRANDS})(?:\s+(?:[A-Z][\w-]*|\d[\w-]*)){{0,3}})"
# The part tables a claim is rated with: a crankset by its groupset ("crankstel Ultegra") or its own name.
PART_TABLES = {"crankset": ("groupset", "drivetrain")}
# Wheelset names that say "wheels" on their own, so "Bontrager Aeolus Pro 37" counts without the word "wielen".
# Each needs its model or rim depth: a bare "Aeolus" can be a saddle or handlebar.
WHEEL_NAMES = (r"aeolus\s+(?:rsl|pro|elite|comp)\s*\d{2}\b|zipp\s*\d{3}\b|\b[aepg]rc\s*\d{4}\b"
               r"|roval\s+(?:rapide|alpinist|terra|c38|clx)|ksyrium|mavic\s+cosmic|campagnolo\s+(?:bora|shamal)"
               r"|fulcrum\s+(?:racing|speed|wind)|reynolds\s+\w*\s*\d{2}\b|enve\s+(?:ses\s+)?\d\.\d|cadex\s+\d{2}\b"
               r"|princeton\s+(?:carbon\s*works\s+)?\w*\s*\d{4}\b|black\s+inc\s+\d{2}\b|newmen\s+(?:advanced|evolution)")


# Wheel families, so "Bontrager Aeolus Carbon wielen" can be matched with an original "Aeolus Pro 37".
WHEEL_FAMILIES = (r"aeolus|zipp|roval|dt\s*swiss|mavic|ksyrium|cosmic|fulcrum|bora|shamal|reynolds|enve|cadex|newmen"
                  r"|paradigm|princeton|black\s+inc|giant\s+slr|vision|hunt|campagnolo")
# Words that say what a wheel is made of, not which wheel it is.
GENERIC_PART_WORDS = r"\b(?:carbon|oclv|alumini?um|alloy|lichtmetaal)\b"


def same_wheel_family(ad_label, original):
    """The ad names the original's wheel family but no version of its own ("Bontrager Aeolus Carbon wielen" on a
    bike sold with "Aeolus Pro 37"): most likely the original wheels, so they match."""
    ad, ref = _plain(ad_label), _plain(original)
    families = {m.group(0).replace(" ", "") for m in re.finditer(WHEEL_FAMILIES, ad)}
    shared = families & {m.group(0).replace(" ", "") for m in re.finditer(WHEEL_FAMILIES, ref)}
    return bool(shared) and not part_tier(("wheels",), re.sub(GENERIC_PART_WORDS, " ", ad))


def detect_part(text, part):
    """The first clause of the ad that names this part and a part we can rate: {"label", "tier"} or None.

    Only clauses that mention the part ("Zipp 404 wielen", "GP5000 banden") are read, so "carbon frame"
    doesn't count as carbon wheels.
    """
    # "Zipp 404 wielen en GP5000 banden" is two clauses, so the wheel name doesn't rate the tyres.
    words = PART_WORDS[part] + (f"|{WHEEL_NAMES}" if part == "wheels" else "")
    tables = PART_TABLES.get(part, (part,))
    found = []
    for sentence in re.split(r"[\n.,;!?]+", text or ""):
        for clause in re.split(r"\s(?:en|and|met|with)\s", sentence):
            if re.search(words, _plain(clause)):
                tier = part_tier(tables, clause)
                label = clause
                if not tier:
                    # "DT swiss wielen met naaf 240": the clause names the wheels, the rest of the sentence rates them.
                    tier, label = part_tier(tables, sentence), sentence
                if tier:
                    found.append({"label": label.split(":")[-1].strip(" \t-•*"), "tier": tier})
                elif part == "saddle" and (name := re.search(SADDLE_NAME, clause)):
                    # Check 69's "SQlab zadel": unrated, but the ad's saddle all the same.
                    found.append({"label": name.group(1).strip(), "tier": None})
    # A named wheelset ("Wielen: Bontrager Aeolus Pro 37") says more than an earlier "carbon wielen".
    named = [f for f in found if part == "wheels" and re.search(WHEEL_NAMES, _plain(f["label"]))]
    return (named or found or [None])[0]


# Brand names sellers misspell, so the parts they name still count: check 133's "Bontdrager Elite 35".
BRAND_TYPOS = ((r"\bbont[dt]rager\b|\bbontrager?r\b", "Bontrager"),)


def read_claims(title, description=""):
    text = f"{title}\n{description or ''}"
    for typo, name in BRAND_TYPOS:
        text = re.sub(typo, name, text, flags=re.I)
    year, purchase = detect_year(text)
    return {
        "brand": detect_brand(text),
        "year": year,
        "year_is_purchase": purchase,
        "age_years": detect_age(text),
        "size": detect_size(text),
        "groupset": detect_groupset(text),
        "material": detect_material(title) or detect_material(description),
        "frame_grade": frame_grade(text),
        "brakes": detect_brakes(text),
        "wheels": detect_part(text, "wheels"),
        "tyres": detect_part(text, "tyres"),
        "crankset": detect_part(text, "crankset"),
        "saddle": detect_part(text, "saddle"),
        "condition": detect_condition(text),
        "mentions_upgrades": bool(re.search(r"upgrade|geupgrade|vervangen|nieuwe wielen|ander[e]? wielen|omgebouwd",
                                            _plain(text))),
    }


# Colour words sellers use in titles, Dutch and English, with the Dutch -e forms.
AD_COLOURS = (r"zwart|wit|grijs|grijze|blauw|rood|rode|groen|geel|gele|oranje|paars|roze|zilver|goud|brons|bruin|beige"
              r"|antraciet|black|white|grey|gray|blue|red|green|yellow|orange|purple|pink|silver|gold|bronze|brown")
AD_COLOUR = rf"(?:(?:mat|matte?|glans|glossy|donker|licht|dark|light)[\s-]?)?(?:{AD_COLOURS})e?"


def split_title(title):
    """An ad title split into the bike's name and the year, size and colour the seller put in it.

    "Trek Domane SL 6 Gen 4 2023 maat 56 zwart/rood" gives name "Domane SL 6 Gen 4", year 2023, size "56",
    colour "zwart/rood". The brand is left out of the name; the card shows it as a logo.
    """
    year, _purchase = detect_year(title)
    size = detect_size(title)
    colour = re.search(rf"\b{AD_COLOUR}(?:\s*[/&-]\s*{AD_COLOUR})?\b", title, re.I)
    name = title
    for alias in BRAND_ALIASES:
        name = re.sub(rf"\b{re.escape(alias)}\b", " ", name, flags=re.I)
    if year:
        name = re.sub(rf"\b(?:bouwjaar|modeljaar|model\s*jaar|jaar|year|uit)?\s*:?\s*\b{year}\b", " ", name, flags=re.I)
    if size:
        name = re.sub(rf"\b(?:maat|size|framemaat|frame\s*maat|frame)\s*:?\s*{re.escape(size)}(?:\s*cm)?\b"
                      rf"|\b{re.escape(size)}\s*cm\b", " ", name, flags=re.I)
    if colour:
        name = name.replace(colour.group(0), " ")
    name = re.sub(r"\s+([,;])", r"\1", re.sub(r"\s{2,}", " ", name))
    name = re.sub(r"^[\s,;:|/-]+|[\s,;:|/-]+$", "", re.sub(r"([,;:|/-]\s*){2,}", ", ", name))
    return {"name": name or title, "year": year, "size": size,
            "colour": colour.group(0).lower() if colour else None}


# ---------------------------------------------------------------- matching

def generation_of(model_name):
    m = re.search(r"\bgen\s*(\d+)", _plain(model_name))
    return int(m.group(1)) if m else None


def family_of(model_name):
    toks = _tokens(model_name)
    return toks[0] if toks else ""


# Words before the model line that aren't the line: "S-Works Tarmac SL8", "Men's Diverge", "Liv Langma",
# "700 Synapse" (Cannondale's wheel size), "Sagan Collection Roubaix", "Bugatti Factor ONE" (the ONE).
_LINE_PREFIX = re.compile(r"^(?:(?:s-works|men's|women's|liv|700|bugatti factor|sagan collection)\s+)+", re.I)
# Lines whose name is two words.
_TWO_WORD_LINES = ("speed concept", "fx sport", "cross race")
# Other spellings of a line: BMC's "UnReStricted One (URS)" is the URS.
_LINE_ALIASES = {"unrestricted": "URS"}


def model_line(name):
    """The model line a catalogue name belongs to, for the models page's Model menu: "Madone SL 6 Gen 8" -> "Madone",
    "S-Works Tarmac SL8" -> "Tarmac", "Speed Concept SLR 7" -> "Speed Concept", "Domane+ SLR 9" -> "Domane+".
    Lines differing only in letter case ("CruX", "Crux") are one line once compared with line_key."""
    rest = _LINE_PREFIX.sub("", (name or "").strip())
    words = rest.split()
    if not words:
        return ""
    two = " ".join(words[:2])
    if two.lower() in _TWO_WORD_LINES:
        return two
    return _LINE_ALIASES.get(words[0].lower(), words[0])


def line_key(name):
    """The key the Model menu and its address use for a line or a model: "Émonda" -> "emonda",
    "Domane+ SLR 6" -> "domane-plus-slr-6". Letter case and accents don't count, so "CruX" and "Crux" are one."""
    return re.sub(r"[^a-z0-9]+", "-", _plain(name).replace("+", " plus ")).strip("-")


def model_group(name, brand=None):
    """The model a catalogue name belongs to whatever its generation or edition, for the Model menu:
    "Madone SL 7 Gen 8 - The First 50 Replica" -> "Madone SL 7", "Madone SLR frameset Gen 7" -> "Madone SLR frameset";
    for a brand that names its builds, without the build: "Noah Fast 3.0 Shimano Ultegra Di2 2x12" -> "Noah Fast 3.0"."""
    if brand in SITE_BUILD_BRANDS:
        return site_split({"name": name or "", "brand": brand})[0]
    name = re.split(r"\s+[-\u2013]\s+", name or "")[0]
    return family_name(name)


# Brands whose catalogue lists every build of a model as its own entry, named model + build:
# "Noah Fast 3.0 Shimano Ultegra Di2 2x12", "Kanzo A Frameset". The site shows the model once with its builds,
# and the matching finds the model on its own words before it picks the build.
BUILD_BRANDS = {"Ridley"}
_BUILD_START = re.compile(r"\s+(?=(?:SRAM|Shimano|Campagnolo|Classified|Frameset)\b)", re.I)


def split_build(model, frames=False):
    """(model name, build) of a catalogue entry of a BUILD_BRANDS brand: ("Noah Fast 3.0", "Shimano Ultegra Di2
    2x12"). Other brands and a name without a build give (name, None), and so does a frameset ("Kanzo A Frameset"):
    on the site it is a model of its own. The matching passes frames=True, so the frame word counts as the build
    there ("Kanzo A", "Frameset"): a complete-bike ad still finds the model on its own words, and the frameset and
    the builds are one candidate for how sure we are."""
    name = model["name"]
    if model.get("brand") not in BUILD_BRANDS:
        return name, None
    parts = _BUILD_START.split(name, maxsplit=1)
    if len(parts) < 2 or not parts[0] or (is_frameset({"name": parts[1]}) and not frames):
        return name, None  # a frameset is a model of its own, never a build of the bike
    return parts[0], parts[1]


# Brands whose builds the site shows under one model: Ridley names them by groupset (split_build), Trek by the
# number after the model ("Madone SL 6 AXS Gen 8": the Madone SL, build 6 AXS). Trek's generations are model years
# of the same build, and its special editions ("- The First 50 Replica", "No. 76") a colour of their build.
SITE_BUILD_BRANDS = {"Ridley", "Trek", "Bianchi", "Specialized", "BMC", "Cannondale", "Scott", "Canyon", "Cervelo", "Cube",
                     "Factor", "Giant", "Lapierre", "Orbea", "Rose", "Wilier"}
# Trek's older names for a line it still sells under another one.
TREK_RENAMED = {"Checkpoint AL": "Checkpoint ALR", "Domane+ AL": "Domane+ ALR"}
_TREK_GEN = re.compile(r"\s*\b[Gg]en\s*(\d+)\b")
_TREK_EDITION = re.compile(r"(?:\s+[-\u2013]\s+.*|\s+No\.\s*\d+.*|\s+Driftless\b.*)$")


def trek_parts(name):
    """(model, build, generation, edition) of a Trek catalogue name: "Madone SLR 9 AXS Gen 8 - No. 76 ICON" gives
    ("Madone SLR", "9 AXS", 8, "No. 76 ICON"), "Madone SLR frameset Gen 7" gives ("Madone SLR frameset", None, 7,
    None). The build is the number and what follows it; a name without a number has none. "Disc" is left out:
    "Madone SL 6 Disc Gen 6" is the build "6"."""
    gen = _TREK_GEN.search(name)
    rest = _TREK_GEN.sub("", name).strip()
    edition = _TREK_EDITION.search(rest)
    if edition:
        rest = rest[:edition.start()].strip()
    edition = edition.group(0).strip(" -\u2013") if edition else None
    # "Disc" is the same bike as the one without it (Trek's rim-brake years): "Madone SL 6 Disc" is the Madone SL 6
    rest = re.sub(r"\s+", " ", re.sub(r"(?<=\S)\s+Disc\b", "", rest, flags=re.I))
    if re.search(r"\bframe\s*set\b", rest, re.I):  # a frameset is a model of its own, whatever its generation
        model = re.sub(r"\s*\bframe\s*set\b", "", rest, flags=re.I).strip() + " frameset"
        return model, None, int(gen.group(1)) if gen else None, edition
    words = rest.split(" ")
    at = next((i for i, w in enumerate(words) if i and re.fullmatch(r"\d+", w)), None)
    model, build = (" ".join(words[:at]), " ".join(words[at:])) if at else (rest, None)
    for old, new in TREK_RENAMED.items():
        if model == old:
            model = new
    return model, build, int(gen.group(1)) if gen else None, edition


# Bianchi names a model by its family and level, then the groupset: "Oltre Pro Ultegra Di2". The build starts at
# the first groupset word (or "Frameset", or an edition that has no groupset of its own).
_BIANCHI_BUILD_START = re.compile(
    r"\s(?=(?:105|Ultegra|Dura-Ace|Di2|GRX|Apex|Rival|Force|Red|Cues|Ekar|Potenza|Centaur|Chorus|Super|EPS|Sora|Tiagra"
    r"|eTap|Frameset|Custom|Founder)\b)", re.I)
# Bianchi's special editions are a colour of the build with the same groupset.
_BIANCHI_EDITIONS = ("Team Replica", "Launch Edition", "Paris-Roubaix", "Tour de France", "Pantani")
_BIANCHI_SPELLING = [(r"\bAll Road\b", "Allroad"), (r"\bCv\b", "CV"), (r"\bD/A\b", "Dura-Ace"), (r"\bGRX(?=\d)", "GRX "),
                     (r"\bRED\b", "Red"), (r"\bSRAM\s+", ""), (r"\s+(?:40T?|55T|B35|Compact|CP)\b", ""),
                     (r"\s+Disc\b", ""),  # a Disc version is the same build, as for Trek
                     (r"\bRival AXS\b", "Rival eTap AXS"), (r"\bRival E1 AXS\b", "Rival eTap AXS E1"),
                     (r"\bRed E1 eTap AXS\b", "Red eTap AXS E1"), (r"\bForce AXS\b", "Force eTap AXS")]
# Bianchi's older names of a model it still sells under another one.
BIANCHI_RENAMED = {"Nirone 7": "Via Nirone 7", "Via Nirone": "Via Nirone 7"}


def bianchi_parts(name):
    """(model, build, edition) of a Bianchi catalogue name: "Oltre Pro Team Replica Ultegra Di2" gives ("Oltre Pro",
    "Ultegra Di2", "Team Replica"); "Oltre XR4 CV Disc Ultegra Di2" gives ("Oltre XR4 CV", "Ultegra Di2", None): CV
    is a frame of its own, Disc the same build; "Dama Bianca Intenso 105" gives ("Intenso", "105 Dama Bianca", None):
    the women's version is a build of its own; a frameset is a model: ("Oltre RC frameset", None, None)."""
    rest, women = name or "", False
    if re.search(r"\bDama Bianca\b", rest):
        rest, women = re.sub(r"\s*\bDama Bianca\b\s*", " ", rest).strip(), True
    for pattern, spelled in _BIANCHI_SPELLING:
        rest = re.sub(pattern, spelled, rest)
    edition = next((e for e in _BIANCHI_EDITIONS if e in rest), None)
    if edition:
        rest = re.sub(r"\s*\b" + re.escape(edition) + r"\b", "", rest)
    rest = re.sub(r"\s+", " ", rest).strip()
    at = _BIANCHI_BUILD_START.search(rest)
    model, build = (rest[:at.start()], rest[at.end():]) if at else (rest, None)
    model = BIANCHI_RENAMED.get(model, model)
    if build and build.lower() == "frameset":
        return model + " frameset", None, edition
    if not build and edition:  # an edition without a groupset of its own is that build ("Pantani")
        build, edition = edition, None
    if women:
        build = (build + " " if build else "") + "Dama Bianca"
    return model, build, edition


# Specialized names a model [S-Works] family [generation] [level] - groupset: "S-Works Tarmac SL8 - Shimano Dura-Ace Di2",
# "Tarmac SL8 Expert - Shimano Ultegra Di2", older ones without the dash: "Tarmac SL7 Expert Ultegra Di2 Disc".
# S-Works is the top level of the model, not a model of its own: "S-Works Tarmac SL8" is the Tarmac SL8, level S-Works.
SPECIALIZED_LEVELS = ("Base", "Sport", "Comp", "Elite", "Expert", "Pro", "S-Level", "S-Works")
_SPECIALIZED_FAMILIES = {"tarmac", "aethos", "allez", "crux", "diverge", "roubaix", "venge", "shiv", "amira", "ruby"}
_SPECIALIZED_GEN = re.compile(r"^(?:SL\d|\d|ViAS)$")
# Special editions are a colour of their build: "S-Works Tarmac SL7 - Sagan Collection", "LTD - Remco Evenepoel".
_SPECIALIZED_EDITIONS = (r"Sagan Collection(?: Overexposed)?(?: LTD)?", r"Founder'?s Edition", r"Team Replica", r"Speed of Light Collection",
                         r"Mixtape(?: LTD)?", r"Built for Legends", r"Remco.*", r"Red Bull.*", r"Demi Dreaming",
                         r"FDJ.*|SD Worx.*|Soudal.*", r"McLaren", r"Blue Tint Fade", r"Limited-Edition", r"Campagnolo LTD",
                         r"Ekar LTD", r"LTD")
_SPECIALIZED_SPELLING = [(r"\bShimano\s+", ""), (r"\bSRAM\s+", ""), (r"\beTAP\b", "eTap"), (r"\bRED\b", "Red"),
                         (r"\bUDi2\b", "Ultegra Di2"), (r"\bDura[ -]?Ace\b|\bDA\b", "Dura-Ace"),
                         (r"\b(Rival|Force|Red|Apex) AXS\b", r"\1 eTap AXS"), (r"\bRed AXS eTap\b", "Red eTap AXS"),
                         (r"^Di2$", "Dura-Ace Di2"), (r"\s*/\s*\S+ Eagle AXS", ""), (r"\bHydraulic Disc\b", "")]
# Specialized generations sold as one model: the generation follows from the model year, as for Trek.
SPECIALIZED_ONE_MODEL = {"Aethos 2": "Aethos"}


def specialized_parts(name):
    """(model, build, edition) of a Specialized catalogue name. The model is [S-Works] family generation, with the
    frame next to it (STR, DSW, Alloy for E5 or alloy), the build the level and the groupset: "Tarmac SL8 Expert -
    Shimano Ultegra Di2" gives ("Tarmac SL8", "Expert Ultegra Di2", None); "S-Works Tarmac SL7 - Sagan Collection"
    gives ("S-Works Tarmac SL7", None, "Sagan Collection"). Disc is the same build; Women's a build of its own; a
    frameset is one model over its generations: ("S-Works Tarmac frameset", None, None)."""
    n = (name or "").replace("–", " - ").replace(":", " -").strip()
    women = "Women's" in n
    n = re.sub(r"\b(?:Men's|Women's)\s*", "", n)
    n = re.sub(r"\bSL (\d)\b", r"SL\1", n)
    n = re.sub(r"\bCruX\b", "Crux", re.sub(r"\bVias\b", "ViAS", n))
    n = re.sub(r"^(S-Works )?Sagan Collection (.*)$", r"\1\2 Sagan Collection", n)
    left, _dash, right = n.partition(" - ")
    frame = bool(re.search(r"\bFrameset\b|\bModule\b", left))
    left = re.sub(r"\s*\b(?:Frameset|TT Disc Module|Module)\b", "", left)
    # An edition can sit at the end of the name ("... LTD"), fill the part
    # after the dash ("- Red Bull 2025 TdF"), or both. Strip every one, so a
    # special edition never becomes a build of its own; the dash part wins
    # as the colour name because it is the more specific one.
    found = []
    stripped = True
    while stripped:
        stripped = False
        for pattern in _SPECIALIZED_EDITIONS:
            in_name = re.search(r"\b(?:%s)$" % pattern, left)
            if in_name and in_name.start() > 0:
                found.append(in_name.group(0))
                left, stripped = left[:in_name.start()].strip(), True
                break
    for pattern in _SPECIALIZED_EDITIONS:
        if right and re.fullmatch(pattern, right):
            found.insert(0, right)
            right = ""
            break
    for pattern in _SPECIALIZED_EDITIONS:
        at_end = re.search(r"\s(?:%s)$" % pattern, right) if right else None
        if at_end and not found:
            found.append(at_end.group(0).strip())
            right = right[:at_end.start()].strip()
            break
    edition = found[0] if found else None
    words = re.sub(r"\s+Disc\b", "", left).split()
    if not words:
        return name, None, None
    works = words[0] == "S-Works"
    words = words[1:] if works else words
    model, gen, level, extra, alloy = [words[0].capitalize() if words[0].lower() != "crux" else "Crux"], None, [], [], False
    frame_words = []
    for word in words[1:]:
        if _SPECIALIZED_GEN.match(word) and gen is None and not level:
            gen = word
        elif word in ("STR", "DSW", "Sprint"):
            frame_words.append(word)
        elif word in ("E5", "Alloy"):
            alloy = True
        elif word == "Carbon":
            pass
        elif word in SPECIALIZED_LEVELS or word in ("EVO", "X1", "Ultralight"):
            level.append(word)
        else:
            extra.append(word)
    if works:
        level.insert(0, "S-Works")
    # The model is the family alone (Tarmac, Diverge, Allez): the generation and the frame (SL8, STR, Alloy, Sprint) are
    # part of the build, after its level: "Expert SL8 Ultegra Di2". The Aethos 2 is the Aethos (SPECIALIZED_ONE_MODEL).
    family = model[0]
    if gen and (family + " " + gen) in SPECIALIZED_ONE_MODEL:
        gen = None
    frame_part = ([gen] if gen else []) + frame_words + (["Alloy"] if alloy else [])
    if frame:  # one frameset model over the family; the generation and S-Works frame are its builds
        return family + " frameset", " ".join(level[:1] + frame_part) or None, edition
    groupset = " ".join(extra + ([right] if right else []))
    for pattern, spelled in _SPECIALIZED_SPELLING:
        groupset = re.sub(pattern, spelled, groupset).strip()
    build = " ".join(level[:1] + frame_part + level[1:] + ([re.sub(r"\s+", " ", groupset)] if groupset else [])) or None
    if women:
        build = (build + " " if build else "") + "Women's"
    return family, build, edition


def bianchi_levels(name):
    """(family, level, build) of a Bianchi name: "Oltre XR4 CV Ultegra Di2" gives ("Oltre", "XR4 CV", "Ultegra Di2");
    the CV stays a level of its own. A frameset is the family's frameset with its level as the build."""
    model, build, _edition = bianchi_parts(name)
    frame = model.endswith(" frameset")
    model = model[:-len(" frameset")] if frame else model
    family = "Via Nirone" if model.startswith("Via Nirone") else model.split(" ")[0]
    level = model[len(family):].strip() or None
    return family + (" frameset" if frame else ""), level, build


# Trek's model is the family (Domane, Madone, Émonda, Checkpoint); the frame (AL, ALR, SL, SLR, RSL) is its level.
_TREK_FAMILIES = ("Speed Concept", "FX Sport")


def trek_levels(name):
    """(family, level, build) of a Trek name: "Madone SL 6 AXS Gen 8" gives ("Madone", "SL", "6 AXS"); a frameset is
    the family's frameset with its level as the build: ("Madone frameset", "SLR", None)."""
    model, build, _gen, _edition = trek_parts(name)
    frame = model.endswith(" frameset")
    model = model[:-len(" frameset")] if frame else model
    family = next((f for f in _TREK_FAMILIES if model == f or model.startswith(f + " ")), model.split(" ")[0])
    level = model[len(family):].strip() or None
    return family + (" frameset" if frame else ""), level, build


# Ridley's model is the family (Grifn, Fenix, Falcn, Noah, Kanzo); the rest of the name before the groupset is the
# level: "Falcn RS 2.0 Shimano Ultegra Di2 2x12" is the Falcn, level "RS 2.0", build "Shimano Ultegra Di2 2x12".
RIDLEY_SPELLING = [(r"^INVENIO\b", "Invenio"), (r"\s*\bDisc\b", ""), (r"\bRoad\b\s*", "")]
_LEVELS = {"Specialized": SPECIALIZED_LEVELS}


def ridley_parts(name):
    """(family, level, build) of a Ridley name: ("Falcn", "RS 2.0", "Shimano Ultegra Di2 2x12"); a frameset is the
    family's frameset model with its level as the build: "Grifn RS Road Frameset" gives ("Grifn frameset", "RS", None)."""
    base, build = split_build({"brand": "Ridley", "name": name}, frames=True)
    for pattern, spelled in RIDLEY_SPELLING:
        base = re.sub(pattern, spelled, base).strip()
    family, _space, level = base.partition(" ")
    if build and is_frameset({"name": build}):
        return family + " frameset", level or None, None
    return family, level or None, build


# Brands whose model is the family ("Teammachine", "Synapse", "Addict"), with its frame versions as levels ("SLR 01",
# "Hi-MOD", "RC") and the builds under each level. Per brand: the spelling that makes names comparable, the families
# (longest first wins), and how the level is found: the words right after the family that are level words ("levels"),
# or everything between the family and the build words at the end ("builds").
LEVEL_BRANDS = {
    "BMC": {
        "spelling": [(r"\bDISC\b|\bDisc\b", ""), (r"\bROAD\b", "Road"), (r"\bRoad (0\d)\b", r"\1 Road"),
                     (r"\bRM (0\d)\b", r"\1"), (r"\bAL X\b", "X AL"), (r"^UnReStricted One \(URS\) V1$", "URS")],
        "families": ["Roadmachine", "Teammachine", "Speedmachine", "Timemachine", "Crossmachine", "Kaius", "URS"],
        "builds": r"ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|LTD|MOD|ICS2|TEAM|FB|FRS|RIVAL|Edition",
    },
    "Cannondale": {
        "spelling": [(r"^700 ", ""), (r"\bDisc\b", ""), (r"\b(?:Hi[- ]?MOD|HiMOD|High-Mod|HM)\b", "Hi-MOD"),
                     (r"\bAl\b", "Aluminium"), (r"^CAAD(\d\d)\b", r"CAAD CAAD\1"), (r"^Super[Ss]ix(?: E[Vv][Oo])?\b", "SuperSix EVO"),
                     (r"^(SuperSix EVO|SystemSix) Carbon\b", r"\1"),  # these are carbon whatever the name says
                     (r"\bRED\b", "Red")],
        "families": ["SuperSix EVO", "SystemSix", "SuperSlice", "Synapse", "Topstone", "SuperX", "CAAD", "Slate"],
        "levels": r"Carbon|Aluminium|Hi-MOD|LAB71|CAAD\d*|Optimo|SE|SM|CX",
    },
    "Scott": {
        "spelling": [],
        "families": ["Speedster", "Addict", "Foil", "Plasma"],
        "levels": r"RC|Gravel",
    },
    # Brands without a list of families: the family is the first word, unless the name starts with a "multi" one.
    "Canyon": {"spelling": [(r"\bDisc\b", ""), (r"\bWMN\b", "Women's")], "multi": ["Grail:ON"],
               "levels": r"CFR|CF|SLX|SL|AL"},
    "Cervelo": {"spelling": [(r"^(\w+)-5\b", r"\1 5")], "levels": r"5"},
    "Cube": {"spelling": [], "multi": ["Cross Race"], "levels": r"C:\d+X?|GTC|AERO|AIR|WS"},
    "Factor": {"spelling": [(r"\s+-\s+", " ")], "levels": r"VAM|SP"},
    "Giant": {"spelling": [(r"^Liv\s+", ""), (r"\bDisc\b", "")], "levels": r"Advanced(?:-Ui2)?|Pro|SLR|SL|AR|CoMax|X"},
    "Lapierre": {"spelling": [], "levels": r"DRS|CF|AL|SL"},
    "Orbea": {"spelling": [], "levels": r"Aero|Race"},
    "Rose": {"spelling": [], "levels": r"FFX|FF|AL"},
    "Wilier": {"spelling": [], "levels": r"SLR|SL|Pro"},
}


def level_parts(brand, name):
    """(model, level, build) of a LEVEL_BRANDS name: "Teammachine SLR 01 TWO" gives ("Teammachine", "SLR 01", "TWO"),
    "Synapse Carbon 105 Disc" ("Synapse", "Carbon", "105"), "Addict RC Pro Frameset" ("Addict frameset", "RC",
    "Pro"); a name of another family (name, None, None). A frameset is a model of its own, as for the other brands."""
    rules = LEVEL_BRANDS[brand]
    n = re.sub(r"\s+", " ", name or "").strip()
    frame = bool(re.search(r"\b(?:Frameset|Module)\b", n, re.I))
    n = re.sub(r"\s*\b(?:Frameset|Module)\b", "", n, flags=re.I)
    for pattern, spelled in rules["spelling"]:
        n = re.sub(r"\s+", " ", re.sub(pattern, spelled, n)).strip()
    women = bool(re.search(r"\bWomen'?s\b", n))
    n = re.sub(r"\s*\bWomen'?s\b", "", n).strip()
    known = rules.get("families") or rules.get("multi", [])
    family = next((f for f in sorted(known, key=len, reverse=True)
                   if n.lower() == f.lower() or n.lower().startswith(f.lower() + " ")), None)
    if not family and "families" not in rules and n:
        family = n.split(" ")[0]
    if not family:
        return name, None, None
    words = n[len(family):].split()
    if "builds" in rules:
        at = len(words)
        while at and re.fullmatch(rules["builds"], words[at - 1], re.I):
            at -= 1
        level, build = words[:at], words[at:]
    else:
        at = 0
        while at < len(words) and re.fullmatch(rules["levels"], words[at]):
            at += 1
        level, build = words[:at], words[at:]
    build = " ".join(build + (["Women's"] if women else [])) or None
    return family + (" frameset" if frame else ""), " ".join(level) or None, build


def build_level(model):
    if model.get("brand") in SITE_BUILD_BRANDS and (site_split(model)[1] or "").split(" ")[0] == "Frameset":
        return "Frameset"  # the framesets of a model: its last level
    return _build_level(model)


def _build_level(model):
    """The level a build starts with ("Expert" of Specialized's "Expert Ultegra Di2", "S-Works", Ridley's "RS"), which
    the model page puts first; None for other brands and a build without one."""
    if model.get("brand") in LEVEL_BRANDS:
        return level_parts(model["brand"], model["name"])[1]
    if model.get("brand") == "Ridley":
        return ridley_parts(model["name"])[1]
    if model.get("brand") == "Trek":
        return trek_levels(model["name"])[1]
    if model.get("brand") == "Bianchi":
        return bianchi_levels(model["name"])[1]
    levels = _LEVELS.get(model.get("brand"))
    if not levels:
        return None
    build = site_split(model)[1] or ""
    return next((level for level in levels if build == level or build.startswith(level + " ")), None)


def site_split(model):
    """(model name, build) as the site groups a catalogue entry: one tile and one model page per model, with its
    builds as pills. ("Noah", "Fast 3.0 Shimano Ultegra Di2 2x12"), ("Madone", "SL 6 AXS"); a frameset is a build of
    its family, under the level "Frameset": ("Madone", "Frameset SL"); other brands (name, None)."""
    name, build = _site_parts(model)
    if name.endswith(" frameset") and model.get("brand") in SITE_BUILD_BRANDS:
        return name[:-len(" frameset")], " ".join(["Frameset"] + ([build] if build else []))
    return name, build


def _site_parts(model):
    if model.get("brand") == "Trek":
        family, level, build = trek_levels(model["name"])
        return family, " ".join(p for p in (level, build) if p) or None
    if model.get("brand") == "Bianchi":
        family, level, build = bianchi_levels(model["name"])
        return family, " ".join(p for p in (level, build) if p) or None
    if model.get("brand") == "Specialized":
        return specialized_parts(model["name"])[:2]
    if model.get("brand") in LEVEL_BRANDS:
        family, level, build = level_parts(model["brand"], model["name"])
        return family, " ".join(p for p in (level, build) if p) or None
    if model.get("brand") == "Ridley":
        family, level, build = ridley_parts(model["name"])
        return family, " ".join(p for p in (level, build) if p) or None
    return split_build(model)


def same_model(a, b):
    """Two entries of one model for the matching: its builds and its frameset ("Noah Fast 3.0 Frameset")."""
    return a["brand"] == b["brand"] and split_build(a, frames=True)[0] == split_build(b, frames=True)[0]


def without_build(model):
    """The entry under its model's name ("Noah Fast 3.0"), for the checks of the model's words; others as they are."""
    base, build = split_build(model, frames=True)
    return dict(model, name=base) if build else model


def build_label(model):
    """The build as the switcher names it: "Ultegra Di2 2x12" (without the brand of the groupset), "6 AXS"."""
    build = site_split(model)[1]
    if not build:
        return None
    return re.sub(r"(?:^|(?<=\s))(?:Shimano|SRAM|Campagnolo)\s+", "", build, flags=re.I)


def is_frameset(model):
    return bool(re.search(r"\bframe\s*set\b|\bframeset\b", model["name"], re.I))


def _build_order(m):
    """Builds as the switcher lists them: by their number ("5", "6 AXS", "7"; Trek) or level ("Comp", "Expert";
    Specialized), then spec tier low to high, then price."""
    number = re.search(r"\b\d+\b", build_label(m) or "") if m["brand"] == "Trek" else None  # Bianchi's "105" is no number
    level = build_level(m)
    framed = level == "Frameset"  # the framesets last
    first = (0 if framed else _LEVELS[m["brand"]].index(level) + 1 if level and m["brand"] in _LEVELS
             else int(number.group()) if number else 0)
    # Specialized's generations are in the build ("Expert SL8 Ultegra Di2"): the newest first within a level
    gen = re.search(r"\bSL(\d)\b", build_label(m) or "") if m["brand"] == "Specialized" else None
    return (framed, first, -int(gen.group(1)) if gen else 0, model_tier(m) or 0, m.get("price_eur") or 1e9, m["name"])


_VERSION = re.compile(r"(SL\d)\b|(\d{1,2})(?=$|[\s+\-.])")


def build_version(model):
    """The version a build's name gives after its level, which the model page's second row of choices picks
    from: Trek's "6" of "SL 6 Di2", Canyon's "8" of "CF SLX 8 Di2", Giant's "1" of "Advanced 1+ - Di2", a
    Specialized generation ("SL7" of "Expert SL7 Ultegra Di2"); None when the name has none (a groupset, "Base")."""
    label = build_label(model) or ""
    level = build_level(model)
    if level and label.startswith(level):
        label = label[len(level):]
    found = _VERSION.match(label.strip())
    return (found.group(1) or found.group(2)) if found else None


def build_groupset(model):
    """The groupset of a build as the model page's build list names it ("Shimano 105 Di2" for the sheet's "Shimano
    105 R7150 Di2"): the one detect_groupset reads in the sheet's groupset part, else that part as it is; None without one."""
    part = next((short for label, short, _t in key_parts(spec_groups(model), limit=5) if label == "Groupset"), None)
    if not part:
        return None
    found = detect_groupset(part)
    return groupset_name(found) if found else part


def _representative(entries):
    """The entry that stands for a build sold over several generations or in an edition: the one on sale,
    the plain one rather than an edition, the newest generation, the cheapest."""
    def rank(m):
        _model, _build, gen, edition = (trek_parts(m["name"]) if m["brand"] == "Trek" else
                                         (None, None, None, bianchi_parts(m["name"])[2]) if m["brand"] == "Bianchi"
                                         else (None, None, None, specialized_parts(m["name"])[2])
                                         if m["brand"] == "Specialized" else (None, None, None, None))
        return (catalogue_status(m)[0] != "current", bool(edition), -(gen or 0),
                -(scrape_year(m) or 0), m.get("price_eur") or 1e9, m["name"])
    return min(entries, key=rank)


def builds_of(model, models, split=None):
    """Every build of this entry's model, one entry each (a build of several generations or editions is one), in
    the switcher's order; [] for a model without builds and for a frameset. The site groups by site_split; the
    matching passes split=split_build, its own narrower models (the Noah Fast 3.0 apart from the Noah 3.0)."""
    split = split or site_split
    base, build = split(model)
    if model.get("brand") not in SITE_BUILD_BRANDS or (not build and not base):
        return []
    same = [m for m in models if m["brand"] == model["brand"] and split(m)[0] == base]
    by_label = {}
    for m in same:
        by_label.setdefault((build_label(m) if split is site_split else split(m)[1]) or "", []).append(m)
    if len(by_label) < 2 and not build:
        return []
    return sorted((_representative(entries) for entries in by_label.values()), key=_build_order)


def scrape_year(model):
    """The model year of our own catalogue scrape: the year the brand gives the bike (Giant, Trek and others list
    next year's bikes from the autumn on), else the year of the scrape date. None without a scrape (an archived line)."""
    if not model.get("seen_on"):
        return None
    return int(model.get("model_year") or model["seen_on"][:4])


def newest_year(model, today):
    """The newest model year a model still on sale can have: this year, or next year's that the brand already lists."""
    return max(today.year, scrape_year(model) or 0)


def _unlisted_generation(plain, gens):
    """Whether a model name gives a generation in the way the lineage's names do ("sl6", "gen 3": letters and a
    number) with a number the lineage doesn't list."""
    listed = {}
    for g in gens:
        m = re.fullmatch(r"([a-z]+)\s*(\d+)", g[2] or "")
        if m:
            listed.setdefault(m.group(1), set()).add(m.group(2))
    return any(m.group(1) not in numbers for word, numbers in listed.items()
               for m in re.finditer(rf"\b{word}\s*(\d+)\b", plain))


def generation(model):
    """The generation the model belongs to: {"first", "last" (None = still sold), "name", "earlier": [(first, last,
    name)], "note"}, from the hand-entered lineages (LINEAGES), else the generation table (GENERATIONS), else None.
    The years are model years; first is the real launch, which can be before our oldest spec sheet."""
    plain = _plain(model["name"])
    for brand, pattern, gens in LINEAGES:
        if brand != model["brand"] or not re.search(pattern, plain):
            continue
        named = [g for g in gens if g[2] and re.search(r"\b" + g[2].replace(" ", r"\s*") + r"\b", plain)]
        if named:
            mine = named[-1]
        elif _unlisted_generation(plain, gens):
            # The name gives a generation the table doesn't list (a "Tarmac SL2"): not the newest one we know.
            return None
        else:
            # The newest model year we have under this very name (a predecessor's sheet has a sheet_name).
            own = [int(y) for y, e in ((model.get("year_specs") or {}).get("years") or {}).items()
                   if e.get("specs") and not e.get("sheet_name")] + [int(y) for y in model.get("photo_years") or []]
            if scrape_year(model):
                own.append(scrape_year(model))
            newest = max(own) if own else None
            if newest and newest < gens[0][0]:
                # Older than every generation entered for this line (the 2020 Domane AL 3): one we don't list. The
                # family's table is no guide either (the carbon Domane's Gen 2 ended a year before the AL's), so
                # its sheets alone tell its years.
                return None
            mine = next((g for g in reversed(gens) if newest and g[0] <= newest), gens[-1])
        at = gens.index(mine)
        return {"first": mine[0], "last": mine[1], "name": mine[3], "note": Msg(LINEAGES_NOTE), "source": "lineage",
                "earlier": [(g[0], g[1], g[3]) for g in gens[:at]]}
    gen = generation_of(model["name"])
    years = GENERATIONS.get((model["brand"], family_of(model["name"]), gen))
    if not years:
        return None
    earlier = sorted((y[0], y[1], f"{model['name'].split()[0]} Gen {g}") for (b, f, g), y in GENERATIONS.items()
                     if b == model["brand"] and f == family_of(model["name"]) and g < gen)
    return {"first": years[0], "last": years[1], "name": None, "note": Msg(GENERATIONS_NOTE), "earlier": earlier,
            "source": "table"}


def model_years(model, today=None):
    """(first, last or None for still sold, source message), or None when nothing tells us.

    The hand-entered generation table wins; otherwise the model years in the brand's photo file
    names, running to "now" while the newest scrape still lists the model.
    """
    gen = generation(model)
    if gen:
        return gen["first"], gen["last"], gen["note"]
    seen = model.get("photo_years") or []
    if not seen:
        return None
    still_sold = catalogue_status(model, today)[0] == "current"
    return seen[0], None if still_sold else seen[-1], Msg(
        "From the model years in {brand}'s own photos; earlier years may be missing.", brand=model["brand"])


def sheet_years(model, today=None):
    """Like model_years, from the years with a spec sheet sold under this very name (a predecessor's
    sheet has a sheet_name), for the model page when nothing else tells us. Not used for the price
    and age checks."""
    sheets = sorted(int(y) for y, e in ((model.get("year_specs") or {}).get("years") or {}).items()
                    if e.get("specs") and not e.get("sheet_name"))
    if not sheets:
        return None
    still_sold = catalogue_status(model, today)[0] == "current"
    return sheets[0], None if still_sold else sheets[-1], Msg(
        "From the spec sheets of earlier model years that {brand} or the Wayback Machine still has;"
        " earlier years may be missing.", brand=model["brand"])


def archived_line(model):
    """A line the brand no longer sells, from its own old pages or a shop's (seed.add_archived): never in a scrape."""
    source = model.get("source_file") or ""
    return any(part in source for part in ("years/archived/", "years/brandsites/lines/", "years/mantel/lines/", "years/uk/lines/"))


def catalogue_status(model, today=None):
    """Whether the brand still sells the model: (status, message).

    status is "current", "discontinued" (its generation ended, or the brand's newest scrape no
    longer lists it) or "unknown" (no scrape history).
    """
    today = today or date.today()
    gen = generation(model)
    missed, last = model.get("missed_scrapes"), model.get("last_seen")
    # A hand-entered lineage's end only counts once the brand stops listing the model: a version can outlive its
    # generation (the Tarmac SL7 Sport after the SL8 came).
    if gen and gen["last"] and gen["last"] < today.year and (gen["source"] == "table" or missed):
        return "discontinued", Msg("Discontinued: this generation was sold until {year}.", year=gen["last"])
    if archived_line(model):  # a line the brand no longer sells (seed.add_archived)
        sheets = [int(y) for y in ((model.get("year_specs") or {}).get("years") or {})]
        if sheets:
            return "discontinued", Msg("Discontinued: this generation was sold until {year}.", year=max(sheets))
        return "discontinued", Msg("Discontinued: no longer in the {brand} catalogue.", brand=model["brand"])
    if missed is None:
        return "unknown", Msg("Not checked against the catalogue yet.")
    if missed:
        return "discontinued", Msg("Discontinued: missing from the newest catalogue scrape ({latest}),"
                                   " last seen {date}.", latest=model["latest_scrape"], date=last)
    return "current", Msg("In the {brand} catalogue on {date}.", brand=model["brand"], date=last)


def discipline_of(model):
    """The brand-independent discipline key (reference.DISCIPLINES) for a catalogue model, or "other"."""
    toks = set(_tokens(model["name"]))
    for key, words in NAME_WORDS.items():
        if toks & set(words):
            return key
    family = family_of(model["name"])
    for key, brands in FAMILY_DISCIPLINES.items():
        if family in brands.get(model["brand"], []):
            return key
    category = _plain(model.get("category"))
    for key, words in CATEGORY_WORDS.items():
        if any(w in category for w in words):
            return key
    return "other"


# The order of the group tabs on the model page: the parts that tell builds apart first.
SPEC_TAB_ORDER = ["Drivetrain", "Brakes", "Wheels & tyres", "Frame & fork", "Cockpit", "Saddle & seatpost"]


def spec_tab_order(groups):
    """[(group label, rows)] in SPEC_TAB_ORDER, any other group after them in its own order."""
    rank = {label: i for i, label in enumerate(SPEC_TAB_ORDER)}
    return sorted(groups, key=lambda g: rank.get(g[0], len(rank)))


def spec_groups(model):
    """The model's spec sheet as [(group label, [(english label, dutch label, value)])], in SPEC_GROUPS order."""
    rows, seen = {}, set()
    for raw, value in model["specs"].items():
        group, en, nl = SPEC_LABELS.get(raw, ("other", raw.replace("_", " "), raw.replace("_", " ")))
        if "Motor" not in model["specs"]:
            group = NO_MOTOR_GROUP.get(group, group)
        if en in seen or not str(value).strip():
            continue
        seen.add(en)
        rows.setdefault(group, []).append((en, nl, html.unescape(str(value))))
    return [(label, rows[key]) for key, label in SPEC_GROUPS if key in rows]


FIRST_SPEC_YEAR = 2018  # the specs-per-year table on the model page starts here


def _same(a, b):
    return re.sub(r"\s+", " ", _plain(html.unescape(str(a)))).strip(" .") == \
        re.sub(r"\s+", " ", _plain(html.unescape(str(b)))).strip(" .")


def shown_price(model):
    """(price, german) the price tag shows for a model: its own list price, else the newest year's price we know
    (from the archive, or the German list price as a fallback, then german is True); (None, False) when none."""
    if model.get("price_eur"):
        return model["price_eur"], False
    for tab in reversed(year_tabs(model)):
        if tab.get("price"):
            return tab["price"], bool(tab.get("price_german"))
    return None, False


def year_tabs(model, today=None):
    """One tab per catalogue year from FIRST_SPEC_YEAR (or the model's earliest sheet) to this year, for
    the spec sheet on the model page.

    Each tab is {year, state, captured, ts, url, price, specs, tiers, changed, moves, earlier, generation}. state is
    "scrape" (our own catalogue scrape), "archive" (a Wayback Machine copy of the brand's page),
    "unreadable" (a copy without a spec list), "none" (no copy of the model's page that year) or
    "unchecked" (the archive wasn't searched for this brand). specs and tiers are as spec_groups()
    and spec_tiers() give them, and changed holds the English labels whose value differs from the
    previous year with specs; moves maps those that are rated both years to "up" or "down". Rows
    keep one order across the years. earlier is true for a year of an earlier generation, as the
    age check has it (catalogue_years); generation is then what year_generations knows of it, else None.
    """
    today = today or date.today()
    found = model.get("year_specs") or {}
    archived, checked = found.get("years") or {}, set(found.get("checked") or [])
    own_year = scrape_year(model)
    tabs, before, before_tiers = [], None, None
    catalogue = catalogue_years(model)  # the same generations the age check marks
    generations = year_generations(model)
    # Earlier years only show for a model that has a sheet from then (Giant keeps some 2017 pages).
    first = min([FIRST_SPEC_YEAR] + [int(y) for y, e in archived.items() if e.get("specs")])
    # A brand that still lists an earlier model year (Ridley's 2024 Grifn A in 2026) brought out no newer one: the
    # years after it up to the scrape are that same bike, so they get no struck-through tab of their own.
    carried = range(own_year + 1, int(model["seen_on"][:4]) + 1) if own_year else range(0)
    for year in range(first, max(today.year, own_year or 0) + 1):
        entry = archived.get(str(year))
        if year in carried and not entry:
            continue
        if year == own_year:
            tab = {"state": "scrape", "captured": model["seen_on"], "url": model.get("url"), "price": model.get("price_eur")}
            sheet = model["specs"]
        elif entry:
            tab = dict(entry, state="archive" if entry.get("specs") else "unreadable")
            sheet = entry.get("specs")
        else:
            tab, sheet = {"state": "none" if year in checked else "unchecked"}, None
        tab["year"] = year
        listed = (found.get("list_prices") or {}).get(str(year))
        if not tab.get("price") and listed:
            tab.update(price=listed["price"], price_german=True, price_url=listed["url"])
        tab["earlier"] = catalogue.get(year, (None, False))[1]
        tab["generation"] = generations.get(year)
        if sheet:
            this = dict(model, specs=sheet)
            tab["specs"], tab["tiers"] = spec_groups(this), spec_tiers(this, year, today)
            values = {en: v for _g, rows in tab["specs"] for en, _nl, v in rows}
            tab["changed"] = set() if before is None else {
                en for en in values.keys() | before.keys() if not _same(values.get(en, ""), before.get(en, ""))}
            # A changed part rated both years is an upgrade or a downgrade on the year before. Parts are compared
            # as new: the age drop differs between the years and says nothing about the part itself.
            as_new = dict(tab["tiers"]["rows"], **{en: a["new"] for en, a in tab["tiers"]["aged"].items()})
            tab["moves"] = {en: "up" if as_new[en] > before_tiers[en] else "down"
                            for en in tab["changed"] if en in as_new and en in (before_tiers or {})
                            and as_new[en] != before_tiers[en]}
            before, before_tiers = values, as_new
        tabs.append(tab)
    _same_order(tabs)
    return tabs


def _same_order(tabs):
    """Put every year's rows in one order, so a part sits on the same line in each year: the order of
    our own scrape first, then labels only older sheets have, where they first turn up."""
    sheets = [t for t in tabs if t.get("specs")]
    sheets.sort(key=lambda t: t["state"] != "scrape")  # stable: the rest stay oldest first
    order = {}
    for t in sheets:
        for _group, rows in t["specs"]:
            for en, _nl, _v in rows:
                order.setdefault(en, len(order))
    for t in sheets:
        t["specs"] = [(group, sorted(rows, key=lambda r: order[r[0]])) for group, rows in t["specs"]]


# ---------------------------------------------------------------- tiers

def part_tier(parts, text):
    """The tier (1-5) of a part from its spec text, trying each part table in turn, or None."""
    return _part_tier(parts, text)[0]


def _part_tier(parts, text):
    """(tier, the part table that rated it) or (None, None)."""
    low = _plain(html.unescape(text or ""))
    for part in parts:
        if part == "groupset":
            found = detect_groupset(low)
            if found:
                return found["tier"], part
            continue
        for tier, pattern in PART_TIERS[part]:
            if re.search(pattern, low):
                return tier, part
    return None, None


def groupset_age_drop(year, today=None):
    """How many tiers a groupset on a bike of model `year` drops for its age: one per GROUPSET_AGE_STEP years,
    at most GROUPSET_AGE_MAX_DROP. 0 without a year."""
    if not year:
        return 0
    age = (today or date.today()).year - int(year)
    return max(0, min(GROUPSET_AGE_MAX_DROP, age // GROUPSET_AGE_STEP))


def sheet_year(model):
    """The model year of the model's own spec sheet: its newest archived sheet for a line the brand no longer
    sells, otherwise the year we scraped it. None when nothing tells us."""
    if archived_line(model):
        sheets = [int(y) for y, e in ((model.get("year_specs") or {}).get("years") or {}).items() if e.get("specs")]
        if sheets:
            return max(sheets)
    return scrape_year(model)


def weight_kg(text):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*kg", text or "", re.I)
    return float(m.group(1).replace(",", ".")) if m else None


# The frame size a weight is given for: "Size 54", "en taille M", "maat 56", "taglia M", "Größe L", or Trek's
# "56 cm - 8.06 kg"
_WEIGHT_SIZE = re.compile(r"\b(?:size|maat|taille|taglia|gr(?:ö|oe)(?:ss|ß)e|talla|storlek|str\.?)\s*:?\s*"
                          r"([2-4]?X{0,3}[SML](?:/[SML])?|\d{2}(?:\.5)?)(?:\s*cm)?\b|^\s*(\d{2}(?:\.5)?)\s*cm\s*[-–]"
                          r"|kg\s*\(\s*([2-4]?X{0,3}[SML]|\d{2})\s*\)", re.I)


def weight_short(text, lang="nl"):
    """A spec sheet's weight as the model page's tile shows it: the number and the size it is for, "8,5 kg (M)",
    without the brands' footnotes ("*Poids basés sur les cadres peints...", "as pictured with all accessories").
    Grams under 3 kg stay grams (a frame). None when the text gives no weight (Giant's "The most accurate way to
    determine any bike's weight is to have your local dealer weigh it")."""
    text = text or ""
    kg = weight_kg(text)
    m = re.search(r"(\d{3,5})\s*g(?:r|ram)?\b", text) if kg is None else None
    if kg is None and m:
        grams = int(m.group(1))
        kg = grams / 1000 if grams >= 3000 else None
        if kg is None:
            shown = f"{grams} g"
    if kg is None and not m:
        return None
    if kg is not None:
        if not 0.5 <= kg <= 40:
            return None
        number = f"{kg:.2f}".rstrip("0").rstrip(".") if kg != int(kg) else f"{kg:.0f}"
        shown = (number.replace(".", ",") if lang == "nl" else number) + " kg"
    size = _WEIGHT_SIZE.search(text)
    size = size and (size.group(1) or size.group(2) or size.group(3))
    return f"{shown} ({size.upper()})" if size else shown


def weight_tier(model, text):
    limits, kg = WEIGHT_TIERS.get(discipline_of(model)), weight_kg(text)
    if not limits or not kg:
        return None
    return 5 - sum(kg > limit for limit in limits)


def _round(x):
    return int(x + 0.5)


# The parts the model page header lists beside the photo: (label, spec rows to try in order).
KEY_PARTS = (("Frame", ("Frame", "Frame material")),
             ("Groupset", ("Rear derailleur", "Drivetrain", "Shifters", "Crankset")),
             ("Wheels", ("Front wheel", "Rims", "Rear wheel")),
             ("Brakes", ("Brakes", "Rear brake", "Brake type")),
             ("Weight", ("Weight",)))


def key_parts(specs, tier_rows=None, limit=4):
    """The main parts of a spec sheet (from spec_groups) for the model page header:
    [(label, short value, tier or None)], at most `limit`, weight only when a part is missing.
    The short value is the part's name, the text before its first comma."""
    values = {en: value for _group, rows in specs or [] for en, _nl, value in rows}
    parts = []
    for label, keys in KEY_PARTS:
        key = next((k for k in keys if str(values.get(k) or "").strip()), None)
        if key:
            short = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(values[key]))).split(",")[0].strip(" .;")
            if label == "Groupset":  # "SRAM Rival Rear Derailleur" names the groupset as "SRAM Rival"
                short = re.sub(r"\s+(rear derailleur|achterderailleur)$", "", short, flags=re.I) or short
            parts.append((label, short, (tier_rows or {}).get(key)))
    return parts[:limit]


def spec_tiers(model, year=None, today=None):
    """Tiers for the model's spec sheet: {"rows": {english label: tier}, "groups": {group label: tier},
    "overall": tier or None, "lagging": [group labels two or more tiers below the overall],
    "aged": {english label: {"new": tier when new, "age": years}}, "age": years or None}.

    A group's tier is the rounded mean of its rated rows; the overall tier weighs the groups by
    TIER_WEIGHTS. The frame group counts the frame itself, not the fork, when the frame is rated.
    Without a rated frame or drivetrain there is no overall tier.

    `year` is the sheet's model year (sheet_year of the model when not given). Rows rated by their groupset
    name drop a tier or two for the bike's age (groupset_age_drop); "aged" lists them with their tier new.
    """
    year = year or sheet_year(model)
    drop = groupset_age_drop(year, today)
    age = (today or date.today()).year - year if year else None
    rows, by_group, frame, aged = {}, {}, [], {}
    for raw, value in model["specs"].items():
        group, en, _nl = SPEC_LABELS.get(raw, ("other", raw, raw))
        if "Motor" not in model["specs"]:
            group = NO_MOTOR_GROUP.get(group, group)
        if en in rows:
            continue
        if group == "weight" and en == "Weight":
            tier = weight_tier(model, str(value))
        elif raw in SPEC_PARTS:
            text = f"{value} {model['name']}" if SPEC_PARTS[raw] == ("frame",) else str(value)
            tier, part = _part_tier(SPEC_PARTS[raw], text)
            if tier and part == "groupset" and drop and tier > 1:
                aged[en] = {"new": tier, "age": age}
                tier = max(1, tier - drop)
        else:
            tier = None
        if tier:
            rows[en] = tier
            by_group.setdefault(group, []).append(tier)
            if SPEC_PARTS.get(raw) == ("frame",):
                frame.append(tier)
    if frame:
        by_group["frame"] = frame
    groups = {key: _round(sum(ts) / len(ts)) for key, ts in by_group.items()}
    weighted = [(TIER_WEIGHTS[k], t) for k, t in groups.items() if k in TIER_WEIGHTS]
    overall = None
    if "frame" in groups or "drivetrain" in groups:
        overall = _round(sum(w * t for w, t in weighted) / sum(w for w, _t in weighted))
    labels = dict(SPEC_GROUPS)
    return {"rows": rows, "groups": {labels[k]: t for k, t in groups.items()}, "overall": overall,
            "lagging": [labels[k] for k, t in groups.items() if overall and t <= overall - 2],
            "aged": aged, "age": age}


def model_tier(model):
    return spec_tiers(model)["overall"]


def _numbered(tokens):
    """The (word, number) pairs in a token list: "Tarmac SL 7 Gen 4" gives {("sl", "7"), ("gen", "4")}."""
    return {(a, b) for a, b in zip(tokens, tokens[1:]) if a.isalpha() and b.isdigit()}


def conflicts(model, text):
    """Where the ad names another version of a numbered part of this model's name: [("SL9", "SL7")] when the
    model is an SL9 and the ad says SL7. Only the name before the " - " counts, so "Shimano 105" in the build
    can't clash with "Shimano 11 speed"."""
    ad_toks = _tokens(text)
    ad_pairs = _numbered(ad_toks)
    # (for a brand that names its builds, the model part: "GRX 600" in the build is no version of the model)
    name_toks = _tokens(split_build(model, frames=True)[0].split(" - ")[0])
    found = []
    for part, number in sorted(_numbered(name_toks)):
        # A frame size after the name ("Madone gen8 SL (56)") is no version: no model is an SL 56;
        # neither is a year ("Noah Fast 2020" is no Noah Fast 2020).
        # A brand that names its builds: "Noah 105" is a Noah with 105, not a Noah version 105.
        said = sorted({n for w, n in ad_pairs if w == part and not 44 <= int(n) <= 64
                       and not re.fullmatch(r"(?:19|20)\d\d", n)
                       and not (model.get("brand") in BUILD_BRANDS and int(n) >= 100 > int(number))})
        if said and number not in said:
            label = "Gen " if part == "gen" else part.upper() if len(part) <= 3 else part.title()
            found.append((f"{label}{number}", "/".join(f"{label}{n}" for n in said)))
    # A tier one letter off: the ad says SLR and this model is an SL (or AL for ALR, CF for CFR).
    for tok in dict.fromkeys(t for t in name_toks if t.isalpha() and 2 <= len(t) <= 4 and t not in ad_toks):
        said = sorted({t for t in ad_toks if t.isalpha() and t not in name_toks and abs(len(t) - len(tok)) == 1
                       and (t.startswith(tok) or tok.startswith(t))})
        if said:
            found.append((tok.upper(), "/".join(t.upper() for t in said)))
    # Trek's names before 2017 ("Madone 5.0") belong to none of our models: the ad's digit isn't our tier.
    dotted = model.get("brand") == "Trek" and re.search(TREK_DOTTED_NAME, _plain(text))
    if dotted and not re.search(TREK_DOTTED_NAME, _plain(model["name"])):
        ours = re.search(r"\b(?:slr?|alr?)\s*\d\b|\bgen\s*\d\b", _plain(model["name"]))
        found.append(((ours.group(0) if ours else model["name"]).upper(), dotted.group(1)))
    return found


def _colour_named(model, text):
    """Whether the ad names one of this model's colourways in full ("Navy Carbon Smoke/Viper Red"); a plain
    colour ("zwart") says little, so a name needs two words or more."""
    ad = " ".join(re.findall(r"[a-z]+", _plain(text)))
    names = set(model.get("colors") or [])
    names |= {c for e in (model.get("year_specs") or {}).values() if isinstance(e, dict) for c in e.get("colours") or []}
    for name in names:
        words = re.findall(r"[a-z]+", _plain(name))
        if len(words) >= 2 and f" {' '.join(words)} " in f" {ad} ":
            return True
    return False


FRAME_ONLY = re.compile(r"\b(?:frame\s*set|framekit|frame[\s-]*only|alleen\s+(?:het\s+)?frame|enkel\s+(?:het\s+)?frame"
                        r"|los\s+frame|frame\s*(?:\+|en|and|&)\s*(?:vork|fork))\b", re.I)
COMPLETE_BIKE = re.compile(r"\b(?:compleet|complete|groe?pset|groupset|wielen|wielset|wheels?|wheelset)\b", re.I)


def match_models(models, title, description="", claims=None):
    """Rank catalogue models for a listing. Returns [(score, model)] best first."""
    claims = claims or read_claims(title, description)
    title_toks = set(_tokens(title))
    all_toks = title_toks | set(_tokens(description))
    says_gen = "gen" in all_toks or "generatie" in all_toks
    # The generation numbers the ad names ("gen 4", "generatie 3"): a Domane SL 5 Gen 5 must not count the
    # "5" of "SL 5" as its generation.
    ad_gens = set(re.findall(r"\bgen(?:eratie)?\.?\s*(\d+)\b", f"{title} {description}".lower()))
    # The words this brand uses in its model names (SLR, Expert, Pro), for the title words a model lacks.
    brand_toks = {}
    for m in models:
        # (for a brand that names its builds, from the model part: "GRX" is a build word, not a model word)
        brand_toks.setdefault(m["brand"], set()).update(_tokens(split_build(m, frames=True)[0].split(" - ")[0]))
    title_words = {t for w in title.split() if not re.fullmatch(ELECTRONIC, w.lower()) for t in _tokens(w)
                   if not t.isdigit()}
    # A complete bike (a groupset, wheels, "compleet") is no frameset, unless the ad says it sells only the frame.
    text = f"{title} {description}"
    complete = not FRAME_ONLY.search(text) and bool(claims["groupset"] or COMPLETE_BIKE.search(text))
    electronic = says_electronic(text)
    # A bike sold with rim brakes and as a "Disc" next to it (the 2018 Émonda SLR 8 and SLR 8 Disc, check 216): the
    # ad's brakes pick between the two, as "schijfremmen" doesn't match the "Disc" in the name.
    twins = Counter((m["brand"], re.sub(r"\s+Disc\b", "", m["name"], flags=re.I)) for m in models)
    ranked = []
    for model in models:
        if claims["brand"] and model["brand"] != claims["brand"]:
            continue
        # The model's own name, or a name it was sold under in one of its years ("Émonda SL 6 Di2" for the
        # 2023 Émonda SL 6): the name the ad fits best.
        scores = [score_name(model, name, title, title_toks, all_toks, says_gen, ad_gens, brand_toks, title_words,
                             claims) for name in [model["name"]] + sorted(sold_as(model))]
        scores = [sc for sc in scores if sc is not None]
        if not scores:
            continue
        score = max(scores)
        if complete and discipline_of(model) == "frames":
            score -= 2.0
        elif model["brand"] in BUILD_BRANDS and is_frameset(model) and not FRAME_ONLY.search(text):
            score -= 1.0  # a model with builds: the frameset only when the ad says it sells the frame
        group = detect_groupset(groupset_text(model)) if electronic is not None else None
        if group and bool(group.get("electronic")) != electronic:
            score -= 0.5  # the ad says Di2 and this build shifts by cable, or the other way round
        if claims["brakes"] and twins[(model["brand"], re.sub(r"\s+Disc\b", "", model["name"], flags=re.I))] > 1:
            # (the one of the pair without "Disc" in its name has rim brakes when its sheet doesn't say: Giant's
            # 2016-2020 TCR Advanced Pro 1 next to the TCR Advanced Pro 1 Disc, check 105)
            ours = ref_brakes(model) or ("Disc" if re.search(r"\bDisc\b", model["name"], re.I) else "Rim")
            score += 0.5 if ours == claims["brakes"] else -0.5
        if _colour_named(model, f"{title} {description}"):
            score += 1.0  # the seller copied the brand's colour name: that colourway's model
        ranked.append((round(score, 2), model))
    # A model whose every year another model has as a year it was sold under that name (the catalogue has the
    # 2023 Émonda SL 6 Di2 both on its own and as the Émonda SL 6's 2023): that other model, with all its years.
    covered = {}
    for _score, m in ranked:
        for y, e in ((m.get("year_specs") or {}).get("years") or {}).items():
            if e.get("sheet_name") in sold_as(m):
                covered.setdefault((m["brand"], e["sheet_name"]), set()).add(y)
    ranked = [(sc, m) for sc, m in ranked
              if not (own_years(m) and own_years(m) <= covered.get((m["brand"], m["name"]), set()))]
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["price_eur"] or 0))
    return ranked


def sold_as(model):
    """The other names a model was sold under in some of its years (the sheet_name of its year sheets), when
    they're the same version with more words ("Émonda SL 6 Di2" for an Émonda SL 6), not a predecessor
    ("Tarmac SL7", "S-Works Tarmac Disc" for an SL9)."""
    return {e["sheet_name"] for e in ((model.get("year_specs") or {}).get("years") or {}).values()
            if e.get("sheet_name") and e["sheet_name"] != model["name"] and not conflicts(model, e["sheet_name"])
            and set(_tokens(model["name"].split(" - ")[0])) <= set(_tokens(e["sheet_name"]))}


def own_years(model):
    """The model years a model has a sheet of under its own name."""
    return {y for y, e in ((model.get("year_specs") or {}).get("years") or {}).items()
            if e.get("specs") and not e.get("sheet_name")}


def score_name(model, name, title, title_toks, all_toks, says_gen, ad_gens, brand_toks, title_words, claims):
    """match_models' score of a model under this name, or None when the ad doesn't name its family."""
    named = dict(model, name=name)
    name_toks = _tokens(name)
    family = [t for t in name_toks if t not in ("s", "works")][:1]
    if not family or family[0] not in all_toks:
        return None  # the model family (Domane, Ultimate, Tarmac in "S-Works Tarmac") must be named
    # The seller names another version: an SL7 is not an SL9 (Gen has its own rule below).
    # A tier one letter off (SL for SLR) weighs half: the ad's own model may simply not be in the catalogue.
    clashes = sum(1 if any(c.isdigit() for c in ours) else 0.5
                  for ours, _ in conflicts(named, title) if not ours.startswith("Gen"))
    score = 0.0
    skip_next = False
    # A brand that names its builds: the build's words ("Shimano Ultegra Di2 2x12") only count when the ad has
    # them, so an ad with another groupset still lands on the right model; the groupset bonus below picks the build.
    base, build = split_build(named, frames=True)
    build_from = len(_tokens(base)) if build else len(name_toks)
    for i, tok in enumerate(name_toks):
        if i >= build_from:
            score += 0.5 if tok in title_toks else 0.25 if tok in all_toks else 0.0
            continue
        if skip_next:
            skip_next = False
            continue
        if tok == "gen" and i + 1 < len(name_toks):
            skip_next = True
            if ad_gens:
                score += 1.5 if name_toks[i + 1] in ad_gens else -1.0  # the generation the ad names, as a title word
            continue
        if tok in title_toks:
            score += 1.5
        elif tok in all_toks:
            score += 1.0
        elif build and tok.isdigit():
            score -= 0.25  # a version number ("Noah Fast 3.0"): sellers often leave it out
        else:
            score -= 0.75
    gen = generation(model)
    if gen and claims["year"] and not says_gen:
        if gen["first"] - 1 <= claims["year"] <= (gen["last"] or 2100) + 1:
            score += 0.5
    ref_group = detect_groupset(groupset_text(model))
    if ref_group and claims["groupset"] and ref_group["key"] == claims["groupset"]["key"]:
        score += 1.0 if build else 0.25
    score -= 3 * clashes  # still a candidate when we have nothing closer, but a weak one
    # A model word in the title this model hasn't (Defy Advanced SL 1 for a Defy Advanced 1): another model.
    score -= 0.75 * len((title_words & brand_toks.get(model["brand"], set())) - set(name_toks))
    return score


_guesses = {}  # id(models) -> (models, {(title, description): (model, confidence)}), for the last few lists


def best_guess(models, title, description=""):
    """(best model or None, confidence) of match_models for an ad nobody picked a model for, kept per ad text
    for this list of models. The listings, models and report pages each need this guess for every ad the site
    knows; working it out again on every page view made them slower with every ad and every catalogue model.
    The app keeps one list of models while the catalogue stays the same (app.py), so a guess is made once."""
    entry = _guesses.get(id(models))
    if entry is None or entry[0] is not models:
        while len(_guesses) >= 3:  # an older catalogue, or a background job's own list
            _guesses.pop(next(iter(_guesses)))
        entry = _guesses[id(models)] = (models, {})
    key = (title or "", description or "")
    found = entry[1].get(key)
    if found is None:
        ranked = match_models(models, title or "", description or "")
        found = entry[1][key] = (ranked[0][1] if ranked else None, confidence(ranked))
    return found


def name_check(model, models, title, description=""):
    """How the seller's name for the bike compares with the model we matched, or None when they agree.

    {"conflicts": [(our word, the ad's word)] like ("SL9", "SL7"), "found": our model's words the ad names,
    "missing": our model's words the ad doesn't name, "extra": words in the title that are model words for
    this brand (S-Works, Expert, ...) but aren't in our model}.
    """
    ad_toks = set(_tokens(f"{title} {description or ''}"))
    model = without_build(model)
    clashes = conflicts(model, title)
    words = model["name"].split(" - ")[0].split()
    clash_toks = {t for pair in clashes for side in pair for t in _tokens(side)}
    found = [w for w in words if all(t in ad_toks for t in _tokens(w)) and not set(_tokens(w)) <= clash_toks]
    missing = [w for w in words if w not in found and not set(_tokens(w)) <= clash_toks]
    model_toks = set(_tokens(model["name"]))
    brand_toks = {t for m in models if m["brand"] == model["brand"] for t in _tokens(split_build(m, frames=True)[0].split(" - ")[0])}
    # "Di2", "AXS", "eTap", "EPS" say how it shifts, not which model it is: match_rate weighs that on its own.
    extra = []
    for w in title.split():
        toks = _tokens(w)
        if re.fullmatch(ELECTRONIC, w.lower()):
            continue
        if (toks and w not in extra and not all(t in model_toks for t in toks) and all(t in brand_toks for t in toks)
                and not all(t in clash_toks or t.isdigit() for t in toks)):
            extra.append(w)
    if not clashes and not missing and not extra:
        return None
    return {"conflicts": clashes, "found": found, "missing": missing, "extra": extra}


def confidence(ranked):
    if not ranked:
        return None
    top = ranked[0][0]
    gap = top - ranked[1][0] if len(ranked) > 1 else top
    if top >= 3 and gap >= 1:
        return "high"
    if top >= 2 and gap > 0:
        return "medium"
    return "low"


def match_confidence(pct, others=(), not_exact=False):
    """The confidence the report shows, from the same fit it shows next to it: high from 90% with no
    other model within 15 points, medium from 70%, low below that or when the ad names a version we don't have."""
    runner = max(others, default=0)
    if not_exact or pct < 70:
        return "low"
    if pct >= 90 and pct - runner >= 15:
        return "high"
    return "medium"


def name_parts(model):
    """The model's name split into its family and its version: "Defy Advanced Pro 1" gives ("Defy Advanced Pro",
    "1"), "Domane SL 6 Gen 4" gives ("Domane SL", "6 Gen 4"). The version starts at the first word with a number."""
    words = re.split(r"[\s-]+", model["name"].split(" - ")[0].strip())
    at = next((i for i, w in enumerate(words) if i and re.search(r"\d", w)), len(words))
    return " ".join(words[:at]), " ".join(words[at:])


def _share(part, ad_toks, clash_toks=()):
    toks = _tokens(part)
    if not toks:
        return None
    return round(100 * sum(t in ad_toks and t not in clash_toks for t in toks) / len(toks))


def shifting(model, title, description=""):
    """How the ad's shifting compares with the model's: {"ad", "model"} as "electronic" or "mechanical", and
    "same"; None when the ad doesn't say or we don't know the model's groupset."""
    said = says_electronic(f"{title} {description or ''}")
    if said is None:
        return None
    ad = "electronic" if said else "mechanical"
    group = detect_groupset(groupset_text(model))
    if not group:
        return None
    ours = "electronic" if group.get("electronic") else "mechanical"
    return {"ad": ad, "model": ours, "same": ad == ours}


def match_rate(model, models, title, description=""):
    """How well the ad's words fit a model, in percent, with the part scores it's made of:
    {"pct", "brand", "family", "version" (each {"name", "pct"}, version None for a model without one), "extra"}.
    The brand counts a fifth, the family and the version two fifths each; every model word the title has that
    this model hasn't (Pro, Expert) takes 15 off, a tier one letter off (SL for SLR) 25, shifting the ad says otherwise (Di2 for a mechanical groupset) 10,
    and a version the ad names otherwise (an SL7 for an SL9) scores 0."""
    ad_toks = set(_tokens(f"{title} {description or ''}"))
    model = without_build(model)  # a model with builds: its own words, the build is picked on its own
    family, version = name_parts(model)
    clash_toks = {t for ours, _ in conflicts(model, title) for t in _tokens(ours)}
    brand_pct = 100 if set(_tokens(model["brand"])) <= ad_toks else 50
    family_pct = _share(family, ad_toks)
    version_pct = _share(version, ad_toks, clash_toks)
    check = name_check(model, models, title, description) or {}
    extra = check.get("extra", [])
    if version_pct is None:
        pct = 0.2 * brand_pct + 0.8 * family_pct
    else:
        pct = 0.2 * brand_pct + 0.4 * family_pct + 0.4 * version_pct
    shift = shifting(model, title, description)
    if shift and not shift["same"]:
        pct -= 10
    pct -= 25 * sum(not any(c.isdigit() for c in ours) for ours, _ in check.get("conflicts", []))  # SL for SLR
    return {"pct": max(0, min(100, round(pct - 15 * len(extra)))), "shifting": shift,
            "brand": {"name": model["brand"], "pct": brand_pct},
            "family": {"name": family, "pct": family_pct},
            "version": {"name": version, "pct": version_pct} if version else None,
            "found": check.get("found") if check else model["name"].split(" - ")[0].split(),
            "missing": check.get("missing", []), "extra": extra, "conflicts": check.get("conflicts", [])}


# ---------------------------------------------------------------- reference helpers

def spec(model, *keys):
    specs = model["specs"]
    for key in keys:
        if specs.get(key):
            return specs[key]
    return None


def groupset_text(model):
    return " ".join(filter(None, [spec(model, "Shifter"), spec(model, "Achterderailleur"), spec(model, "Crankstel")]))


FRAME_SPECS = ("Frame", "Frameset", "Frame plus vork")  # the spec sheet's frame line, by brand


def ref_material(model):
    return detect_material(spec(model, "Material", *FRAME_SPECS) or "") or detect_material(model["name"], model_name=True)


def ref_frame(model):
    """The matched model's frame as we compare it: (shown, its grade or None, the grade's tier or None).

    Shown is the frame line's material, grade and generation (frame_essentials), else the sheet's material."""
    line = spec(model, *FRAME_SPECS)
    shown = frame_essentials(line) if line else spec(model, "Material")
    grade = frame_grade(shown) or frame_grade(model["name"])
    tier = part_tier(("frame",), f"{shown} {model['name']}") if grade else None
    return shown, grade, tier


def model_materials(model):
    """{material: [model years]} for the frame materials the model came in, from the spec sheet of each model
    year we have; years whose sheet doesn't say are left out. The current spec sheet and the model's name
    count too (under None: we don't know its year), only for a material no year's sheet gives."""
    out = {}
    for year, sheet in sorted(year_sheets(model).items()):
        material = detect_material(spec(dict(model, specs=sheet["specs"]), "Material", *FRAME_SPECS) or "")
        if material:
            out.setdefault(material, []).append(year)
    current = ref_material(model)
    if current and current not in out:
        out[current] = [None]
    return out


MATERIAL_LOWER = {"Carbon": "carbon", "Aluminium": "aluminium", "Steel": "steel"}


def impossible_material(model, claims, text=""):
    """When the ad claims a frame material the model was never made in: {"claimed", "made_in", "years"}.

    Only when every model year we know says the same thing, and the ad doesn't also name the material the
    model really is ("alu frame, carbon vork"): then it's a wrong claim or a different model, not a
    bike that came in both."""
    claimed = claims.get("material")
    made = model_materials(model)
    if not claimed or not made or claimed in made:
        return None
    low = NON_FRAME_CARBON.sub(" ", _plain(text))
    if any(re.search(MATERIAL_WORDS[m], low) for m in made):
        return None
    years = sorted(y for ys in made.values() for y in ys if y)
    span = _span(years[0], years[-1]) if years else None
    lower = {k: Msg(v) for k, v in MATERIAL_LOWER.items()}
    kw = {"name": model["name"], "brand": model["brand"], "claimed": lower[claimed],
          "made": join_list([lower[m] for m in sorted(made)]), "years": span}
    detail = (Msg("The ad says the frame is {claimed}, but every {brand} spec sheet we have of it ({years}) says "
                  "{made}. Either the ad gets the material wrong, or the bike is another model than it says.", **kw)
              if span else
              Msg("The ad says the frame is {claimed}, but {brand}'s spec sheet says {made}. Either the ad gets the "
                  "material wrong, or the bike is another model than it says.", **kw))
    return {"claimed": claimed, "made_in": sorted(made), "years": span,
            "headline": Msg("Impossible claim: the {name} was never made in {claimed}", **kw), "detail": detail,
            "question": Msg("The {name} was only ever made in {made}. Why does the ad say {claimed}?", **kw)}



def ref_brakes(model):
    if spec(model, "Remschijf", "Schijfdiameter"):
        return "Disc"
    if re.search(r"\brim\b", _plain(model["name"])):
        return "Rim"
    return detect_brakes(spec(model, "Rem") or "") or ("Disc" if re.search(r"\brt\d|sm-rt", _plain(spec(model, "Rem") or "")) else None)


# ---------------------------------------------------------------- checks

def eur(value):
    return "€{:,.0f}".format(value).replace(",", ".")


SHEETS_NOTE = "From the spec sheets of each model year that {brand} or the Wayback Machine still has."
PHOTOS_NOTE = "From our own catalogue scrape and the model years in {brand}'s photos; earlier years may be missing."
STILL_SOLD_NOTE = "{brand} still sells this {year} model: no newer model year of it has come out."
EARLIER_NOTE = "Earlier generations in our catalogue: {years}."


def catalogue_years(model):
    """{year: (sheet name or None, earlier generation)} for every model year our catalogue has of this model: its
    spec sheets (a predecessor's under its own name), our own scrape and the model years in the brand's photos.

    A year is an earlier generation when its sheet names another generation number, or when it comes before the
    generation's launch (generation), even under this very name: brands keep a name across generations.
    """
    number, gen = generation_of(model["name"]), generation(model)

    def earlier(year, name):
        if name and number is not None and generation_of(name) is not None:
            return generation_of(name) != number
        return bool(gen and year < gen["first"])

    archived = (model.get("year_specs") or {}).get("years") or {}
    out = {}
    for y in model.get("photo_years") or []:
        out[int(y)] = (None, earlier(int(y), "photo"))
    for y, e in archived.items():
        if e.get("specs"):
            name = e.get("sheet_name")
            out[int(y)] = (name, earlier(int(y), name))
    # Our own scrape, for a year without a sheet of this generation (Giant lists next year's bikes from the
    # autumn on, so the scrape date isn't the model year when a sheet has it).
    if scrape_year(model) and model.get("specs"):
        own = scrape_year(model)
        if own not in out or out[own][1]:
            out[own] = (None, False)
    return out


SAME_FRAME, OTHER_FRAME = 0.8, 0.5  # how alike two years' frame descriptions read (words in common), see _frame_likeness


def _frame(model, year):
    """The frame line of the model's spec sheet for that year (our own scrape for its own year), or None."""
    sheet = (((model.get("year_specs") or {}).get("years") or {}).get(str(year)) or {}).get("specs")
    if not sheet and scrape_year(model) == year:
        sheet = model.get("specs")
    return next((v for k, v in (sheet or {}).items() if k.lower() in ("frame", "frameset")), None)


def _frame_likeness(a, b):
    """The share of words two frame descriptions have in common (0-1), or None without both. Within a generation
    Trek's frame line mostly barely changes (0.86-1.0 on the Madone SL and Domane SL sheets), but a mid-generation
    update can score 0.64 (the 2021 Madone SLR's 800 Series frame) and a new generation 0.71 (Madone Gen 7), so only
    a frame that has little in common (the 2019-2020 rim-brake Domane AL against its Gen 3: 0.44) counts as new."""
    a, b = (set(re.findall(r"\w+", (t or "").lower())) for t in (a, b))
    return len(a & b) / len(a | b) if a and b else None


def without_generation(name):
    """"Domane AL 2 Gen 4" -> "Domane AL 2": the model's name without the generation the brand puts in it."""
    return re.sub(r"\s*\bgen\s*\d+\b", "", name or "", flags=re.I).strip() or name


def model_title(name):
    """"Tarmac SL9 Comp - Shimano 105 Di2" -> "Tarmac SL9 Comp - 105 Di2": the name we show, without "Shimano";
    a generation in brackets: "Madone SL 7 Gen 8" -> "Madone SL 7 (Gen 8)"."""
    shown = re.sub(r"\s*\bShimano\b\s*", " ", name or "", flags=re.I)
    shown = re.sub(r"(?<!\()\bgen\s*(\d+)\b(?!\))", r"(Gen \1)", shown, flags=re.I)
    shown = re.sub(r"\s+[-\u2013]\s*$", "", re.sub(r"\s{2,}", " ", shown)).strip()
    return shown or name


def family_name(name):
    """"Madone SL 6 Gen 8" -> "Madone SL 6": the model as the report's heading names it, without "Shimano" (model_title)
    and without the generation, which the matched model below the heading gives in full."""
    shown = re.sub(r"\s*\(?\b(?:Gen(?:eration)?\.?\s*\d+)\b\)?", "", model_title(name), flags=re.I)
    return re.sub(r"\s{2,}", " ", shown).strip(" -\u2013") or model_title(name)


def ad_condition(description):
    """The condition the seller picked on the site ("Conditie: Zo goed als nieuw" in the ad's facts), as written, or None."""
    field = re.search(r"^\s*(?:conditie|staat|condition)\s*:\s*(.+?)\s*$", description or "", re.I | re.M)
    return field.group(1)[:40] if field else None


def _sheet_span(text):
    """"2021 - 2023" (the model years a brand's own archive sheet covers) -> (2021, 2023), else None."""
    found = [int(y) for y in re.findall(r"\b(?:19|20)\d\d\b", text or "")]
    return (min(found), max(found)) if found else None


def year_generations(model):
    """{year: generation} for each year of an earlier generation in our catalogue (catalogue_years), so the model
    page can show that bike when its year is picked: {"name" (as it was sold, or None), "title" (the name to
    show), "first", "last" (the model years that generation was sold, or None when nothing tells us), "number"
    (its generation number or None),
    "counted" (None when the name gives the number, "same" when the frame matches the next generation's, "before"
    when the frame changed right before it), "source"}.

    The years come from the hand-entered launch years ("lineage": LINEAGES or GENERATIONS), else the brand's own
    archive sheet ("sheet", e.g. Trek's "2021 - 2023"), else the run of following years whose sheets carry the
    same name ("sheets"); "frame" when unnumbered years joined a generation because their frame reads the same
    (see below). A generation
    without a number in its name gets one from the frame of the numbered generation right after it: Trek's
    2019–2020 Domane AL 2 had a rim-brake frame, the Gen 3 from 2021 a new one, so it was gen 2."""
    gen = generation(model)
    archived = (model.get("year_specs") or {}).get("years") or {}
    lineage = (gen or {}).get("earlier") or []
    catalogue = catalogue_years(model)
    old = {y: name for y, (name, earlier) in catalogue.items() if earlier}
    out = {}
    for y, name in old.items():
        name = re.sub(r"\bgen\s*(\d+)", r"Gen \1", name) if name else None
        line = next(((f, l, n) for f, l, n in lineage if f <= y <= (l or f)), None)
        number = generation_of(name) if name else None
        # The hand-entered launch years are of the whole generation; a sheet's years only of that one page. They
        # count unless the sheet names another generation.
        if line and generation_of(line[2]) not in (None, number) and number is not None:
            line = None
        if line:
            span, source, number = (line[0], line[1]), "lineage", number or generation_of(line[2])
        else:
            span, source = _sheet_span((archived.get(str(y)) or {}).get("sheet_years")), "sheet"
        if not span and name:
            first = last = y
            while old.get(first - 1) == old[y]:
                first -= 1
            while old.get(last + 1) == old[y]:
                last += 1
            span, source = (first, last), "sheets"
        out[y] = {"name": name, "first": span[0] if span else None, "last": span[1] if span else None,
                  "number": number, "counted": None,
                  "source": source if span else None}
    # Count back from the newest generation. Trek's archive often names a generation only on its last sheets (the
    # 2020-2021 Domane SL 5 sheet is the same bike as the 2022 "Domane SL 5 gen 3"), so the frame decides: a run
    # of years without a number right before a numbered generation is that generation when its frame reads the
    # same, and the one before it when the frame changed. In between, or without both frames, we don't guess.
    own_first = min([y for y, (_n, earlier) in catalogue.items() if not earlier] + ([gen["first"]] if gen else []),
                    default=None)
    groups = {}
    for e in out.values():
        if e["first"]:
            groups.setdefault((e["first"], e["last"]), []).append(e)
    newer = (own_first, generation_of(model["name"]), None)  # (first year, number, its entries; None = ours)
    for span in sorted(groups, reverse=True):
        mine = groups[span]
        number = mine[0]["number"]
        if number is None and newer[1] and newer[0] == span[1] + 1:
            same = _frame_likeness(_frame(model, span[1]), _frame(model, newer[0]))
            if same is not None and same >= SAME_FRAME and newer[2] is not None:
                number, last = newer[1], newer[2][0]["last"]
                for e in mine:
                    e.update(number=number, counted="same", last=last)
                for e in mine + newer[2]:
                    e.update(first=span[0], source="frame")
                mine = mine + newer[2]
            elif same is not None and same <= OTHER_FRAME and newer[1] > 1:
                number = newer[1] - 1
                for e in mine:
                    e.update(number=number, counted="before")
        newer = (span[0], number, mine)
    # The name to show: as it was sold, else ours with the generation number swapped ("Domane AL 2 Gen 4" -> "Gen 3").
    for e in out.values():
        e["title"] = e["name"] or (re.sub(r"\b(gen\s*)\d+", lambda m: m.group(1) + str(e["number"]), model["name"],
                                          flags=re.I) if e["number"] else model["name"])
    return out


def sold_years(model, today=None):
    """(first, last or None for still sold, note, open start, catalogue years) for the age check, or None when
    nothing tells us. The years this generation was sold come from every year in our catalogue (catalogue_years),
    stretched to the hand-entered generation table where it has one. The start is open when nothing older is
    known: no table, no earlier generation and no sheet from before the oldest year we looked up."""
    gen = generation(model)
    years = catalogue_years(model)
    own = {y for y, (_name, old) in years.items() if not old} | (
        set(range(gen["first"], (gen["last"] or gen["first"]) + 1)) if gen else set())
    if not own:
        return None
    still_sold = catalogue_status(model, today)[0] == "current"
    first, last = min(own), None if still_sold else max(own)
    year_specs = model.get("year_specs") or {}
    archived = any(e.get("specs") for e in (year_specs.get("years") or {}).values())
    checked = year_specs.get("checked") or []
    open_start = (not gen and not any(old and y < first for y, (_n, old) in years.items())
                  and (not archived or not checked or first <= min(checked)))
    note = gen["note"] if gen and not archived else Msg(SHEETS_NOTE if archived else PHOTOS_NOTE, brand=model["brand"])
    return first, last, note, open_start, years


def shown_years(model, today=None):
    """sold_years for the model page's "Model years": (first, last or None for still sold, note). A model the brand
    still sells as an earlier model year, with nothing newer in our catalogue, ends at that year instead of "now"
    (Ridley's site lists the Grifn A 105 as "Collectie 2024" in 2026): the status already says it is still on
    sale. The age check keeps sold_years, as a bike bought new in 2026 may well be sold as a 2026 one."""
    known = sold_years(model, today)
    if not known:
        return None
    first, last, note = known[:3]
    own = scrape_year(model)
    if (last is None and own and not generation(model) and own < int(model["seen_on"][:4])
            and not any(y > own and not old for y, (_n, old) in known[4].items())):
        return first, own, Msg(STILL_SOLD_NOTE, brand=model["brand"], year=own)
    return first, last, note


def check_age(model, claims, today=None):
    today = today or date.today()
    known = sold_years(model, today)
    years, note, open_start, catalogue = (known[:2], known[2], known[3], known[4]) if known else (None, None, False, {})
    seen = Msg("On sale in the {brand} NL catalogue on {date}.", brand=model["brand"],
               date=model["seen_on"]) if model.get("seen_on") else None
    earlier = {y: name for y, (name, old) in catalogue.items() if old}
    notes = [n for n in [seen, note, earlier and Msg(EARLIER_NOTE, years=_years_list(earlier))] if n]
    # The earlier generations we know the launch years of, under their own name where we have no sheet of that year.
    sheets = dict(earlier)
    gen = generation(model)
    lineage = {y: name for f, l, name in (gen or {}).get("earlier") or [] for y in range(f, (l or f) + 1)}
    for y, name in lineage.items():
        if not earlier.get(y):
            earlier[y] = name
    claimed = claims["year"]
    timeline = []
    photos = {int(y): e["image"] for y, e in ((model.get("year_specs") or {}).get("years") or {}).items()
              if e.get("image")}
    if scrape_year(model) and model.get("image") and scrape_year(model) not in photos:
        photos[scrape_year(model)] = model["image"]
    if years:
        first, last = years
        end = last or newest_year(model, today)
        for y in range(min([first, claimed or first] + list(catalogue)), max([end, claimed or end] + list(catalogue)) + 1):
            sold = first <= y <= end
            timeline.append({"year": y, "sold": sold, "claimed": y == claimed, "photo": photos.get(y),
                             "earlier": not sold and y in earlier, "sheet_name": sheets.get(y),
                             "generation": None if sold else lineage.get(y)})
    if claimed is None:
        return {"status": WARN, "headline": Msg("Year not stated"),
                "detail": Msg("The ad doesn't give a year. Ask for the invoice or the serial number."),
                "timeline": timeline, "generations": timeline_groups(model, timeline), "notes": notes}
    if not years:
        return {"status": UNKNOWN, "headline": Msg("Seller says {year}", year=claimed),
                "detail": Msg("We don't have the model years for this bike yet, so we can't confirm the age."),
                "timeline": [], "notes": [n for n in [seen] if n]}
    first, last = years
    older = purchase = False
    # The year before launch is more likely the purchase year than the previous generation, unless we have a sheet
    # of that generation in that year.
    other = claimed < first and (claimed in earlier or (earlier and min(earlier) < claimed)) and (
        claimed != first - 1 or claimed in sheets)
    if other:
        status, headline = WARN, Msg("Earlier generation")
        name = earlier.get(claimed)
        detail = (Msg("In {claimed} {brand} sold the {sheet}, an earlier generation than {name}. Check which one the "
                      "ad's bike is.", claimed=claimed, brand=model["brand"], sheet=name, name=model["name"]) if name else
                  Msg("{claimed} is before {name} went on sale as the {first} model, when {brand} sold an earlier "
                      "generation. Check which one the ad's bike is.", claimed=claimed, name=model["name"],
                      first=first, brand=model["brand"]))
        if claimed == first - 1:
            detail = join(detail, Msg("{claimed} may also be when it was bought.", claimed=claimed))
    elif open_start and claimed < first:
        status, headline = UNKNOWN, Msg("Seller says {year}", year=claimed)
        detail = Msg("Our oldest model year of {name} is {first}, so we can't confirm {claimed}.",
                     name=model["name"], first=first, claimed=claimed)
    elif claimed < first - 1:
        # We can't disprove the seller: the bike is probably an older generation than any we have, so the
        # check goes by the year in the ad.
        status, headline, older = UNKNOWN, Msg("Probably older than we can check"), True
        detail = Msg("Seller says {claimed}. The oldest {name} we know is the {first} model, so this is probably "
                     "an earlier generation we don't have yet. We go by {claimed}, the year in the ad.",
                     claimed=claimed, name=model["name"], first=first)
    elif claimed == first - 1:
        status, headline, purchase = WARN, Msg("Probably the purchase year"), True
        detail = Msg("This generation went on sale as the {first} model, in {launch}. "
                     "{claimed} is likely when it was bought, not the model year.",
                     first=first, launch=first - 1, claimed=claimed)
    elif last and claimed > last + 1:
        status, headline = WARN, Msg("After this model was replaced")
        detail = Msg("This generation was last sold as the {last} model. A {claimed} bike would be leftover stock.",
                     last=last, claimed=claimed)
    else:
        status, headline = OK, Msg("Adds up")
        detail = Msg("{name} was sold as new in {claimed}.", name=model["name"], claimed=claimed)
    if claims.get("year_from") == "receipt":
        detail = join(detail, Msg("The year is from the receipt in the ad's photos.") if not claims["year_is_purchase"]
                      else Msg("The receipt in the ad's photos gives this as the purchase year."))
    elif claims.get("year_from") == "age":
        detail = join(detail, Msg("The ad says the bike is {age} years old, which makes it a {claimed}.",
                                  age=_age_text(claims["age_years"]), claimed=claimed))
    elif claims["year_is_purchase"]:
        detail = join(detail, Msg("The seller gives this as the purchase year."))
    return {"status": status, "headline": headline, "detail": detail, "timeline": timeline,
            "generations": timeline_groups(model, timeline), "notes": notes, "year": claimed,
            "earlier": bool(other), "earlier_sheet": bool(other) and claimed in year_sheets(model), "older": older,
            "purchase": purchase}


def _age_text(age):
    return str(int(age)) if float(age).is_integer() else str(age)


def timeline_groups(model, timeline):
    """The age timeline as blocks of years in a row that belong together, for the age tab: this model's own
    years, each earlier generation's (named after its newest spec sheet, else the generation's name) and years we
    know nothing of. Each block: {"kind": "own" | "earlier" | "unknown", "name", "first", "last", "years"}."""
    def key(y):
        if y["sold"]:
            return "own"
        if y["earlier"]:
            return ("earlier", y["generation"] or y["sheet_name"])
        return "unknown"

    groups = []
    for y in timeline:
        if groups and groups[-1]["key"] == key(y):
            groups[-1]["years"].append(y)
        else:
            groups.append({"key": key(y), "kind": key(y) if isinstance(key(y), str) else "earlier", "years": [y]})
    for g in groups:
        g["first"], g["last"] = g["years"][0]["year"], g["years"][-1]["year"]
        named = [y["sheet_name"] for y in g["years"] if y["sheet_name"]]
        g["name"] = (model["name"] if g["kind"] == "own" else
                     (named[-1] if named else g["years"][0]["generation"]) if g["kind"] == "earlier" else None)
        del g["key"]
    return groups


def colourway_year(colourway):
    """The model year in a colourway photo's file name (Trek "-26-" or "_23_", Canyon "2026_FULL_" or "full_2025_"),
    or None."""
    name = os.path.basename(colourway.get("image") or "")
    m = (re.search(r"(20[1-3]\d)_full_|^full_(20[1-3]\d)_", name.lower())
         or re.search(r"[-_]([1-3]\d)[-_]\d{4,}", name))
    if not m:
        return None
    year = int(next(g for g in m.groups() if g))
    return year if year > 2000 else 2000 + year


GENERIC_COLOUR = re.compile(rf"^(?:{AD_COLOURS}|mat|matte?|gloss|glossy|satin|metallic|dark|light|donker|licht"
                            r"|deep|bright|and|en)$")


def _named_colourways(model, models):
    """Colourways of this model and its siblings (same brand and family) whose name is more than plain colour words."""
    found = {}
    for m in [model] + [m for m in models if m["brand"] == model["brand"] and family_of(m["name"]) == family_of(model["name"])]:
        for cw in m.get("colorways") or []:
            words = re.findall(r"[a-z]+", _plain(cw.get("name")))
            year = colourway_year(cw)
            if year and words and not all(GENERIC_COLOUR.match(w) for w in words):
                found.setdefault(" ".join(words), (cw["name"], year))
    return found.values()


# Part numbers that change between model years: RX810, M7100, FC-R510, CL800, cassettes 11-34 or 11x34.
PART_CODE = re.compile(r"\b(?:[a-z]{1,3}-?\d{3,4}[a-z]?|\d{2}[-x]\d{2})\b")
YEAR_PARTS = ("Achterderailleur", "Voorderailleur", "Shifter", "Crankstel", "Cassette", "Ketting", "Rem", "Remgreep",
              "Remschijf", "Wiel voor", "Wiel achter", "Velg", "Naven", "Buitenband", "Wheelset", "Aandrijving")


def _part_codes(text):
    return {c.replace("x", "-") if re.fullmatch(r"\d{2}[-x]\d{2}", c) else c.replace("-", "")
            for c in PART_CODE.findall(_plain(text))
            if not re.fullmatch(r"(?:19|20)\d\d", c)}


def year_sheets(model):
    """{year: {"specs", "colours"}} for every model year we have a spec sheet of, our own scrape included."""
    out = {int(y): {"specs": e["specs"], "colours": e.get("colours") or []}
           for y, e in ((model.get("year_specs") or {}).get("years") or {}).items() if e.get("specs")}
    # Only for a year without a sheet: the scrape date isn't the model year (Giant lists next year's bikes
    # from the autumn on).
    if scrape_year(model) and model.get("specs") and scrape_year(model) not in out:
        out[scrape_year(model)] = {"specs": model["specs"],
                                          "colours": [c["name"] for c in model.get("colorways") or []] or model.get("colors") or []}
    return out


def year_prices(model):
    """{year: (new price, German?)}: the Dutch price from that year's spec sheet, else the German list price
    from the TOUR/BIKE database (see webapp/seed.py year_specs)."""
    found = model.get("year_specs") or {}
    prices = {int(y): (e["price"], True) for y, e in (found.get("list_prices") or {}).items() if e.get("price")}
    prices.update({int(y): (e["price"], False) for y, e in (found.get("years") or {}).items() if e.get("price")})
    return prices


def new_price(model, year):
    """The model's new price in that model year, from that year's spec sheet or our own scrape, else the German
    list price; None when we don't have that year's price."""
    if not year:
        return None
    entry = ((model.get("year_specs") or {}).get("years") or {}).get(str(year)) or {}
    if entry.get("price"):
        return entry["price"]
    if scrape_year(model) == year and model.get("price_eur"):
        return model["price_eur"]
    return year_prices(model).get(year, (None, False))[0]


def _widen(years, sheets):
    """(first, last) of years, stretched over neighbouring years we have no sheet of: those may have had the same.
    An end that reaches the oldest or newest sheet stays open (None): we don't know the years beyond."""
    first, last = min(years), max(years)
    while first - 1 >= min(sheets) and first - 1 not in sheets:
        first -= 1
    while last + 1 <= max(sheets) and last + 1 not in sheets:
        last += 1
    return (None if first <= min(sheets) else first), (None if last >= max(sheets) else last)


# Colour names that say nothing about the year: the frame material and plain finishes.
PLAIN_COLOURS = re.compile(r"^(?:carbon|raw|chrome|unpainted|black|zwart|gravel)$")  # Trek has a colour called Gravel
# Dutch colour words, so "frost zilver" in an ad finds Giant's "Frost Silver".
NL_COLOURS = {"zwart": "black", "wit": "white", "witte": "white", "grijs": "grey", "grijze": "grey", "zilver": "silver",
              "zilveren": "silver", "rood": "red", "rode": "red", "oranje": "orange", "geel": "yellow", "gele": "yellow",
              "goud": "gold", "gouden": "gold", "groen": "green", "groene": "green", "blauw": "blue", "blauwe": "blue",
              "paars": "purple", "paarse": "purple", "roze": "pink", "bruin": "brown", "bruine": "brown"}


def colour_years(sheets, low):
    """(colour name, {years}) for the longest colour name in the ad that only some years came in, or None.
    Only the years we know the colours of count: a sheet without them says nothing about a colour."""
    dated = {y: s for y, s in sheets.items() if s["colours"]}
    colours = {}
    for y, s in dated.items() if len(dated) > 1 else ():
        # Each part of a two-tone name on its own ("Blue Dragonfly/Chrome"): an ad names the colour, not the finish.
        for name in s["colours"]:
            first = True  # the colourway's lead colour: its first part that isn't "Carbon" or plain black
            for c in (part.strip() for part in name.split("/")):
                words = re.findall(r"[a-z]+", _plain(c))
                if words and not all(GENERIC_COLOUR.match(w) or PLAIN_COLOURS.match(w) for w in words):
                    entry = colours.setdefault(" ".join(words), (c, set(), set()))
                    entry[1].add(y)
                    if first:
                        entry[2].add(y)
                    first = False
    words = re.findall(r"[a-z]+", low)
    ad_text = " ".join(words) + " | " + " ".join(NL_COLOURS.get(w, w) for w in words)
    for key, (name, years, lead) in sorted(colours.items(), key=lambda kv: -len(kv[0])):  # the longest name first
        if len(years) < len(dated) and re.search(rf"\b{re.escape(key)}\b", ad_text):
            # "kleur charcoal" is a Charcoal bike: "Charcoal / Iris" (2019), not "Carbon Smoke / Neon Red / Charcoal"
            # (2018), where charcoal is only the trim. The years whose colourway leads with it, when only some do.
            return name, (lead if lead and lead != years else years)
    return None


def colour_family_years(sheets, text):
    """({years}, [colourway names]) of the model years that came in the plain colours the seller names
    ("zwart/rood", "kleur: blauw"), when only some years did; else None. The first colour said must be in
    the colourway, a second one at least close (grey for silver). Only years we know the colours of count."""
    dated = {y: s for y, s in sheets.items() if s["colours"]}
    title, _nl, description = (text or "").partition("\n")
    wanted = colour_match.ad_colours(title, description)[:2]
    if len(dated) < 2 or not wanted:
        return None
    fits = {}
    for y, s in dated.items():
        for name in s["colours"]:
            fams = colour_match.families_in(name, brand_words=True)
            if wanted[0] in fams and all(max((colour_match.similarity(w, f) for f in fams), default=0) >= 0.5
                                         for w in wanted[1:]):
                fits.setdefault(y, []).append(name)
    if not fits or len(fits) == len(dated):
        return None
    return set(fits), [n for y in sorted(fits) for n in fits[y] if n][:4]


PHOTO_COLOURS_FILE = os.path.join(os.path.dirname(__file__), "photo_colours.json")


def photo_colour(model, listing, _cache={}):
    """The colourway name someone read from the ad's photos for this model (webapp/photo_colours.json), or None."""
    if "data" not in _cache:
        try:
            with open(PHOTO_COLOURS_FILE, encoding="utf-8") as fh:
                _cache["data"] = json.load(fh)
        except (OSError, ValueError):
            _cache["data"] = {}
    from .fetch_ad import ad_key
    if not listing.get("title"):
        return None
    entry = _cache["data"].get(ad_key({"listing_url": listing.get("listing_url"), "title": listing["title"],
                                       "asking_price": listing.get("asking_price")}))
    return entry["colour"] if entry and entry.get("model") == model.get("slug") else None


def seen_colour_years(sheets, colour):
    """(colour, {years}) of the years whose colourways include exactly this name, or None: a colour read from
    the photos is a whole colourway, so "Matte Trek Black" isn't the matte black half of a two-tone."""
    want = " ".join(re.findall(r"[a-z]+", _plain(colour)))
    years = {y for y, s in sheets.items() for c in s["colours"] if " ".join(re.findall(r"[a-z]+", _plain(c))) == want}
    dated = [y for y, s in sheets.items() if s["colours"]]
    return (colour, years) if years and len(years) < len(dated) else None


def _sheet_speed(sheet):
    """How many sprockets a spec sheet's cassette, rear derailleur or shifters say: 11 for "11-28, 11 speed"."""
    for key, value in sheet["specs"].items():
        if re.search(r"cassette|tandwiel|achterderailleur|shifter|schakel", key, re.I):
            found = re.search(r"\b(1[0-3]|[7-9])\s*-?\s*(?:speed|sp|versnellingen)\b", str(value), re.I)
            if found:
                return int(found.group(1))
    return None


def sheet_clues(model, text, seen_colour=None):
    """Year windows from the spec sheets of each model year: the part numbers the ad names that only some
    years' sheets have, and a colour name the ad uses that only some years came in. [(first, last, Msg)]."""
    sheets = year_sheets(model)
    if len(sheets) < 2:
        return []
    low, clues = _plain(text), []
    codes = {y: set().union(*(_part_codes(v) for k, v in s["specs"].items() if k in YEAR_PARTS)) for y, s in sheets.items()}
    every = set.intersection(*codes.values())
    named = _part_codes(low) - every
    hits = {y: c & named for y, c in codes.items() if c & named}
    if hits:
        best = max(len(c) for c in hits.values())
        years = sorted(y for y, c in hits.items() if len(c) == best)
        parts = sorted(set().union(*(hits[y] for y in years)))
        # A sheet that gives no part number for those parts (just "Shimano 105 Di2") doesn't rule its year out.
        labels = {k for s in sheets.values() for k, v in s["specs"].items() if k in YEAR_PARTS and _part_codes(v) & named}
        known = {y for y, s in sheets.items() if any(_part_codes(v) for k, v in s["specs"].items() if k in labels)}
        first, last = _widen(years, known | set(years))
        if first or last:
            clues.append((first, last, Msg("Parts {parts} are on the {years} spec sheets.",
                                           parts=", ".join(p.upper() for p in parts), years=_span(years[0], years[-1]))))
    # "2x12", "12-speed", "12 versnellingen": the years whose sheets have that many sprockets.
    said = re.search(r"\b[12]\s*x\s*(1[0-3]|[7-9])\b|\b(1[0-3]|[7-9])\s*-?\s*(?:speed|sp|versnellingen|voudig)\b", low)
    if said:
        speeds = {y: _sheet_speed(s) for y, s in sheets.items()}
        known = {y for y, n in speeds.items() if n}
        years = sorted(y for y in known if speeds[y] == int(said.group(1) or said.group(2)))
        if years and len(years) < len(known):
            first, last = _widen(years, known)
            if first or last:
                clues.append((first, last, Msg("{n}-speed: the {years} spec sheets.", n=int(said.group(1) or said.group(2)),
                                               years=_span(years[0], years[-1]))))
    dated = {y: s for y, s in sheets.items() if s["colours"]}
    # The colour in the ad's photos goes before the colour the seller writes: sellers name it loosely.
    seen = seen_colour and seen_colour_years(sheets, seen_colour)
    hit = None if seen else colour_years(sheets, low)
    if seen:
        first, last = _widen(seen[1], dated)
        if first or last:
            clues.append((first, last, Msg("The photos show colour '{colour}', sold in {years}.", colour=seen_colour,
                                           years=_years_list(seen[1]))))
    elif hit:
        first, last = _widen(hit[1], dated)
        if first or last:
            clues.append((first, last, Msg("Colour '{colour}' was sold in {years}.", colour=hit[0],
                                           years=_span(min(hit[1]), max(hit[1])))))
    else:
        # No brand colour name in the ad: the plain colours the seller gives still rule out years without them.
        fit = colour_family_years(sheets, text)
        if fit:
            first, last = _widen(fit[0], dated)
            if first or last:
                clues.append((first, last, Msg("In the ad's colours it was sold in {years}: {colourways}.",
                                               years=_years_list(fit[0]), colourways=", ".join(dict.fromkeys(fit[1])))))
    return clues


def _years_list(years):
    """2019, 2021–2023: the years, with runs of following years as a span."""
    years, runs = sorted(years), []
    for y in years:
        if runs and y == runs[-1][1] + 1:
            runs[-1][1] = y
        else:
            runs.append([y, y])
    return ", ".join(str(a) if a == b else f"{a}\u2013{b}" for a, b in runs)


def middle_year(years):
    """The year in the middle of the ones that fit, the earlier of the two middle ones for an even count: an ad
    without a year is as likely from the start of the run as from the end."""
    years = sorted(years)
    return years[(len(years) - 1) // 2] if years else None


def resolve_year(model, claims, age, estimate, today=None, photo=None):
    """The one model year the report goes by, for the price and the spec comparison alike:
    {"year", "how", "reliable", "first", "last"}, how being

    - "ad": the year in the ad, which nothing disproves;
    - "older": the year in the ad, for a bike older than any generation we know;
    - "purchase": the ad's purchase year, as the model year that fits it: that year, or the generation's first
      (bought just before launch), or the newest year the ad's details allow (bought later, second-hand);
    - "details": the ad's year doesn't fit its details, so the middle of the years they allow;
    - "photo": no year in the ad, the year of the catalogue photo in the ad's colour (year_photo: year, image, colour);
    - "estimate": no year in the ad, the middle of the years its details allow within the generation's years;
    - "generation": no year and no year clues, the middle of the years the generation was sold;
    - "catalogue": nothing tells us, the year of our catalogue scrape.

    reliable is False when the bike is probably another generation than the model we matched, whose new price
    and specs we don't have: the ad's year, or its details, fall outside the generation."""
    today = today or date.today()
    known = sold_years(model, today)
    gen_first, gen_last = (known[0], known[1] or newest_year(model, today)) if known else (None, None)
    est = estimate or {}
    e_first, e_last = (est.get("first"), est.get("last")) if est.get("status") != WARN and not est.get("fallback") else (None, None)

    def window(lo, hi):
        """(first, last, inside): the years from lo to hi (None = open) within the generation's years. When they miss
        it: the details' own years if they have both ends, or end before FIRST_YEAR (the bike is probably another
        generation, so inside is False), else the generation's."""
        first = max([y for y in (lo, gen_first) if y] or [None], key=lambda y: y or 0)
        last = min([y for y in (hi, gen_last) if y] or [None], key=lambda y: y or 9999)
        if first and last and first > last:
            if hi and gen_first and hi < gen_first and hi >= FIRST_YEAR and (earlier := _earlier_window(lo, hi)):
                return earlier
            return (lo, hi, False) if lo and hi or hi and hi < FIRST_YEAR else (gen_first, gen_last, True)
        return first, last, True

    def _earlier_window(lo, hi):
        """The details end before the generation (check 69: rim brakes on a disc-only Émonda): the newest earlier
        generation they fit, reliable when we have a spec sheet of those years; None when we know of none."""
        for g in reversed([g for g in age.get("generations") or [] if g.get("kind") == "earlier"]):
            first, last = max(lo or 0, g["first"]), min(hi, g["last"])
            if first <= last:
                return first, last, any(first <= y <= last for y in year_sheets(model))
        return None

    def middle(first, last):
        if first and last:
            return middle_year(range(first, last + 1))
        return first or last

    claimed = claims["year"]
    if claimed and claims.get("year_from") == "admin":
        # Set by hand: that year, whatever the details or the colour say.
        return {"year": claimed, "how": "ad", "reliable": True, "first": claimed, "last": claimed}
    other = bool(age.get("earlier") or age.get("older"))
    # A generation we know of comes with another new price; one older than any we know we can't disprove, so we
    # go by the year in the ad (check_age's "probably older").
    if claimed and est.get("status") == BAD and (e_first or e_last):
        first, last, inside = window(e_first, e_last)
        return {"year": middle(first, last), "how": "details", "reliable": inside, "first": first, "last": last}
    near = est.get("first")
    if claimed and claims.get("year_from") == "age" and near and near == est.get("last") \
            and abs(claimed - near) == 1 and not est.get("fallback"):
        # "2j oud" only gives the year roughly; a colourway sold in one year dates it to the year (check 133:
        # Dnister Black, only in 2023, on an ad placed in 2026 saying two years old).
        return {"year": near, "how": "age", "reliable": True, "first": near, "last": near}
    if claimed and not other and (claims.get("year_is_purchase") or age.get("purchase")):
        first, last, _inside = window(e_first, e_last)
        year = min(max(claimed, first or claimed), last or claimed)
        return {"year": year, "how": "purchase" if year != claimed else "ad", "reliable": True, "first": first, "last": last}
    if claimed:
        # An earlier generation we have a sheet of is this model's predecessor; one we only know the launch years of
        # may be another model altogether.
        return {"year": claimed, "how": "older" if age.get("older") else "ad",
                "reliable": not age.get("earlier") or bool(age.get("earlier_sheet")),
                "first": claimed, "last": claimed}
    first, last, inside = window(e_first, e_last)
    if photo and photo[2] and (not first or photo[0] >= first) and (not last or photo[0] <= last):
        # The colour in the ad dates it more closely than the window.
        return {"year": photo[0], "how": "photo", "reliable": inside, "first": photo[0], "last": photo[0]}
    if (photo and photo[2] and (not e_first or photo[0] >= e_first) and (not e_last or photo[0] <= e_last)
            and gen_first and not gen_first <= photo[0] <= (gen_last or photo[0])):
        # The ad's colour is a colourway only an earlier (or later) generation came in, and the ad's details allow
        # that year (a fallback estimate, the generation's years and nothing from the ad, doesn't count): probably
        # that generation, whose specs and price we may not have. The spec comparison goes by it too.
        return {"year": photo[0], "how": "photo", "reliable": False, "first": photo[0], "last": photo[0]}
    if e_first or e_last:
        return {"year": middle(first, last), "how": "estimate", "reliable": inside, "first": first, "last": last}
    if gen_first:
        return {"year": middle(gen_first, gen_last), "how": "generation", "reliable": True, "first": gen_first,
                "last": gen_last}
    year = scrape_year(model) or today.year
    return {"year": year, "how": "catalogue", "reliable": True, "first": year, "last": year}


def comparison_year(model, claims, estimate):
    """The model year whose spec sheet the ad is compared with: the stated year when the year estimate allows it
    and we have its sheet, else the sheet year the estimate allows closest to the stated year. Without a stated
    year: None (our own scrape) when the estimate allows its year, else the newest sheet year it allows. None
    too when no sheet year fits."""
    sheets = year_sheets(model)
    claimed = claims["year"]
    first, last = (estimate or {}).get("first"), (estimate or {}).get("last")
    allowed = [y for y in sheets if (first is None or y >= first) and (last is None or y <= last)]
    if not first and not last and (estimate or {}).get("status") == WARN:
        allowed = list(sheets)  # the details disagree: they don't rule out any year
    if claimed in allowed:
        return claimed
    own = scrape_year(model)
    if not allowed or not claimed and own and (first is None or own >= first) and (last is None or own <= last):
        return None  # our own scrape fits
    return min(allowed, key=lambda y: (abs(y - claimed), -y)) if claimed else middle_year(allowed)


def year_model(model, year):
    """The model as its spec sheet of that year describes it, for the spec comparison; the model itself for None."""
    sheet = year_sheets(model).get(year) if year else None
    if not sheet:
        return model
    return dict(model, specs=sheet["specs"], spec_year=year)


def year_photo(model, claims, estimate, text, seen_colour=None, photo_paths=None):
    """(year, image, colour or None) of the model-year photo that fits the ad best, or None to keep the
    current one: the year of the colour the ad names, else the year the spec comparison uses
    (comparison_year), else the stated year unless the details rule it out, else the newest year they allow."""
    photos = {int(y): e["image"] for y, e in ((model.get("year_specs") or {}).get("years") or {}).items()
              if e.get("image")}
    if not photos:
        return None
    claimed = claims["year"]
    first, last = (estimate or {}).get("first"), (estimate or {}).get("last")

    def allowed(years):
        """The years the other clues (groupset, speeds, generation) leave, of these; all of them when none are left."""
        return [y for y in years if (first is None or y >= first) and (last is None or y <= last)] or list(years)

    hit = (seen_colour and seen_colour_years(year_sheets(model), seen_colour)) or colour_years(year_sheets(model), _plain(text))
    if hit:
        year = claimed if claimed in hit[1] else middle_year(allowed(hit[1]))
        # That colour's own photo of that year, when we have one: the colourway with that name, or with that part,
        # the one whose other part the ad also names first ("Navy Carbon Smoke / Viper Red", not ".../Blue").
        own = ((model.get("year_specs") or {}).get("years") or {}).get(str(year), {}).get("colour_images") or {}
        key = " ".join(re.findall(r"[a-z]+", _plain(hit[0])))
        ad_words = set(re.findall(r"[a-z]+", _plain(text)))
        ad_words |= {NL_COLOURS.get(w, w) for w in ad_words}

        def named(name):
            parts = [" ".join(re.findall(r"[a-z]+", _plain(p))) for p in name.split("/")]
            return key == " ".join(re.findall(r"[a-z]+", _plain(name))) or key in parts

        def also_said(name):
            return sum(1 for w in re.findall(r"[a-z]+", _plain(name)) if w in ad_words)

        for name in sorted((n for n in own if named(n)), key=also_said, reverse=True)[:1]:
            return year, own[name], name
        # A year that came in more colours has one photo, maybe of another colour: then don't name it.
        one = len(year_sheets(model).get(year, {}).get("colours") or []) == 1
        return (year, photos[year], hit[0] if one else None) if year in photos else None
    title, _nl, description = (text or "").partition("\n")
    by_photo = colour_year_by_photos(model, photos, allowed, title, description, photo_paths) if not claimed else None
    if by_photo:
        return by_photo
    fit = colour_family_years(year_sheets(model), text)
    if fit and claimed in photos and claimed not in fit[0] and estimate.get("status") != BAD \
            and stated_year_in_colour(model, claimed, title, description):
        # The seller states the model year, and that year came in the colour they name first ("rood/zwart",
        # 2025's Crimson to Dark Carmine Fade): their year, not an older one whose colourway has both words.
        fit = None
    if fit:
        # The newest year in the seller's colours with a photo, unless the stated year is one of them; of those,
        # the years we have a photo of that colourway of first, rather than one of the year's other colours.
        shown = sorted(y for y in fit[0] if y in photos)
        own_photo = [y for y in shown if year_colour_fits(colour_images(model, y), title, description)]
        if shown:
            year = claimed if claimed in shown else middle_year(allowed(own_photo or shown))
            # The photo of the colourway in the seller's colours, when that year has one.
            name = year_colour_fits(colour_images(model, year), title, description)
            if name:
                return year, colour_images(model, year)[name[0]], name[0] if len(name) == 1 else None
            colours = year_sheets(model)[year]["colours"]
            return year, photos[year], colours[0] if len(colours) == 1 else None
    year = comparison_year(model, claims, estimate)
    if year is None:
        year = claimed if claimed and estimate.get("status") != BAD else estimate.get("last")
    wanted = colour_match.ad_colours(title, description)
    if year is None and wanted and not any(wanted[0] in colour_match.colourway_families(c)
                                           for c in model.get("colorways") or [] if c.get("name")):
        # No year to go by, and none of today's colourways is in the colour the ad names: the newest year with
        # a photo in that colour ("zwart", today's colours are blue, and 2024 came in Satin Carbon).
        year = max((y for y in photos if any(wanted[0] in colour_match.families_in(n, brand_words=True)
                                             for n in colour_images(model, y))), default=None)
    if year not in photos:
        return None
    # That year's photo in the colour the ad names, when it came in more colours.
    fit = year_colour_fits(colour_images(model, year), title, description)
    if fit:
        return year, colour_images(model, year)[fit[0]], fit[0] if len(fit) == 1 else None
    return year, photos[year], None


def photo_of_year(model, found, year, listing):
    """year_photo's (year, image, colour), moved to the report's own year when that year has a catalogue photo:
    the photo goes by the same year as the age, the specs and the value. In that year, the colourway the ad
    names, else the one its photos show, else the year's own photo. Unchanged when the year has no photo, or
    when there's no year photo at all."""
    photos = {int(y): e["image"] for y, e in ((model.get("year_specs") or {}).get("years") or {}).items()
              if e.get("image")}
    if not found or not year or year not in photos or found[0] == year:
        return found  # no year photo (today's catalogue photo, which doesn't name a year), or already that year's
    title, description = listing["title"], listing.get("description") or ""
    images = colour_images(model, year)
    fit = year_colour_fits(images, title, description)
    if len(fit) == 1:
        return year, images[fit[0]], fit[0]
    name = colour_match.by_photos([(n, images[n]) for n in fit or images], listing.get("photo_paths")) if images else None
    if name and (fit or colour_match.ad_colours(title, description) == []):
        return year, images[name], name
    if fit:
        return year, images[fit[0]], None
    colours = year_sheets(model).get(year, {}).get("colours") or []
    return year, photos[year], colours[0] if len(colours) == 1 else None


def colour_year_by_photos(model, photos, allowed, title, description, photo_paths):
    """(year, image, colour) of the colourway in the colour the ad names that its photos show, when the years the
    estimate allows came in several of those ("matzwart": Trek Black/Trek White in 2020, Trek Black/Radioactive Red
    in 2021, and the photos show no red); None when they don't tell them apart."""
    if not photo_paths:
        return None
    # Every year, as for a colour the ad names (year_photo): the generation's first year in the estimate is a
    # guess, and a colourway only an earlier generation came in says otherwise.
    found = {}  # colour name: (its years, its newest photo)
    for year in sorted(photos):
        for name in year_colour_fits(colour_images(model, year), title, description):
            found[name] = (found.get(name, ([], None))[0] + [year], colour_images(model, year)[name])
    if len(found) < 2:
        return None
    name = colour_match.by_photos([(n, image) for n, (_, image) in found.items()], photo_paths)
    if not name:
        return None
    year = middle_year(allowed(found[name][0]))
    return year, colour_images(model, year)[name], name


def colour_images(model, year):
    """{colour name: photo} of the model in that model year; {} when we have none."""
    return ((model.get("year_specs") or {}).get("years") or {}).get(str(year), {}).get("colour_images") or {}


def stated_year_in_colour(model, year, title, description):
    """Whether a model year came in a colourway with the first colour the ad names (red for "rood/zwart")."""
    wanted = colour_match.ad_colours(title, description)
    colours = year_sheets(model).get(year, {}).get("colours") or []
    return bool(wanted) and any(wanted[0] in colour_match.families_in(n, brand_words=True) for n in colours)


def year_colour_fits(images, title, description=""):
    """The colour names of a model year's photos ({name: image}) that fit the colours the ad names best;
    [] when the ad names none or none fits."""
    wanted = colour_match.ad_colours(title, description)
    if not images or not wanted:
        return []
    return [c["name"] for c in colour_match.by_text([{"name": n} for n in images], wanted)]


# The year clues that come from parts a bike can be given later (estimate_year), by the start of their message.
BRAKE_CLUES = ("Rim brakes", "Disc brakes", "Cable disc brakes")
COLOUR_CLUES = ("The photos show colour", "Colour '", "In the ad's colours")
PART_CLUES = ("{part}: bikes from", "The photos show {part}", "Parts {parts}", "{n}-speed")


def ringed_years(years, estimate, claimed=None):
    """The years on the age timeline marked "estimated": the estimate's years, kept close to the year in the ad.

    With a year in the ad, only the estimated years right next to it (one before, one after, and the year itself)
    are marked, not every year the estimate leaves open. When none of those are estimated, the estimate rules
    the ad's year out and it makes sense to show where it points: its year closest to the ad's and the one next
    to that. Without a year in the ad, all of it."""
    if not estimate:
        return set()
    first, last = estimate.get("first"), estimate.get("last")
    inside = [y for y in years if (not first or y >= first) and (not last or y <= last)]
    if not claimed or not inside:
        return set(inside)
    near = {y for y in inside if abs(y - claimed) <= 1}
    if near:
        return near
    closest = min(inside, key=lambda y: (abs(y - claimed), y))
    return {y for y in inside if abs(y - closest) <= 1}


def estimate_year(model, models, claims, text, seen_colour=None, photo_read=None):
    """The model years the ad's own details allow, and whether the claimed year fits them.

    Each clue gives a window (first, last; None = open): the groupset generation, a frame generation the
    seller names, rim brakes, and a named colourway we have a dated photo of. The estimate is where they
    overlap. Photos aren't read: without a vision model their colours are mostly the background.
    """
    low = _plain(text)
    clues = []
    for pattern, first, last, name in GROUPSET_YEARS:
        if re.search(pattern, low):
            clues.append((first, last, Msg("{part}: bikes from {years}.", part=name, years=_span(first, last))))
            break
    else:
        # The ad's words don't date the groupset: the generation its photos show (check 8: an FC-5700 crank on
        # a "Defy Composite" read as today's Defy Advanced). The groupset generation is the surest way to tell an
        # old bike from a new one.
        seen = photo_group_years(photo_read)
        if seen:
            clues.append((seen[0], seen[1], Msg("The photos show {part}: bikes from {years}.", part=seen[2],
                                                years=_span(seen[0], seen[1]))))
    gen = re.search(r"\bgen(?:eratie|eration)?\s*(\d)\b", low)
    line = next((gens for brand, pattern, gens in LINEAGES
                 if brand == model["brand"] and re.search(pattern, _plain(model["name"]))), None)
    years = gen and (next(((g[0], g[1]) for g in line or [] if g[2] == f"gen {gen.group(1)}"), None) if line else
                     GENERATIONS.get((model["brand"], family_of(model["name"]), int(gen.group(1)))))
    if years:
        clues.append((years[0], years[1], Msg("{family} gen {gen}: sold from {years}.", family=model["name"].split()[0],
                                              gen=gen.group(1), years=_span(*years))))
    if claims["brakes"] == "Rim" and (claims["material"] == "Carbon" or ref_material(model) == "Carbon"):
        clues.append((None, RIM_BRAKE_LAST_YEAR, Msg("Rim brakes on a carbon road bike: {year} or older.",
                                                     year=RIM_BRAKE_LAST_YEAR)))
    if claims["brakes"] == "Rim" and (rim_last := rim_brake_last_year(model)):
        # The model's own sheets date the switch to disc brakes more closely (check 69: an Émonda SL 6 with
        # rim brakes is no 2021+ disc-only bike, whatever its cassette).
        clues.append((None, rim_last, Msg("Rim brakes: {name} came with disc brakes only from {year} on.",
                                          name=model["name"], year=rim_last + 1)))
    if claims["brakes"] == "Disc" and (rim_last := rim_brake_last_year(model)):
        # And the other way round (check 133: a disc-brake Émonda SL 6 is no 2018–2020 rim-brake bike, whatever
        # colour its photos seem to show).
        clues.append((rim_last + 1, None, Msg("Disc brakes: {name} came with rim brakes up to {year}.",
                                              name=model["name"], year=rim_last)))
    if claims["brakes"] != "Rim" and (cable := cable_disc_years(model, low)):
        # Cable-pulled disc brakes or quick releases date a frame from before hydraulic brakes and thru-axles, and
        # go before a colour like any brakes (check 59: a Defy Advanced 1 with TRP Spyre brakes set to a 2021
        # colourway).
        clues.append((cable[0], cable[1] - 1, Msg("Cable disc brakes or quick releases: {name} came with hydraulic "
                                                  "brakes from {year} on.", name=model["name"], year=cable[1])))
    dotted = model["brand"] == "Trek" and re.search(TREK_DOTTED_NAME, low)
    if dotted:
        clues.append((None, TREK_DOTTED_LAST_YEAR, Msg("Trek's '{name}' naming: {year} or older.",
                                                       name=dotted.group(1), year=TREK_DOTTED_LAST_YEAR)))
    alloy_last = ALLOY_FAMILY_LAST_YEAR.get((model["brand"], model["name"].split()[0]))
    if alloy_last and ref_material(model) != "Aluminium" and "Aluminium" in (claims["material"], photo_frame(photo_read)):
        # The ad's bike is aluminium and this family has been carbon-only since: an older bike, not today's model.
        clues.append((None, alloy_last, Msg("An aluminium {brand} {family}: {year} or older; since then it's carbon only.",
                                            brand=model["brand"], family=model["name"].split()[0], year=alloy_last)))
    sheet = sheet_clues(model, text, seen_colour)
    clues += sheet
    for name, year in [] if any(c[2].text.startswith(("Colour", "The photos")) for c in sheet) else _named_colourways(model, models):
        if re.search(rf"\b{re.escape(_plain(name))}\b", low):
            clues.append((year - 1, year + 1, Msg("Colour '{colour}' is in {brand}'s {year} photos.",
                                                  colour=name, brand=model["brand"], year=year)))
            break
    # Nothing in the ad: fall back on the years we know the matched model was sold. That only dates the
    # model we matched, which may be a newer generation than the bike, so it never overrules a stated year.
    fallback = not clues
    if fallback:
        known = model_years(model)
        if not known:
            return {"status": UNKNOWN, "first": None, "last": None, "evidence": [], "headline": Msg("Can't tell"),
                    "detail": Msg("Nothing in the ad or in our catalogue dates this bike yet.")}
        clues += [(known[0], known[1], Msg("{name} was sold from {years}.", name=model["name"],
                                           years=_span(known[0], known[1]))), (None, None, known[2])]
    # Paint can't be swapped like a cassette: a clue that leaves out every year of the colour in the photos
    # is kept as a note, not used.
    notes = []
    # The brakes are part of the frame too, and surer than a colour: sellers' colour words are loose, a colour read
    # from photos is a guess, and our sheets miss colourways (check 133: a black disc-brake Émonda SL 6 dated by
    # "zwart" to 2019–2020, rim-brake years). When they clash, the brakes win.
    brakes = [c for c in clues if c[2].text.startswith(BRAKE_CLUES)]
    seen_years = ((seen_colour and seen_colour_years(year_sheets(model), seen_colour)) or (None, []))[1]
    for c in [c for c in clues if c[2].text.startswith(COLOUR_CLUES)]:
        # The photos' colour is weighed by its own years below, not its widened window: so here too.
        own = seen_years if c[2].text.startswith("The photos show colour") and seen_years else None
        if any(not any((b[0] or 0) <= y <= (b[1] or 9999) for y in own) if own else
               (c[0] or 0) > (b[1] or 9999) or (c[1] or 9999) < (b[0] or 0) for b in brakes):
            clues.remove(c)
            notes.append(join(c[2], Msg("That doesn't fit the brakes, which go first: the colour may look alike.")))
    # Paint can't be swapped like a cassette: a clue that leaves out every year of the colour in the photos
    # is kept as a note, not used.
    seen = next((c for c in clues if c[2].text.startswith("The photos show colour")), None)
    if seen:
        years = seen_colour_years(year_sheets(model), seen_colour)[1]
        for c in [c for c in clues if c is not seen]:
            if not any((c[0] or 0) <= y <= (c[1] or 9999) for y in years):
                clues.remove(c)
                notes.append(join(c[2], Msg("That part may have been swapped: the frame's colour goes first.")))
    # Parts can be swapped, the frame can't: when the stated year only clashes with parts (a groupset, the
    # number of speeds, part numbers), go by the year in the ad and take those parts as upgrades.
    claimed = claims["year"]

    def fits(c):
        return (c[0] or 0) <= claimed <= (c[1] or 9999)

    swappable = [c for c in clues if c[2].text.startswith(PART_CLUES)]
    if claimed and any(not fits(c) for c in swappable) and all(fits(c) for c in clues if c not in swappable):
        for c in [c for c in swappable if not fits(c)]:
            clues.remove(c)
            notes.append(join(c[2], Msg("We go by the year in the ad: that part was probably upgraded.")))
    first, last = _clue_span(clues)
    if first and last and first > last:
        # Parts can be swapped, the frame can't: when only parts (a cassette, a groupset) clash with the frame's
        # clues (its brakes, colour, generation), go by the frame and take those parts as swapped.
        frame = [c for c in clues if not c[2].text.startswith(PART_CLUES)]
        f_first, f_last = _clue_span(frame)
        if frame and not (f_first and f_last and f_first > f_last):
            for c in [c for c in clues if c not in frame and ((c[0] or 0) > (f_last or 9999) or
                                                             (c[1] or 9999) < (f_first or 0))]:
                clues.remove(c)
                notes.append(join(c[2], Msg("That part may have been swapped: the frame goes first.")))
            first, last = _clue_span(clues)
    evidence = [c[2] for c in clues] + notes
    if first and last and first > last:
        return {"status": WARN, "first": None, "last": None, "evidence": evidence,
                "headline": Msg("Details disagree"),
                "detail": Msg("The parts and colour point to different years; some parts may have been swapped.")}
    claimed = claims["year"]
    span = _span(first, last)
    inside = claimed and (first is None or claimed >= first) and (last is None or claimed <= last)
    if fallback and claimed and not inside:
        return {"status": UNKNOWN, "first": first, "last": last, "evidence": evidence, "fallback": True,
                "headline": Msg("Can't check {claimed}", claimed=claimed),
                "detail": Msg("The ad has no year clues, and we only know {name} from {years}: "
                              "it may be an older generation.", name=model["name"], years=span)}
    if claimed is None:
        status, headline = UNKNOWN, Msg("Probably {years}", years=span)
        detail = (Msg("The ad gives no year and no year clues; we know {name} from {years}.", name=model["name"],
                      years=span) if fallback else
                  Msg("The ad doesn't give a year, but its details point to {years}.", years=span))
    elif inside:
        # No window left when the only clues were parts the stated year overrules (estimate's swappable clues).
        status, headline = OK, Msg("Fits {years}", years=span) if first or last else Msg("{claimed} fits", claimed=claimed)
        detail = (Msg("{claimed} fits the years we know {name} from.", claimed=claimed, name=model["name"])
                  if fallback else Msg("{claimed} fits the ad's details.", claimed=claimed))
    elif claims["year_is_purchase"] and last and claimed > last:
        # Bought later than the details allow is normal for a second-hand bike, not a wrong year.
        status, headline = OK, Msg("Probably {years}", years=span)
        detail = Msg("{claimed} is when it was bought; the ad's details point to model year {years}.",
                     claimed=claimed, years=span)
    elif (first and claimed == first - 1) or (last and claimed == last + 1):
        status, headline = WARN, Msg("Just outside {years}", years=span)
        detail = Msg("{claimed} is one year off what the details allow: maybe the purchase year.", claimed=claimed)
    else:
        status, headline = BAD, Msg("Doesn't fit {years}", years=span)
        detail = Msg("The seller says {claimed}, but the ad's details point to {years}.", claimed=claimed, years=span)
    if claims["mentions_upgrades"]:
        evidence.append(Msg("The ad mentions upgrades, so a part may be newer than the bike."))
    return {"status": status, "first": first, "last": last, "headline": headline, "detail": detail,
            "evidence": evidence, "fallback": fallback}


def _clue_span(clues):
    """(first, last): where the clues' windows overlap, None for an open end."""
    first = max([c[0] for c in clues if c[0]] or [None], key=lambda y: y or 0)
    last = min([c[1] for c in clues if c[1]] or [None], key=lambda y: y or 9999)
    return first, last


# Cable-pulled disc brakes ("mechanische schijfremmen", TRP Spyre, Avid BB7) or quick releases on a disc-brake bike.
CABLE_DISC = (r"\bmechani\w*\s+(?:schijf\w*|disc\w*)|\b(?:schijf|disc)\w*\s*\(?\s*mechani|\bkabel\w*\s*schijfrem|"
              r"\bcable\w*\s+disc|\bspyre\b|\bbb\s?[57]\b")
QUICK_RELEASE = r"\bsnelspan\w*|\bquick[\s-]?release"


def cable_disc_years(model, low):
    """(first, first hydraulic year) for an ad that says its disc brakes are cable-pulled, or (from the hand-entered
    table only) that it has quick releases, on a model that came with hydraulic brakes; first is None when unknown.
    None when the ad says neither, or nothing dates the switch: the hand-entered CABLE_DISC_YEARS first, else the
    model's sheets when every one of them has hydraulic brakes (the year before the oldest is the newest a cable
    brake can be)."""
    cable = re.search(CABLE_DISC, low)
    entry = next(((f, h) for brand, pattern, f, h in CABLE_DISC_YEARS
                  if brand == model["brand"] and re.search(pattern, _plain(model["name"]))), None)
    if entry and (cable or re.search(QUICK_RELEASE, low)):
        return entry
    sheets = year_sheets(model)
    if cable and sheets and all(re.search(r"hydraul", _plain(spec(dict(model, specs=s["specs"]), "Rem") or ""))
                                for s in sheets.values()):
        return None, min(sheets)
    return None


def rim_brake_last_year(model):
    """The last model year a bike of this model can have rim brakes by its spec sheets: the year before the first
    sheet with disc brakes after its newest sheet with rim brakes. None without both."""
    brakes = {y: ref_brakes(dict(model, name="", specs=sheet["specs"])) for y, sheet in year_sheets(model).items()}
    rim = [y for y, b in brakes.items() if b == "Rim"]
    disc = [y for y, b in brakes.items() if b == "Disc"]
    # Without a sheet with rim brakes the switch isn't dated: an "Émonda SL 6 Disc" was never sold with rim brakes,
    # so a rim-brake ad is another model rather than an older one.
    later = [y for y in disc if y > max(rim)] if rim else []
    return min(later) - 1 if later else None


STATUS_RANK = {BAD: 3, WARN: 2, OK: 1, UNKNOWN: 0}


def age_summary(age, estimate, resolved=None):
    """The age tab's verdict, in line with its section: the age check and the year estimate together.
    The worse of the two leads; when one can't tell, the other speaks.

    The tab itself shows just the year (tab_headline): its pill already says whether to watch out, and the
    section below says why. That is the ad's year, or the model year we go by when the ad's year is when it was
    bought or the ad gives none. Without any year the tab keeps the headline."""
    tab = _age_summary(age, estimate, resolved)
    year = resolved["year"] if resolved and (resolved["how"] == "purchase" or not age.get("year")) else age.get("year")
    if year:
        tab["tab_headline"] = str(year)
    return tab


def flag_year_mismatch(tab, ad_year, resolved):
    """Check 294: the ad says 2023, the model year we go by (set by hand, the purchase year's model year, the
    colour's) is 2022. The age tab then can't say OK: it warns and names both years. An ad without a year, or one
    whose year we go by, keeps the tab as it is; so does a tab that already says not OK."""
    year = (resolved or {}).get("year")
    if not ad_year or not year or int(year) == int(ad_year) or tab["status"] == BAD:
        return tab
    headline = (tab["headline"] if (resolved or {}).get("how") == "purchase"
                else Msg("The ad says {ad}, we go by {year}", ad=ad_year, year=year))
    detail = join(Msg("The ad says {ad}, but this bike is a {year} model by our match: ask the seller which "
                      "year it is.", ad=ad_year, year=year), tab.get("detail"))
    return dict(tab, status=WARN, headline=headline, detail=detail, mismatch=True,
                tab_headline=Msg("{year}, not {ad}", year=year, ad=ad_year))


def _age_summary(age, estimate, resolved=None):
    # The tab's OK / watch out / not OK pill gives the verdict, so a check that adds up shows its year.
    adds_up = Msg("Model year {year}", year=age["year"]) if age["status"] == OK and age.get("year") else None
    if adds_up and resolved and resolved["how"] == "purchase":
        adds_up = Msg("Model year {year}, bought in {claimed}", year=resolved["year"], claimed=age["year"])
    if not age.get("year") and resolved:
        # No year in the ad: the tab gives the year we go by (resolve_year), not "Year not stated".
        return {"status": WARN, "headline": Msg("Probably {years}", years=resolved["year"]),
                "detail": join(year_note(resolved, {"year": None}) or (estimate or {}).get("detail"),
                               Msg("Ask for the invoice or the serial number."))}
    if not estimate or estimate["status"] == UNKNOWN and age["status"] != UNKNOWN or age.get("older"):
        # A bike older than any generation we know: say so, even when the parts fit the year.
        return {"status": age["status"], "headline": adds_up or age["headline"], "detail": age["detail"],
                "tab_headline": Msg("Older than we know") if age.get("older") and not adds_up else None}
    if age["status"] == UNKNOWN or STATUS_RANK[estimate["status"]] > STATUS_RANK[age["status"]]:
        # The tab sits under AGE, so it leaves out "Year estimate:" to keep to one line.
        return {"status": estimate["status"], "headline": Msg("Year estimate: {verdict}", verdict=estimate["headline"]),
                "tab_headline": estimate["headline"], "detail": estimate["detail"]}
    if adds_up:
        # Both agree: the year leads ("Fits 2024 or earlier" next to a green pill reads like a warning).
        return {"status": age["status"], "headline": adds_up, "detail": join(age["detail"], estimate["detail"])}
    return {"status": age["status"], "headline": Msg("{age} · {estimate}", age=age["headline"], estimate=estimate["headline"]),
            "detail": age["detail"]}


def _span(first, last):
    if first and last:
        return str(first) if first == last else f"{first}\u2013{last}"
    if first:
        return Msg("{year} or later", year=first)
    return Msg("{year} or earlier", year=last)


def _row(key, part, original, listing, status, result, step=0, ad_tier=None):
    return {"key": key, "part": Msg(part), "original": original, "listing": listing, "status": status,
            "result": Msg(result) if isinstance(result, str) else result, "step": step,
            "ref_tier": None, "ad_tier": ad_tier}


# The spec sheet labels a comparison row's original part is rated from, first found wins.
ROW_SPECS = {"frame": ("Frame", "Frameset", "Frame plus vork", "Material"), "brakes": ("Rem",), "wheels": ("Wiel voor", "Velg", "Wheelset"),
             "tyres": ("Buitenband", "Voorband"), "crankset": ("Crankstel",), "saddle": ("Zadel",)}


def _ref_tier(model, key):
    """The tier of the matched model's original part for a comparison row, or None."""
    for label in ROW_SPECS.get(key, ()):
        value = spec(model, label)
        if value and label in SPEC_PARTS:
            text = f"{frame_essentials(value)} {model['name']}" if SPEC_PARTS[label] == ("frame",) else str(value)
            return part_tier(SPEC_PARTS[label], text)
    return None


def _compare_tiers(key, part, original, listing, ref_tier, ad_tier):
    """A row saying whether the ad's part is an upgrade or a downgrade of the original."""
    step = ad_tier - ref_tier
    if step > 0:
        return _row(key, part, original, listing, OK, Msg("Upgrade, tier {a} to {b}", a=ref_tier, b=ad_tier), step,
                    ad_tier)
    if step < 0:
        return _row(key, part, original, listing, BAD, Msg("Downgrade, tier {a} to {b}", a=ref_tier, b=ad_tier), step,
                    ad_tier)
    return _row(key, part, original, listing, WARN, "Same tier, different part", ad_tier=ad_tier)


def photo_group(read):
    """The groupset a read of the ad's photos shows (webapp/photo_groupset.py), as detect_groupset gives it, or
    None when the read isn't sure enough or names no series we know."""
    from . import photo_groupset
    if not photo_groupset.usable(read):
        return None
    found = detect_groupset(photo_groupset.text_of(read))
    if found:
        extra = ELECTRONIC_NAME.get(found["name"].split()[0]) if found["electronic"] else None
        found["label"] = Msg("{label} **", label=f"{found['name']} {extra}" if extra else found["name"])
    return found


def photo_group_years(read):
    """(first, last, name) of the groupset generation a read of the ad's photos dates (GROUPSET_YEARS), from the
    groupset's model code or the crankset's, or None when the read isn't sure enough or names no dated code."""
    from . import photo_groupset
    texts = [photo_groupset.text_of(read)] if photo_groupset.usable(read) else []
    if (crank := photo_groupset.part_of(read, "crankset")):
        texts.append(photo_groupset.part_text("crankset", crank))
    for text in texts:
        low = _plain(text)
        for pattern, first, last, name in GROUPSET_YEARS:
            if re.search(pattern, low):
                return first, last, name
    return None


def photo_part(read, key):
    """A part ("crankset", "tyres", "wheels") a read of the ad's photos shows, as detect_part gives it ({"label", "tier"},
    the tier None when it names a part we can't rate), or None when the read isn't sure enough."""
    from . import photo_groupset
    part = photo_groupset.part_of(read, key)
    if not part:
        return None
    text = photo_groupset.part_text(key, part)
    return {"label": Msg("{label} **", label=text), "text": text,
            "tier": part_tier(PART_TABLES.get(key, (key,)), text)}


def photo_frame(read):
    """The frame material a read of the ad's photos shows ("Carbon"), or None."""
    from . import photo_groupset
    frame = photo_groupset.part_of(read, "frame")
    return frame["material"] if frame and frame["material"] in MATERIAL_LOWER else None


def photo_receipt(read):
    """The purchase receipt a read of the ad's photos shows, for the report, or None: {"date" (as shown),
    "year" (of purchase), "model_year", "shop", "bike", "price", "photos", "why" ({"en", "nl"})}."""
    from . import photo_groupset
    receipt = photo_groupset.receipt_of(read)
    if not receipt:
        return None
    date_text, year = receipt.get("date") or "", None
    m = re.match(r"((?:19|20)\d\d)(?:-(\d\d))?(?:-(\d\d))?$", date_text.strip())
    if m:
        year = int(m.group(1))
        date_text = "-".join(p for p in (m.group(3), m.group(2), m.group(1)) if p)  # 2021-03-12 as 12-03-2021
    model_year = receipt.get("model_year")
    today_year = date.today().year
    return {"date": date_text or None, "year": year if year and 1980 <= year <= today_year else None,
            "model_year": model_year if model_year and 1980 <= model_year <= today_year + 1 else None,
            "shop": receipt.get("shop") or None, "bike": receipt.get("bike") or None, "price": receipt.get("price") or None,
            "photos": receipt.get("photos") or [], "why": _photo_why(receipt)}


def _photo_why(read):
    """The evidence of a photo read, by language, for the hover on the row."""
    return {"en": read.get("evidence_en") or "", "nl": read.get("evidence_nl") or ""}


def check_specs(model, claims, impossible=None, photo_read=None, bike_year=None, no_sheet=False, today=None):
    """The ad's parts against the model's spec sheet. `bike_year` is the model year the report goes by: the ad's
    groupset drops a tier or two for its age (groupset_age_drop), as the original's does for its sheet's year;
    up- and downgrades still compare the tiers when new. With `no_sheet` the bike is older than any generation we
    know (resolve_year's "older"): we have no spec sheet of its year, so its parts aren't compared with another
    generation's sheet."""
    rows = []
    not_stated = Msg("Not stated")
    if no_sheet:
        # Nothing of a later generation stands in for the original, not even the frame its name implies.
        model, impossible = dict(model, specs={}, spec_year=None), None

    ref_group = detect_groupset(groupset_text(model))
    ref_group_label = spec(model, "Shifter") or (ref_group and ref_group["label"]) or Msg("Not in our data")
    # The ad's words first; when they don't name it, what its photos show.
    seen = None if claims["groupset"] else photo_group(photo_read)
    claimed = claims["groupset"] or seen
    if not ref_group or not claimed:
        rows.append(_row("groupset", "Groupset", ref_group_label, claimed["label"] if claimed else not_stated,
                         WARN if ref_group else UNKNOWN, "Ask seller" if ref_group else "Can't compare"))
    elif claimed["key"] != ref_group["key"] or claimed["tier"] != ref_group["tier"]:
        rows.append(_compare_tiers("groupset", "Groupset", ref_group_label, claimed["label"], ref_group["tier"],
                                   claimed["tier"]))
    elif claimed["electronic"] != ref_group["electronic"] and claimed["electronic"]:
        rows.append(_row("groupset", "Groupset", ref_group_label, claimed["label"], WARN,
                         "Electronic in ad, mechanical original"))
    else:
        rows.append(_row("groupset", "Groupset", ref_group_label, claimed["label"], OK, "Matches"))

    for key, part, ref_val, ad_val in (
        ("frame", "Frame", None if no_sheet else ref_material(model) or (impossible and impossible["made_in"][0]),
         claims["material"]),
        ("brakes", "Brakes", ref_brakes(model), claims["brakes"]),
    ):
        shown, ref_grade, ref_grade_tier = ref_frame(model) if key == "frame" else (spec(model, "Rem"), None, None)
        frame_seen = photo_frame(photo_read) if key == "frame" and not ad_val else None
        ad_val = ad_val or frame_seen
        ad_shown = Msg("{label} **", label=Msg(ad_val)) if frame_seen \
            else Msg(ad_val) if ad_val else not_stated
        if not ref_val:
            rows.append(_row(key, part, shown or Msg("Not in our data"), ad_shown, UNKNOWN, "Can't compare"))
        elif not ad_val:
            rows.append(_row(key, part, shown or Msg(ref_val), not_stated, WARN, "Ask seller"))
        elif ad_val == ref_val and key == "frame" and claims.get("frame_grade") and ref_grade_tier and not frame_seen:
            # Same material, and the ad names its grade: a 500 Series frame isn't the 800 Series original.
            ad_tier = part_tier(("frame",), claims["frame_grade"])
            ad_shown = Msg("{material}, {grade}", material=ad_shown, grade=claims["frame_grade"])
            if not ad_tier or ad_tier == ref_grade_tier:
                rows.append(_row(key, part, shown, ad_shown, OK, "Matches", ad_tier=ad_tier))
            else:
                rows.append(_compare_tiers(key, part, shown, ad_shown, ref_grade_tier, ad_tier))
        elif ad_val == ref_val:
            rows.append(_row(key, part, shown or Msg(ref_val), ad_shown, OK, "Matches"))
        elif key == "frame" and impossible:
            rows.append(_row(key, part, shown or Msg(ref_val), ad_shown, BAD,
                             f"Never made in {MATERIAL_LOWER[ad_val]}"))
        else:
            rows.append(_row(key, part, shown or Msg(ref_val), ad_shown, BAD, "Differs"))
        if frame_seen:
            rows[-1]["photo_why"] = _photo_why(photo_read["frame"])

    for key, part, keys in (("wheels", "Wheels", ("Wiel voor", "Velg", "Wheelset")),
                              ("tyres", "Tyres", ("Buitenband", "Voorband")), ("crankset", "Crankset", ("Crankstel",)),
                              ("saddle", "Saddle", ("Zadel",))):
        ref_val, ad = spec(model, *keys), claims.get(key)
        # The ad's words first; when they don't name the part, what its photos show. Wheels the ad only calls
        # "carbonwielen" (check 71) give way to the wheelset its photos name.
        # Vague: names no wheelset (WHEEL_NAMES) and rates only for the word "carbon" ("Wielen: Fulcrum Racing 5"
        # and "Princeton CarbonWorks 4550" aren't vague; "carbonwielen" is).
        label = _plain(str(ad["label"])) if ad else ""
        vague = key == "wheels" and ad and not re.search(WHEEL_NAMES, label) \
            and not part_tier(("wheels",), re.sub(r"carbon\w*|\boclv\b", " ", label))
        part_seen = photo_part(photo_read, key) if key in ("crankset", "tyres", "wheels") and (not ad or vague) else None
        if part_seen and ad and not part_seen["tier"]:
            part_seen = None  # a wheelset we can't rate says less than "carbon"
        ad = part_seen or ad
        ref_tier = part_tier(PART_TABLES.get(key, (key,)), ref_val) if ref_val else None
        if ad and ref_tier and ad["tier"]:
            if ad["tier"] == ref_tier:  # often the same wheels or tyres, named differently
                rows.append(_row(key, part, ref_val, ad["label"], OK, "Same tier", ad_tier=ad["tier"]))
            elif key == "wheels" and same_wheel_family(ad.get("text") or ad["label"], ref_val):
                rows.append(_row(key, part, ref_val, ad["label"], OK, "Matches", ad_tier=ref_tier))
            else:
                rows.append(_compare_tiers(key, part, ref_val, ad["label"], ref_tier, ad["tier"]))
        elif ad:
            rows.append(_row(key, part, ref_val or Msg("Not in our data"), ad["label"], UNKNOWN, "Can't compare"))
        elif ref_val:
            rows.append(_row(key, part, ref_val, None, UNKNOWN, "Compare photos"))
        if part_seen:
            rows[-1]["photo_why"] = _photo_why(photo_read[key])

    for row in rows:
        row["ref_tier"] = ref_group["tier"] if row["key"] == "groupset" and ref_group else _ref_tier(model, row["key"])
    if claimed:
        rows[0]["ad_tier"] = claimed["tier"]
    rows[0]["from_photos"] = bool(seen)
    if seen:
        rows[0]["photo_why"] = _photo_why(photo_read)
    # An older groupset rates lower, the ad's by the bike's year and the original's by its sheet's year.
    for side, year in (("ad", bike_year), ("ref", None if no_sheet else model.get("spec_year") or sheet_year(model))):
        rows[0][f"{side}_aged"] = None
        tier, drop = rows[0][f"{side}_tier"], groupset_age_drop(year, today)
        if tier and drop and tier > 1:
            rows[0][f"{side}_aged"] = {"new": tier, "age": (today or date.today()).year - int(year)}
            rows[0][f"{side}_tier"] = max(1, tier - drop)

    down = sum(1 for r in rows if r["step"] < 0)
    up = sum(1 for r in rows if r["step"] > 0)
    differ = sum(1 for r in rows if r["status"] == BAD and not r["step"])
    warn = sum(1 for r in rows if r["status"] == WARN)
    counts = [Msg("{n} part differs" if differ == 1 else "{n} parts differ", n=differ) if differ else None,
              Msg("{n} part downgraded" if down == 1 else "{n} parts downgraded", n=down) if down else None,
              Msg("{n} part upgraded" if up == 1 else "{n} parts upgraded", n=up) if up else None]
    if differ or down:
        status, headline = BAD, join_list(counts)
    elif up:
        status, headline = OK, join_list(counts)
    elif warn:
        status, headline = WARN, Msg("Not enough detail")
    else:
        status, headline = OK, Msg("Matches the original")
    detail = join(claims["mentions_upgrades"] and Msg("The seller mentions changed parts."),
                  seen and Msg("The ad doesn't name the groupset; we read it from the photos.") or None)
    # One heading names what was compared: the brand, the model as the "Matched to" card shows it, and the year.
    sheet = model.get("spec_year") or scrape_year(model)
    shown = model_title(model["name"])
    title = (Msg("Parts compared with the specs of {brand} {name} {year}", brand=model["brand"], name=shown,
                 year=sheet) if sheet else
             Msg("Parts compared with the specs of {brand} {name}", brand=model["brand"], name=shown))
    # The report tab's pill says whether it matches; the tab's headline says what was compared.
    # The tab keeps to one line: with more than one count, the counts without "part(s)".
    short = [Msg("{n} differs" if differ == 1 else "{n} differ", n=differ) if differ else None,
             Msg("{n} lower", n=down) if down else None, Msg("{n} better", n=up) if up else None]
    tab = (Msg("Original parts") if status == OK and not up else
           join_list(short) if sum(map(bool, short)) > 1 else headline)
    if no_sheet:
        status, headline, tab = UNKNOWN, Msg("No spec sheet for {year}", year=bike_year), Msg("No spec sheet")
        title = Msg("Spec comparison")
        detail = join(Msg("The oldest {name} we know is a later generation, and we don't have the spec sheet of the "
                          "{year} bike, so we can't compare its parts with the original.", name=model["name"],
                          year=bike_year),
                      claims["mentions_upgrades"] and Msg("The seller mentions changed parts."))
    return {"status": status, "headline": headline, "tab_headline": tab, "title": title, "detail": detail, "rows": rows,
            "photo_groupset": photo_read if seen else None,
            "photo_parts": [r["key"] for r in rows if r.get("photo_why")]}


def size_options(brand):
    return SIZE_CHARTS.get(brand, GENERIC_SIZE_CHART)


MODEL_CHARTS_FILE = os.path.join(os.path.dirname(__file__), "size_charts.json")
_model_charts = {}


def model_charts():
    """Each model's own size chart by slug, as brand_scrapers/sizing.py collected them."""
    try:
        mtime = os.path.getmtime(MODEL_CHARTS_FILE)
    except OSError:
        return {}
    if _model_charts.get("mtime") != mtime:
        try:
            with open(MODEL_CHARTS_FILE, encoding="utf-8") as fh:
                charts = json.load(fh).get("models") or {}
        except (OSError, ValueError):
            charts = {}
        _model_charts.update(mtime=mtime, charts=charts)
    return _model_charts["charts"]


SIZE_SOURCE_NOTES = {
    "brand": "{brand}'s own size chart for this model.",
    "geometry": "This model's own sizes and geometry; {brand} publishes rider heights only in its general size guide.",
    "listed": "The sizes {brand} sells this model in, with the rider heights of {brand}'s general size guide.",
    "generic": SIZE_NOTE,
}


LETTER_SIZES = ["3XS", "2XS", "XS", "S", "SM", "M", "ML", "L", "XL", "2XL", "3XL"]


def _size_order(label):
    if label.isdigit():
        return 0, int(label)
    return 1, LETTER_SIZES.index(label) if label in LETTER_SIZES else len(LETTER_SIZES)


def size_systems(labels):
    """Split size labels into frame sizes in cm and letter sizes: [(heading, labels)], empty groups left out."""
    labels = list(labels)
    groups = [("Frame size (cm)", [k for k in labels if k.isdigit()]),
              ("Letter sizes", [k for k in labels if not k.isdigit()])]
    return [g for g in groups if g[1]]


def model_size_chart(model):
    """The model's own chart when we have it, else the brand chart.

    {"sizes": {label: (low, high)}, "geometry": {label: (stack, reach)}, "source": brand|geometry|generic, "url"}
    """
    own = model_charts().get(model.get("slug") or "")
    brand_chart = size_options(model["brand"])
    if own and own["source"] == "geometry":
        # Only geometry published: the model's own sizes, with the rider heights of the brand's size guide (a cm
        # size the guide skips, like Specialized's 48, between its neighbours').
        sizes = listed_sizes(own["sizes"], brand_chart)
    else:
        sizes = {k: (v["low"], v["high"]) for k, v in (own or {}).get("sizes", {}).items() if v.get("low")}
    sizes = dict(sorted(sizes.items(), key=lambda kv: _size_order(kv[0])))
    if not sizes and model.get("sizes"):
        # No chart of its own, but the brand's site lists the sizes it is sold in: the brand chart cut to those.
        listed = listed_sizes(model["sizes"], brand_chart)
        if listed:
            return {"sizes": listed, "geometry": {}, "source": "listed", "url": None}
    if not sizes:
        return {"sizes": brand_chart, "geometry": {}, "source": "generic", "url": None}
    return {"sizes": sizes, "source": own["source"], "url": own.get("url"),
            "geometry": {k: (v["stack"], v["reach"]) for k, v in own["sizes"].items()
                         if v.get("stack") and v.get("reach")}}


# How brand sites spell the sizes of our charts: Cannondale's MD, Giant's M/L.
SIZE_SPELLINGS = {"XXS": "2XS", "XXL": "2XL", "SM": "S", "MD": "M", "LG": "L", "M/L": "ML", "S/M": "SM"}


def listed_sizes(labels, brand_chart):
    """The brand chart cut to the sizes a model is sold in: {label: (low, high)}, smallest first.

    A frame size in cm that the brand chart lacks gets rider heights between its neighbours'. Labels that aren't
    frame sizes (Factor lists its stem lengths with them) are left out.
    """
    numbers = sorted((int(k), v) for k, v in brand_chart.items() if k.isdigit())
    out = {}
    for raw in labels:
        label = str(raw).strip().rstrip(":").upper()
        if label not in brand_chart:
            label = SIZE_SPELLINGS.get(label, label)
        if label in brand_chart:
            out[label] = tuple(brand_chart[label])
        elif label.isdigit() and len(numbers) > 1:
            n = int(label)
            below = [x for x in numbers if x[0] < n]
            above = [x for x in numbers if x[0] > n]
            if below and above:
                (a, (alo, ahi)), (b, (blo, bhi)) = below[-1], above[0]
                f = (n - a) / (b - a)
                out[label] = (round(alo + f * (blo - alo)), round(ahi + f * (bhi - ahi)))
    return dict(sorted(out.items(), key=lambda kv: _size_order(kv[0])))


def size_note(chart, brand):
    return Msg(SIZE_SOURCE_NOTES[chart["source"]], brand=brand)


def _line_label(names):
    """The words all names share, in order: 'Domane SL 5 Gen 4' + 'Domane SL 6 Gen 4' -> 'Domane SL Gen 4'."""
    words = [n.replace(" - ", " ").split() for n in names]
    common = [w for w in words[0] if all(w.lower() in map(str.lower, other) for other in words[1:])]
    return " ".join(common) or names[0]


def size_lines(models, brand):
    """A brand's models grouped by family and size chart, for the size finder's model picker.

    Builds that share a frame share a chart, so 'Madone SLR 7' and 'Madone SLR 9' become one line.
    Models without their own chart are grouped per family on the brand chart.
    """
    groups = {}
    for m in models:
        if m["brand"] != brand:
            continue
        chart = model_size_chart(m)
        own = {k: chart["sizes"][k] + chart["geometry"].get(k, ()) for k in chart["sizes"]}
        key = (family_of(m["name"]), json.dumps(own, sort_keys=True) if chart["source"] != "generic" else "")
        groups.setdefault(key, {"family": key[0], "chart": chart, "models": []})["models"].append(m)
    lines = []
    for group in groups.values():
        names = sorted(m["name"] for m in group["models"])
        group["models"].sort(key=lambda m: m["name"])
        group["key"] = group["models"][0]["slug"]
        group["label"] = _line_label(names) if len(names) > 1 else names[0]
        lines.append(group)
    seen, per_family = {}, {}
    for line in lines:
        seen[line["label"]] = seen.get(line["label"], 0) + 1
        per_family[line["family"]] = per_family.get(line["family"], 0) + 1
    for line in lines:
        sizes = list(line["chart"]["sizes"])
        bare = " " not in line["label"] and per_family[line["family"]] > 1  # just 'Madone' next to other Madones
        if (seen[line["label"]] > 1 or bare) and line["chart"]["source"] != "generic":
            line["label"] += f" ({sizes[0]}–{sizes[-1]})" if len(sizes) > 1 else f" ({sizes[0]})"
    return sorted(lines, key=lambda l: (l["family"], l["chart"]["source"] == "generic", l["label"]))


def size_picker(lines):
    """The size finder's model picker: [(discipline key, [family])], each family {"name", "lines": [(line, short)]}.

    A family is the first word of its lines' labels, plus any plain words they all share after it ('Domane',
    'Domane+', 'FX Sport', 'Speed Concept'; not grades like 'SLR'). Short is the line's label without the family
    ('AL 2 Gen 4'), the whole label where that leaves only a size range or a number, or None for the family's
    brand chart line (shown as 'Other Domane').
    A family goes under the discipline most of its models have, in reference.DISCIPLINES order.
    """
    by_word = {}
    for line in lines:
        by_word.setdefault(_plain(line["label"].split(" ")[0]), []).append(line)
    order = [k for k, _ in DISCIPLINES] + ["other"]
    types = {}
    for group in by_word.values():
        group.sort(key=lambda l: l["chart"]["source"] == "generic")  # stable: keeps size_lines' order otherwise
        words = [l["label"].split(" ") for l in group]
        shared = [words[0][0]]
        for column in list(zip(*words))[1:]:
            word = column[0]
            if len({w.lower() for w in column}) > 1 or not (word.isalpha() and word[0].isupper() and word[1:].islower()):
                break
            shared.append(word)
        name = " ".join(shared)
        votes = {}
        for line in group:
            for m in line["models"]:
                votes[discipline_of(m)] = votes.get(discipline_of(m), 0) + 1
        kind = max(votes, key=lambda k: (votes[k], -order.index(k)))
        family = {"name": name, "lines": []}
        for line in group:
            rest = line["label"][len(name):].strip()
            if len(group) == 1 or not any(c.isalpha() for c in rest):
                rest = ""
            if line["chart"]["source"] == "generic" and len(group) > 1:
                short = None
            else:
                short = line["label"] if not rest or rest.startswith("(") else rest
            family["lines"].append((line, short))
        types.setdefault(kind, []).append(family)
    return [(k, sorted(types[k], key=lambda f: _plain(f["name"]))) for k in order if k in types]


def _cm_between(chart, cm):
    """Rider heights for frame size cm, drawn between the chart's own cm sizes either side of it, or None."""
    numeric = sorted((int(k), v) for k, v in chart.items() if k.isdigit())
    below = [(k, v) for k, v in numeric if k <= cm]
    above = [(k, v) for k, v in numeric if k >= cm]
    if not below or not above:
        return None
    (k0, (lo0, hi0)), (k1, (lo1, hi1)) = below[-1], above[0]
    share = (cm - k0) / (k1 - k0) if k1 != k0 else 0
    return round(lo0 + (lo1 - lo0) * share), round(hi0 + (hi1 - hi0) * share)


def estimate_size(chart, size):
    """((low, high), how) rider heights for a frame size in cm the chart doesn't list, or None.

    "between": drawn between the chart's own cm sizes either side of it; "general": from the general chart
    (its own row, or between its rows: it has 56 and 58, not 57), for a chart without cm sizes around it, such
    as Canyon's and Giant's letter sizes. Letter sizes aren't guessed."""
    if not size.isdigit():
        return None
    own = _cm_between(chart, int(size))
    if own:
        return own, "between"
    general = _cm_between(GENERIC_SIZE_CHART, int(size))
    return (general, "general") if general else None


def check_size(model, claims, rider_height=None):
    own = model_size_chart(model)
    size = claims["size"]
    if size and size not in own["sizes"] and own["source"] != "generic":
        own = {"sizes": size_options(model["brand"]), "geometry": {}, "source": "generic", "url": None}
    chart = own["sizes"]
    notes = [size_note(own, model["brand"])]
    rows = [{"size": k, "low": lo, "high": hi, "selected": k == size}
            for k, (lo, hi) in chart.items() if k.isdigit() == bool(size and size.isdigit())] if size else []
    if not size:
        return {"status": WARN, "headline": Msg("Size not stated"), "detail": Msg("Ask the seller for the frame size."),
                "rows": [], "fit": None, "notes": notes}
    estimated = None if size in chart else estimate_size(chart, size)
    if estimated:
        # A cm size the chart skips (Cube and Orbea go 50, 53; Canyon and Giant size by letter): a rider-height
        # estimate still beats none, flagged as such.
        (lo, hi), how = estimated
        chart = {**chart, size: (lo, hi)}
        notes.append(Msg("{brand}'s chart has no size {size}; these heights are estimated from its neighbouring sizes."
                         if how == "between" else
                         "{brand}'s chart has no size {size}; these heights come from a general road bike chart.",
                         brand=model["brand"], size=size))
        rows = sorted(rows + [{"size": size, "low": lo, "high": hi, "selected": True, "estimated": True}],
                      key=lambda r: _size_order(r["size"]))
    if size not in chart:
        return {"status": UNKNOWN, "headline": Msg("Size {size}", size=size),
                "detail": Msg("{brand} doesn't use size {size} in our chart. Ask the seller to check the frame sticker.",
                              brand=model["brand"], size=size),
                "rows": rows, "fit": None, "notes": notes}
    lo, hi = chart[size]
    fit = None
    if rider_height:
        if lo <= rider_height <= hi:
            fit = {"status": OK, "text": Msg("Good fit")}
        elif lo - 4 <= rider_height <= hi + 4:
            fit = {"status": WARN, "text": Msg("Borderline, test ride it")}
        else:
            fit = {"status": BAD, "text": Msg("Wrong size for you")}
    return {"status": fit["status"] if fit else OK, "headline": Msg("Size {size}", size=size),
            "detail": Msg("Fits riders of about {lo} to {hi} cm.", lo=lo, hi=hi), "rows": rows, "fit": fit,
            "fits": (lo, hi), "notes": notes}


CONDITION_FACTOR = {"like-new": 1.05, None: 1.0, "used": 0.92, "damaged": 0.6}
CONDITION_LABEL = {"like-new": "like new", "used": "used", "damaged": "damaged"}
# A bike this many years old isn't like new, whatever the ad says: rubber, bearings and the frame have aged.
LIKE_NEW_MAX_AGE = 10
# The most the downgraded parts together take off the value (see check_value).
DOWNGRADE_CAP = 0.40


def downgrade_cut(row):
    """What a downgraded comparison row takes off the value: the first tier dropped counts in full (10% for the
    groupset, 5% for another part), each further tier half that (groupset 10, 5, 5, ...; others 5, 2.5, 2.5, ...)."""
    first = 0.10 if row["key"] == "groupset" else 0.05
    return first + first / 2 * (-row["step"] - 1)


def year_note(resolved, claims):
    """Which year the report goes by and why, or None when it's simply the year in the ad."""
    year, how = resolved["year"], resolved["how"]
    span = _span(resolved["first"], resolved["last"])
    if how == "purchase" and claims.get("year_from") == "receipt":
        return Msg("The receipt in the ad's photos dates the purchase to {claimed}; we go by model year {year}.",
                   claimed=claims["year"], year=year)
    if how == "purchase":
        return Msg("The ad gives {claimed} as the purchase year; we go by model year {year}.", claimed=claims["year"], year=year)
    if how == "age":
        return Msg("The ad's age makes it about {claimed}; its details point to {year}, so we go by {year}.",
                   claimed=claims["year"], year=year)
    if how == "details":
        return Msg("The stated {claimed} doesn't fit the ad's details ({years}), so we go by {year}.",
                   claimed=claims["year"], years=span, year=year)
    if how == "photo":
        return Msg("The ad gives no year; its colour is in the {year} photos, so we go by {year}.", year=year)
    if how == "estimate":
        return Msg("The ad gives no year; its details point to {years}, so we go by {year}, the middle.", years=span, year=year)
    if how == "generation":
        return Msg("The ad gives no year; this generation was sold {years}, so we go by {year}, the middle.",
                   years=span, year=year)
    if how == "older":
        return Msg("Probably older than any generation we know, so its new price may have been different; we go by "
                   "{year}, the year in the ad.", year=year)
    if how == "catalogue":
        return Msg("The ad gives no year; we go by {year}, the year in our catalogue.", year=year)
    return None


def check_value(model, claims, asking, spec_result, age_result, today=None, year_estimate=None, resolved=None):
    today = today or date.today()
    resolved = resolved or resolve_year(model, claims, age_result, year_estimate, today)
    model_year = resolved["year"]
    # Our catalogue's new price; for a line no longer sold, the price on the sheet of that year or the closest one
    # (the archived sheets' prices are less sure: a sheet can list another version's price).
    prices = year_prices(model)
    german = False
    sheet = ((model.get("year_specs") or {}).get("years") or {}).get(str(model_year)) or {}
    if sheet.get("price"):  # that year's own new price, as the report's heading shows it (new_price)
        original, price_year = sheet["price"], model_year
    elif model.get("price_eur"):
        original = model["price_eur"]
        price_year = scrape_year(model)
    else:
        price_year = min(prices, key=lambda y: (abs(y - model_year), -y)) if prices else None
        original, german = prices.get(price_year, (None, False))
    if not original:
        return {"status": UNKNOWN, "headline": Msg("No original price"),
                "detail": Msg("We don't have a new price for this model.")}
    age = max(0, today.year - model_year)
    # Rough curve: about 25% off in the first year, then about 12% a year.
    factor = 0.80 if age == 0 else 0.75 * (0.88 ** (age - 1))
    # How the estimate is built, step by step, for the "how we estimate this" fold.
    steps = [{"label": Msg("New price"), "value": original},
             {"label": Msg("{n} years old", n=age) if age != 1 else Msg("1 year old"),
              "value": round(original * factor, -1), "change": factor - 1}]
    condition_key = claims["condition"]
    aged_out = condition_key == "like-new" and age >= LIKE_NEW_MAX_AGE
    if aged_out:
        condition_key = None  # counted as normal use
    factor *= CONDITION_FACTOR.get(condition_key, 1.0)
    if CONDITION_FACTOR.get(condition_key, 1.0) != 1.0:
        steps.append({"label": Msg("Condition: {condition}", condition=Msg(CONDITION_LABEL[condition_key])),
                      "value": round(original * factor, -1), "change": CONDITION_FACTOR[condition_key] - 1})
    # Downgraded parts lower the value by the tiers they drop (downgrade_cut: groupset 10% for the first tier and
    # 5% for each next, other parts half that). The cuts are added up first and taken off once (groupset 1 tier +
    # wheels 3 tiers = 10 + 5 + 2.5 + 2.5 = 20%), so each extra mismatch weighs as much as the first; capped at
    # DOWNGRADE_CAP. Upgrades rarely raise a used bike's price, so they don't count.
    downgraded = [r for r in spec_result["rows"] if r.get("step", 0) < 0]
    if downgraded:
        down = min(DOWNGRADE_CAP, sum(downgrade_cut(r) for r in downgraded))
        factor *= 1 - down
        steps.append({"label": Msg("Downgraded parts"), "value": round(original * factor, -1), "change": -down})
    mid = original * factor
    low, high = round(mid * 0.9, -1), round(mid * 1.1, -1)
    condition = (Msg("Normal use") if aged_out else
                 Msg(CONDITION_LABEL[claims["condition"]]) if claims["condition"] else None)
    result = {"original": original, "model_year": model_year, "age": age, "low": low, "high": high,
              "downgraded": bool(downgraded),
              "condition": condition, "asking": asking, "steps": steps, "slider": price_slider(low, high, original, asking),
              "notes": [Msg("Rough estimate: new price, age and condition only. Comparable ads aren't used yet."),
                        Msg("New price is the {year} German list price (TOUR/BIKE database), which can differ "
                            "from the Dutch price and from what this bike cost new.", year=price_year) if german else
                        Msg("New price is the {year} Dutch price, which can differ from what this bike cost new.",
                            year=price_year or today.year)]}
    why = year_note(resolved, claims)
    if why:
        result["notes"].append(why)
    if aged_out:
        result["notes"].append(Msg("The ad says like new, but a bike {age} years old isn't, so we count it as "
                                   "normal use.", age=age))
    if not resolved["reliable"]:
        # We can't disprove the ad's year, so we go by it, but the price is this generation's.
        result["notes"].append(Msg("The bike is probably an earlier generation than {name}, whose new price we don't "
                                   "have; an older generation is usually worth less.", name=model["name"]))
    if downgraded:
        result["notes"].append(Msg("Lowered for the downgraded parts."))
    if not asking:
        result.update(status=UNKNOWN, headline=Msg("Fair {low} to {high}", low=eur(low), high=eur(high)),
                      detail=Msg("Add the asking price to see how it compares."))
        return result
    # Anything above the fair range is too high, even by a few euros: a price over the range is never called fair.
    if asking > high:
        result.update(status=WARN, headline=Msg("ca. {diff} too high", diff=eur(asking - high)))
    elif asking < low * 0.6:
        result.update(status=BAD, headline=Msg("Suspiciously cheap"))
    elif asking < low * 0.95:
        result.update(status=OK, headline=Msg("Below the fair range"))
    else:
        result.update(status=OK, headline=Msg("Fair price"))
    if condition:
        detail = Msg("Fair range {low} to {high} for a {year} bike in {condition} condition.",
                     low=eur(low), high=eur(high), year=model_year, condition=condition)
    else:
        detail = Msg("Fair range {low} to {high} for a {year} bike.", low=eur(low), high=eur(high), year=model_year)
    # One line under the verdict: how far the asking price is from the range, and what that means.
    if asking > high:
        verdict = Msg("The asking price is {diff} above the fair range, which goes up to {high}. "
                      "There's room to negotiate.", diff=eur(asking - high), high=eur(high))
    elif asking < low:
        verdict = Msg("The asking price is {diff} below the fair range. A good deal, if the condition matches "
                      "the ad.", diff=eur(low - asking))
    else:
        verdict = Msg("The asking price is within the fair range.")
    if result["status"] == BAD:
        warning = Msg("A price this low can mean a stolen bike or a scam. Ask for the invoice and meet in person.")
        detail = join(detail, warning)
        verdict = join(Msg("The asking price is {diff} below the fair range.", diff=eur(low - asking)), warning)
    result["verdict"] = verdict
    result["detail"] = detail
    result["bar"] = value_bar(low, high, original, asking)
    return result


def value_bar(low, high, original, asking=None):
    """Where the fair range (and the asking price, if any) sit on a bar from €0 to a bit past the new price."""
    hi_axis = max(original, asking or 0) * 1.05
    return {"low": 100 * low / hi_axis, "width": 100 * (high - low) / hi_axis,
            "asking": min(99.5, 100 * asking / hi_axis) if asking else None,
            "max": hi_axis, "ticks": axis_ticks(hi_axis)}


def price_slider(low, high, original, asking=None):
    """The report's slider: from €0 to the new price the estimate went by (that model year's), so the fair range
    reads as a share of what the bike cost new. Positions are % along the track; an asking price above the new
    price sits at the end, marked beyond."""
    raw = original / 5
    magnitude = 10 ** (len(str(int(raw))) - 1)
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)

    def at(value):
        return round(min(100.0, 100 * value / original), 2)

    ticks, value = [], 0
    while value < original * 0.88:  # a round tick too close to the new price would collide with its label
        ticks.append((value, at(value)))
        value += step
    ticks.append((original, 100.0))
    # On a phone only the ends and the tick nearest the middle fit; the others are marked minor.
    middle = min(range(1, len(ticks) - 1), key=lambda i: abs(ticks[i][1] - 50), default=None)
    ticks = [(v, pos, i not in (0, len(ticks) - 1, middle)) for i, (v, pos) in enumerate(ticks)]
    out = {"low": at(low), "high": at(high), "suspect": at(low * 0.6), "ticks": ticks,
           # Below this the asking price is "suspiciously cheap" (see check_value), tinted red on the track.
           "label": at(high) - at(low) >= 14,  # room for "FAIR" in the band
           "narrow": at(high) - at(low) < 30}  # but not on a phone
    if asking:
        out["asking"] = at(asking)
        out["beyond"] = asking > original
        # The label above the knob stays inside the track near its ends.
        out["align"] = "start" if out["asking"] < 25 else "end" if out["asking"] > 75 else "middle"
        if low <= asking <= high:
            out["label"] = False  # the knob sits on the band: no label under it
    return out


def axis_ticks(top):
    """Round euro steps from €0 to the axis end, as (value, % along the bar); the end itself is always the last tick."""
    raw = top / 5
    magnitude = 10 ** (len(str(int(raw))) - 1)
    step = next(m * magnitude for m in (1, 2, 2.5, 5, 10) if m * magnitude >= raw)
    ticks, value = [], 0
    while value < top * 0.9:  # a round tick too close to the end would collide with its label
        ticks.append((value, 100 * value / top))
        value += step
    return ticks + [(top, 100.0)]


def seller_questions(model, claims, age, specs, size, material_alert=None):
    # The frame number, always: it dates the bike and shows whether it was reported stolen.
    qs = [Msg("Can you send a photo of the serial number under the bottom bracket?")]
    if material_alert:
        qs.append(material_alert["question"])
    if age["status"] in (WARN, BAD, UNKNOWN):
        qs.append(Msg("Do you have the original invoice? Which year did you buy it?"))
    for row in specs["rows"]:
        if row["key"] == "groupset" and row["status"] == BAD:
            qs.append(Msg("The original came with {original}. Was the groupset changed, and do you still have the "
                          "original parts?", original=row["original"]))
        elif row["key"] == "frame" and material_alert:
            continue
        elif row["status"] == BAD:
            qs.append(Msg("The original has {original} for the {part}. Can you explain the difference?",
                          original=row["original"], part=row["part"]))
        elif row.get("step", 0) > 0:
            qs.append(Msg("Do you still have the original {part} ({original})?", part=row["part"],
                          original=str(row["original"]).split(",")[0]))
        elif row["key"] == "wheels" and row["status"] == UNKNOWN:
            qs.append(Msg("Are these the original wheels ({wheels})?", wheels=str(row["original"]).split(",")[0]))
    if size["status"] in (WARN, UNKNOWN):
        qs.append(Msg("What frame size is printed on the frame?"))
    if claims["condition"] is None:
        qs.append(Msg("Has it been in a crash, and are there any cracks or deep scratches on the frame?"))
    return qs[:6]


# What an admin can set by hand on a check (the report's edit mode, webapp/app.py set_override), kept in
# checks.overrides as JSON: the model (its slug, which survives a catalogue reload), the model year, the groupset
# ({"key", "tier", "electronic"}), the frame size, the ad photo shown first (its name as checks.photos has it) and the
# colourway (its name, one of colour_choices of the model). A recheck runs the matching again but keeps these: they win
# over what the ad's words and photos say.
OVERRIDE_KEYS = ("model", "year", "groupset", "size", "main_photo", "colour")


def colour_choices(model):
    """The colourway names an admin can pick for a model: every model year's, the newest first, then today's."""
    if not model:
        return []
    names = [c for _y, s in sorted(year_sheets(model).items(), reverse=True) for c in s["colours"]]
    return list(dict.fromkeys([*names, *(w["name"] for w in model.get("colorways") or [])]))


def groupset_choices():
    """The groupsets an admin can pick: [{"key", "tier", "name"}], one per key and tier (GRX comes in three)."""
    seen, out = set(), []
    for key, name, _pattern, tier in GROUPSETS:
        if (key, tier) not in seen:
            seen.add((key, tier))
            out.append({"key": key, "tier": tier, "name": name})
    grx = [g for g in out if g["key"] == "grx"]
    for g, series in zip(grx, ("400", "600", "800")):
        g["name"] = f"Shimano GRX {series}"
    return out


def groupset_claim(chosen):
    """A groupset set by hand ({"key", "tier", "electronic"}) as read_claims gives one, or None when unknown."""
    found = next((g for g in groupset_choices() if g["key"] == chosen.get("key")
                  and (chosen.get("tier") is None or g["tier"] == chosen["tier"])), None)
    if not found:
        return None
    electronic = bool(chosen.get("electronic"))
    return {"key": found["key"], "name": found["name"], "tier": found["tier"], "electronic": electronic,
            "label": found["name"] + (" (electronic)" if electronic else ""), "by_hand": True}


def apply_overrides(claims, overrides):
    """The ad's claims with the year, groupset and size an admin set by hand in their place."""
    if not overrides:
        return claims
    claims = dict(claims)
    if overrides.get("year"):
        claims.update(year=int(overrides["year"]), year_is_purchase=False, year_from="admin")
    if overrides.get("size"):
        claims["size"] = str(overrides["size"])
    if overrides.get("groupset") and (group := groupset_claim(overrides["groupset"])):
        claims["groupset"] = group
    return claims


def build_choice(chosen, models, claims, listing, by_hand=False):
    """Which build of a model with builds (BUILD_BRANDS) the check works with, or None for other models:
    {"all": every build, cheapest first; "state": "named" (the ad's groupset is one of them, or the visitor picked
    one), "unknown" (the ad names no groupset) or "other" (it names one the model isn't sold with today);
    "used": the build the price works from: the named one, else the middle-priced complete build;
    "frame_only": the ad sells only the frame}."""
    if not chosen or chosen.get("brand") not in BUILD_BRANDS:
        return None
    builds = builds_of(chosen, models, split=split_build)
    if len(builds) < 2:
        return None
    text = f"{listing.get('title') or ''} {listing.get('description') or ''}"
    frame_only = bool(FRAME_ONLY.search(text))
    complete = [b for b in builds if not is_frameset(b)]
    choice = {"all": builds, "state": "named", "used": chosen, "frame_only": frame_only}
    if by_hand or frame_only or len(complete) < 2:
        return choice
    said = claims.get("groupset")
    if said and any((detect_groupset(groupset_text(b)) or {}).get("key") == said["key"] for b in complete):
        return choice
    choice["state"] = "other" if said else "unknown"
    choice["used"] = complete[(len(complete) - 1) // 2]  # the middle of the complete builds by price
    return choice


def run_check(models, listing, today=None):
    """listing: dict with title, description, asking_price, rider_height, model_id (optional override), and
    overrides (what an admin set by hand, see OVERRIDE_KEYS; optional)."""
    overrides = listing.get("overrides") or {}
    claims = read_claims(listing["title"], listing.get("description"))
    if claims["year"] is None and claims.get("age_years"):
        # Check 133's "2j oud": the year the ad was placed (else the day of the check) minus the age it gives.
        placed = str(listing.get("posted_at") or "")[:4]
        base = int(placed) if placed.isdigit() else (today or date.today()).year
        claims = dict(claims, year=base - int(claims["age_years"] + 0.5), year_from="age")  # 2.5 years: 3
    receipt = photo_receipt(listing.get("photo_groupset"))
    if receipt and claims["year"] is None and (receipt["model_year"] or receipt["year"]):
        # The ad gives no year, the receipt in its photos does: its model year, else the year it was bought.
        claims = dict(claims, year=receipt["model_year"] or receipt["year"], year_is_purchase=not receipt["model_year"],
                      year_from="receipt")
    # The year the ad itself gives (its text, an age it states, a receipt in its photos), before any year an admin
    # set by hand: the report's year tiles show only this one (check 218: no year in the ad, so no year there).
    ad_year = claims["year"]
    claims = apply_overrides(claims, overrides)
    ranked = match_models(models, listing["title"], listing.get("description") or "", claims)
    chosen = None
    if overrides.get("model"):  # set by an admin: wins over a visitor's pick and over the matching
        chosen = next((m for m in models if m["slug"] == overrides["model"]), None)
    if chosen is None and listing.get("model_id"):
        chosen = next((m for m in models if m["id"] == listing["model_id"]), None)
    if chosen is None and ranked:
        chosen = ranked[0][1]
    builds = build_choice(chosen, models, claims, listing, by_hand=bool(listing.get("model_id") or overrides.get("model")))
    if builds and builds["state"] != "named":
        chosen = builds["used"]
    # Picking our own suggestion again brings back our confidence; another model is the visitor's call.
    chosen_by_you = bool(chosen and ranked and (listing.get("model_id") or overrides.get("model"))
                         and chosen["id"] != ranked[0][1]["id"])
    # The builds of one model are one candidate for how sure we are: their scores differ only by the groupset.
    one_each = list({(m["brand"], split_build(m, frames=True)[0]): (sc, m) for sc, m in reversed(ranked)}.values())[::-1]
    level = confidence(one_each) if not chosen_by_you else None
    report = {"claims": claims, "ad_year": ad_year, "receipt": receipt, "candidates": [m for _, m in ranked[:8]],
              # The groupset the ad names, else the one its photos show, for the ad's own tiles.
              "ad_groupset": ad_groupset(claims, listing.get("photo_groupset")),
              "confidence": Msg(level) if level else None, "chosen_by_you": chosen_by_you, "model": chosen,
              # Which of OVERRIDE_KEYS an admin set by hand, for the edit mode's locks.
              "locked": sorted(k for k in OVERRIDE_KEYS if overrides.get(k)), "builds": builds,
              # A colour set by hand that isn't one of the model's colourways: shown, but it doesn't date the bike.
              "colour_typed": overrides.get("colour") or None}
    if chosen is None:
        return report
    if not chosen_by_you:
        report["name_check"] = name_check(chosen, models, listing["title"], listing.get("description"))
        # The ad names another version or a model word ours hasn't: the closest bike we have, not the ad's.
        if report["name_check"] and (report["name_check"]["conflicts"] or report["name_check"]["extra"]):
            report["confidence"] = Msg("low")
            report["not_exact"] = True
    # The candidates with how well the ad's words fit each, best fit first; our pick is marked in the list.
    rates = [(match_rate(m, models, listing["title"], listing.get("description")), score, m) for score, m in ranked[:8]]
    rates.sort(key=lambda r: (-r[0]["pct"], -r[1]))
    report["matches"] = [dict(rate, model=m) for rate, _, m in rates]
    report["match"] = next((r for r in report["matches"] if r["model"]["id"] == chosen["id"]), None)
    if report["confidence"] and report["match"]:
        report["confidence"] = Msg(match_confidence(report["match"]["pct"],
                                                    [r["pct"] for r in report["matches"] if r is not report["match"]
                                                     and not same_model(r["model"], chosen)],
                                                    report.get("not_exact")))
    # Show the catalogue bike in the colour of the ad's bike, in every photo of the report.
    # A colourway an admin set by hand wins over what the ad names and its photos show (a name the model
    # doesn't have, after the model was changed, counts as not set).
    set_colour = overrides.get("colour") if overrides.get("colour") in colour_choices(chosen) else None
    report["colour_set"] = set_colour
    if set_colour:
        report["colour_typed"] = None
    said = colour_match.fits(chosen, listing["title"], listing.get("description") or "")
    # The colourway the ad's own words name, for the ad's facts; None when they name none or several fit.
    report["ad_colour"] = said[0]["name"] if len(said) == 1 else None
    fitting = [] if set_colour else said
    report["colourway"] = fitting[0] if len(fitting) == 1 else None
    report["colour_from_photos"] = False
    if set_colour:
        report["colourway"] = next((w for w in chosen.get("colorways") or [] if w["name"] == set_colour), None)
    elif not report["colourway"] and (name := colour_match.by_photos(
            [(w["name"], w.get("image")) for w in fitting or chosen.get("colorways") or []], listing.get("photo_paths"))):
        # The ad doesn't name its colour, or names one several colourways have: the colourway its photos show.
        report["colourway"] = next(w for w in chosen["colorways"] if w["name"] == name)
        report["colour_from_photos"] = not fitting
    if report["colourway"] and report["colourway"].get("image"):
        report["model"] = dict(chosen, image=report["colourway"]["image"])
    elif len(fitting) > 1 and (image := next((w["image"] for w in fitting if w.get("image")), None)):
        # Several colourways in the colour the ad names ("zwart": Gloss Carbon and Raw Carbon): a photo in that
        # colour rather than the catalogue's first one, without naming which of them it is.
        report["model"] = dict(chosen, image=image)
    report["age"] = check_age(chosen, claims, today)
    # The colour dates the bike: the one set by hand, else the one read from the ad's photos.
    seen = set_colour or photo_colour(chosen, listing)
    report["year_estimate"] = estimate_year(chosen, models, claims,
                                            f"{listing['title']}\n{listing.get('description') or ''}", seen,
                                            listing.get("photo_groupset"))
    # The photo of the model year the ad's bike is, rather than of today's model, when we have one.
    found = year_photo(chosen, claims, report["year_estimate"], f"{listing['title']}\n{listing.get('description') or ''}", seen,
                       listing.get("photo_paths"))
    # One model year for the price and the spec comparison, so they can't disagree.
    report["year"] = resolve_year(chosen, claims, report["age"], report["year_estimate"], today, found)
    report["year"]["note"] = year_note(report["year"], claims)
    found = photo_of_year(chosen, found, report["year"]["year"], listing)
    if found and set_colour and found[2] != set_colour:
        # The year's photo in the colourway set by hand; a year without it: today's photo of that colourway.
        own = colour_images(chosen, found[0])
        found = ((found[0], own[set_colour], set_colour) if set_colour in own
                 else None if report["colourway"] and report["colourway"].get("image") else (found[0], found[1], None))
    if found and found[2] is None and not set_colour:
        # The ad doesn't name its colour and that year came in several: the colourway its photos show.
        own = ((chosen.get("year_specs") or {}).get("years") or {}).get(str(found[0]), {}).get("colour_images") or {}
        # Among the colourways in the colour the ad names, when it names one several have.
        said = [n for n in own if n in year_colour_fits(own, listing["title"], listing.get("description") or "")]
        name = colour_match.by_photos([(n, own[n]) for n in said or own], listing.get("photo_paths"))
        report["colour_from_photos"] = bool(name)
        if name:
            found = (found[0], own[name], name)
    if found:
        # "stand_in": the report's year has no catalogue photo, this is the closest year's.
        report["photo_year"] = {"year": found[0], "colour": found[2]}
        if found[0] != report["year"]["year"]:
            report["photo_year"]["stand_in"] = report["year"]["year"]
        report["colourway"] = None
        report["model"] = dict(chosen, image=found[1], year_photo=True)
    report["age_tab"] = age_summary(report["age"], report["year_estimate"], report["year"])
    if claims.get("year_from") == "admin":
        # We looked up the year ourselves: that leads the tab, whatever the ad's clues said.
        report["age_tab"] = {"status": OK, "headline": Msg("Model year {year}", year=claims["year"]),
                             "tab_headline": str(claims["year"]), "detail": Msg("We checked this year by hand.")}
    report["age_tab"] = flag_year_mismatch(report["age_tab"], ad_year, report["year"])
    report["year_mismatch"] = report["age_tab"].get("mismatch", False)
    if report["year"]["how"] == "older" and report["match"] and (report["match"].get("shifting") or {}).get("same") is False:
        # A generation older than any we know may well shift otherwise than today's: that's no mismatch.
        report["match"] = dict(report["match"], shifting=None)
    report["material_alert"] = impossible_material(chosen, claims,
                                                   f"{listing['title']}\n{listing.get('description') or ''}")
    # The spec comparison uses the resolved year's sheet, else the sheet year the estimate allows closest to it.
    # A bike older than any generation we know has no sheet to compare with: not the oldest one we have.
    no_sheet = report["year"]["how"] == "older"
    # The report's year has a sheet: that one, whatever the estimate says, so the specs go by the same year as
    # the photo, the age and the value.
    own_sheet = report["year"]["how"] != "catalogue" and report["year"]["year"] in year_sheets(chosen)
    year = None if no_sheet else comparison_year(
        chosen, dict(claims, year=report["year"]["year"]) if report["year"]["how"] != "catalogue" else claims,
        # The year of the colourway the ad shows, when that's what the report goes by: its sheet, not the estimate's.
        {"first": report["year"]["year"], "last": report["year"]["year"]} if report["year"]["how"] == "photo" or own_sheet
        else report["year_estimate"])
    report["spec_year"] = None if no_sheet else year or scrape_year(chosen)
    # The report's year has no spec sheet: the closest one stands in, and the report says so.
    report["spec_stand_in"] = (report["year"]["year"] if report["spec_year"] and report["spec_year"] != report["year"]["year"]
                               and report["year"]["how"] != "catalogue" else None)
    report["specs"] = check_specs(year_model(chosen, year), claims, report["material_alert"],
                                  listing.get("photo_groupset"), report["year"]["year"], no_sheet, today)
    report["size"] = check_size(chosen, claims, listing.get("rider_height"))
    report["value"] = check_value(chosen, claims, listing.get("asking_price"), report["specs"], report["age"], today,
                                  report["year_estimate"], report["year"])
    report["questions"] = seller_questions(chosen, claims, report["age"], report["specs"], report["size"],
                                           report["material_alert"])
    report["facts"] = head_facts(chosen, dict(claims, year=ad_year), report["value"])
    return report


def pre_2018_year(report):
    """The bike's model year when the report says it's from before FIRST_YEAR, else None: we have no data for those
    years, so such a check isn't kept. It goes by the year the report goes by (resolve_year, where a year the ad
    states wins), or by the ad's own year when no model matched. A year the report only guesses (the middle of the
    years the ad's details or the generation allow) counts only when all of those years are that old. A purchase year
    counts when even a bike bought new that year ("gekocht in 2016") was at most the next year's model: the report
    can't place such a bike in a generation older than our catalogue, so it moves it up to the generation's first year."""
    claims = report.get("claims") or {}
    claimed = claims.get("year")
    year = report.get("year") if report.get("model") else None
    purchase = claims.get("year_is_purchase") or (year or {}).get("how") == "purchase"
    if claimed and purchase:
        # Only the purchase year counts, however the report places the bike ("older" than the generations we know
        # when they start later than it was bought): bought in 2017, it may be a 2018 model.
        return claimed if claimed + 1 < FIRST_YEAR else None
    if not year:
        return claimed if claimed and claimed < FIRST_YEAR and not purchase else None
    if not year.get("year") or year["year"] >= FIRST_YEAR:
        return None
    if year.get("how") in ("ad", "older", "purchase", "photo") or (year.get("last") or year["year"]) < FIRST_YEAR:
        return year["year"]
    return None


ELECTRONIC_NAME = {"Shimano": "Di2", "SRAM": "AXS", "Campagnolo": "EPS"}


def groupset_name(group):
    """"Shimano Ultegra Di2": a groupset as detect_groupset gives it, by name, with its electronic name when it is."""
    extra = ELECTRONIC_NAME.get(group["name"].split()[0]) if group.get("electronic") else None
    return f"{group['name']} {extra}" if extra else group["name"]


def ad_groupset(claims, photo_read):
    """{"label", "from_photos"}: the groupset the ad's words name, else the one a read of its photos shows, or None
    when neither does."""
    if claims.get("groupset"):
        return {"label": claims["groupset"]["label"], "from_photos": False}
    seen = photo_group(photo_read)
    return {"label": groupset_name(seen), "from_photos": True} if seen else None


def head_facts(model, claims, value):
    """The few facts for the report's heading: [(label, value)] for the year (claims["year"]: the ad's own, never one
    set by hand), size and groupset the ad gives,
    and the model's new price in the year it's valued as, which is our catalogue's, never the seller's."""
    facts = []
    if claims["year"]:
        facts.append((Msg("Year"), str(claims["year"])))
    if claims["size"]:
        facts.append((Msg("Size"), str(claims["size"])))
    group = claims["groupset"]
    if group:
        facts.append((Msg("Groupset"), groupset_name(group)))
    year = value.get("model_year")
    price = new_price(model, year)
    if price:
        facts.append((Msg("New in {year}", year=year), eur(price)))
    return facts


# The facts of an ad set side by side with the other ads for its model on the check page.
AD_FACTS = ("year", "groupset", "wheels", "price")


def ad_facts(report, asking_price):
    """{"year", "year_stated", "groupset", "wheels", "price"} of a check report: the model year the report goes
    by (stated when the ad itself says it), the groupset and wheels the ad names or its photos show (None when it
    says nothing), and the asking price."""
    rows = {row["key"]: row for row in (report.get("specs") or {}).get("rows") or []}

    def part(key):
        shown = (rows.get(key) or {}).get("listing")
        return None if shown is None or getattr(shown, "text", None) == "Not stated" else shown

    year = report.get("year") or {}
    # A year set by hand isn't one the ad states (check 218): only the ad's own year counts as stated.
    stated = report["ad_year"] if "ad_year" in report else (report.get("claims") or {}).get("year")
    return {"year": year.get("year"), "year_stated": bool(stated) and year.get("how") in ("ad", "older"),
            "groupset": part("groupset"), "wheels": part("wheels"), "price": asking_price}


def _same_part(a, b):
    def plain(v):
        # "Giant SLR 1 wielset" and "Giant SLR 1 wielen" are the same wheels.
        v = re.sub(r"\b(wiel(en|set)?|wheel(s|set)?|groep(set)?|groupset)\b", " ", str(v).casefold())
        return re.sub(r"[\s*]+", " ", v).strip()
    a, b = plain(a), plain(b)
    # "Aeolus Pro 51" is the "Bontrager Aeolus Pro 51" another ad names in full.
    return a == b or bool(a and b) and (re.search(rf"(^| ){re.escape(a)}$", b) or re.search(rf"(^| ){re.escape(b)}$", a))


def fact_differences(own, other):
    """The facts in which another ad differs from this one, by key: only where both are known. For the price,
    how much more (+) or less (−) the other ad asks."""
    diff = {}
    if own["year"] and other["year"] and own["year"] != other["year"]:
        diff["year"] = other["year"] - own["year"]
    for key in ("groupset", "wheels"):
        if own[key] and other[key] and not _same_part(own[key], other[key]):
            diff[key] = True
    if own["price"] and other["price"] and own["price"] != other["price"]:
        diff["price"] = other["price"] - own["price"]
    return diff
