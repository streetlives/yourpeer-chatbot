"""Extra rules for English and Spanish, for details Presidio's own detectors miss.

Examples are street addresses, birth dates, Medicaid IDs, EBT cards and numbers that only
a nearby word gives away. Some overlap with Presidio on purpose, as a second check.
Each rule masks only its match, so cues such as "passport" stay readable.
"""

import regex

F = regex.IGNORECASE

# A cue word, then a short gap with no digits, then the number itself.
def _after(cues: str, value: str, gap: int = 25) -> str:
    return rf"(?<=\b(?:{cues})\b[^\d\n]{{0,{gap}}})(?<![\w-]){value}(?![\w-]*\w)"


# At least 6 digits, so "SNAP office in 10453" keeps its ZIP code.
_ID_VALUE = r"[a-z]{0,3}-?\d(?:[ -]?\d){5,18}[a-z]?"
_GOV_CUES = (
    r"passport|pasaporte|licen[sc]e|licencia|state id|idnyc|id number|id|identificaci[oó]n"
    r"|medicaid|medicare|snap|cin|case number|case|caso|benefits? number"
    r"|green card|residencia|alien number|a-number|uscis|visa|itin|tax id"
)
_MONEY_CUES = (
    r"account|acct|routing|cuenta|(?<!food )bank|banco|debit|credit|d[eé]bito|cr[eé]dito|card|tarjeta|ebt"
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
    r"|enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre)"
)
_YEAR = r"(?:19|20)\d{2}"
_BIRTH = r"born|birthday|birth|bday|b-day|dob|nac[ií]|nacido|nacida|nacimiento|cumplea[nñ]os"

_HOUSE = r"(?<![\w$.-])\d{1,5}(?:-\d{1,4})?[a-z]?\s+"
_DIR = r"(?:(?:north|south|east|west|[nsew])\.?\s+)?"
_NOT_STREET = (
    r"(?!(?:on|in|at|the|a|of|from|to|and|or|my|for|off|day|days|night|nights|week|weeks|month"
    r"|months|year|years|yrs?|min|mins|minutes?|hours?|hrs?|kids?|children|people|blocks?|miles?"
    r"|more|other|safe|beds?|meals?|am|pm|nd|st|rd|th)\b)"
)
_WORD = rf"{_NOT_STREET}[\p{{L}}'.]+\s+"
_SUFFIX = r"(?:street|st|avenue|ave|av|boulevard|blvd|road|rd|parkway|pkwy|terrace|ter|lane|ln)\b\.?"
_UNIT = r"(?:,?\s*(?:apt|apartment|unit|suite|ste|floor|fl|room|rm|#)\.?\s*#?\w+)?"

# "place", "court", "way" and "drive" are common words, so these need a capital letter.
_SOFT_STREET = r"(?-i:[A-Z][\w'.]+\s+(?:[A-Z][\w'.]+\s+)?(?:Place|Pl|Court|Ct|Way|Drive|Dr|Square|Sq|Plaza)\b\.?)"

_NAME_STOP = (
    r"(?!(?:and|but|i|im|i'm|y|e|o|pero|not|no|on|in|is|at|the|a|an|my|mi|de|from|need|needs|looking"
    r"|necesito|busco|soy|tengo|estoy|here|private|with|con|please|and|can|where|for|para)\b)"
)
_NAME_ANY = rf"{_NAME_STOP}[\p{{L}}'’-]{{2,}}(?:\s+{_NAME_STOP}[\p{{L}}'’-]{{2,}}){{0,2}}"
_NAME_CAP = r"(?-i:\p{Lu}[\p{L}'’-]+(?:\s+\p{Lu}[\p{L}'’-]+){0,2})"

# (label, pattern). Earlier rules win when two overlap.
RULES = [(label, regex.compile(p, F)) for label, p in [
    ("EMAIL", r"[\w.%+-]+@[\w-]+(?:\.[\w-]+)+"),
    ("SSN", r"(?<![\d-])\d{3}[- .]\d{2}[- .]\d{4}(?![\d-])"),
    ("SSN", _after(r"ssn|social|social security|seguro social|social number", r"\d(?:[ -]?\d){3,8}")),
    ("ACCOUNT", _after(_MONEY_CUES, r"\d(?:[ -]?\d){5,18}")),
    ("ID_NUMBER", _after(_GOV_CUES, _ID_VALUE)),
    ("ID_NUMBER", r"\bA[- ]?\d{8,9}\b"),
    ("ID_NUMBER", r"\b[A-Z]{2}\d{5}[A-Z]\b"),
    ("PHONE", r"(?<![\w+])\+\d(?:[ ().-]{0,2}\d){7,14}(?!\d)"),
    ("PHONE", r"(?<!\d)(?:1[ .-]?)?\(?\d{3}\)?[ .-]{0,2}\d{3}[ .-]?\d{4}(?!\d)"),
    ("PHONE", _after(r"call|text|phone|cell|number|tel|tel[eé]fono|celular|ll[aá]mame|n[uú]mero",
                     r"\d{3}[ .-]\d{4}")),
    ("ACCOUNT", r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])"),
    ("ID_NUMBER", r"(?<![\d-])\d{9}(?![\d-])"),
    ("URL", r"https?://[^\s<>\"']+|\bwww\.[^\s<>\"']+"),
    ("URL", r"(?<![@\w.])(?!yourpeer\.nyc)[\w-]+(?:\.[\w-]+)*\.(?:com|org|net|edu|gov|io|info|app|nyc)\b(?:/[^\s<>\"']*)?"),
    ("DOB", r"(?<![\d/-])\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})(?![\d/-])"),
    ("DOB", rf"(?<![\d-]){_YEAR}-\d{{1,2}}-\d{{1,2}}(?![\d-])"),
    ("DOB", rf"\b{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+{_YEAR}\b"),
    ("DOB", rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:de\s+|of\s+)?{_MONTH},?\s+(?:de\s+|del\s+)?{_YEAR}\b"),
    ("DOB", rf"(?<=\b(?:{_BIRTH})\b[^\d\n]{{0,20}})(?:\b{_MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?\b|\b\d{{1,2}}[/-]\d{{1,2}}\b"
            rf"|\b\d{{1,2}}\s+de\s+{_MONTH}\b)"),
    ("ADDRESS", rf"{_HOUSE}{_DIR}(?:{_WORD}){{1,3}}?{_SUFFIX}{_UNIT}"),
    ("ADDRESS", rf"{_HOUSE}{_DIR}\d{{1,3}}(?:st|nd|rd|th)?\s+(?:{_SUFFIX}|place|pl|drive|dr|court|ct){_UNIT}"),
    ("ADDRESS", rf"{_HOUSE}(?:broadway|bowery){_UNIT}"),
    ("ADDRESS", rf"{_HOUSE}{_SOFT_STREET}{_UNIT}"),
    ("ADDRESS", r"\bp\.?\s?o\.?\s?box\s+\d+"),
    # Trusted even when the name is also a place, such as Chelsea.
    ("STATED_NAME", rf"(?<=\b(?:my name is|my name's|my name|me llamo|mi nombre es)\s){_NAME_ANY}"),
    ("NAME", rf"(?<=\b(?:call me|this is|they call me|i am called|d[ií]ganme|soy)\s){_NAME_CAP}"),
    ("NAME", rf"(?<=\b(?:thanks|thank you|gracias|sincerely|regards),?\s){_NAME_CAP}(?=[.!\s]*$)"),
]]

# Rules that need a word such as "account" or "social" before the number.
CUED = [r for r in RULES if r[0] in ("SSN", "ACCOUNT", "ID_NUMBER") and "(?<=" in r[1].pattern]

# These describe who someone is. They match people to services, so they are never masked.
IDENTITY = regex.compile(
    r"\b(?:black|white|brown|african|african[- ]american|asian|latin[oaxe]s?|hispan[ia][cno]a?s?|chican[oa]"
    r"|dominican[oa]?s?|puerto rican|boricua|mexican[oa]?s?|haitian|jamaican|caribbean|garifuna"
    r"|native|native american|indigenous|ind[ií]gena|arab|muslim|jewish|chinese|korean|indian"
    r"|gay|lesbian|lesbiana|bi|bisexual|queer|straight|lgbtq?i?a?\+?|trans|transgender|transg[eé]nero"
    r"|trans (?:wo)?man|non[- ]?binary|no binari[oae]|enby|genderqueer|agender|intersex"
    r"|man|woman|male|female|boy|girl|hombre|mujer|afro[- ]?latin[oaxe])\b",
    F,
)
