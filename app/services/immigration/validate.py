"""
Checks for the client intake questionnaire. The browser page applies the same rules while the client types
(see CHECKS_JS in the router); submit_intake applies them again on the server, which is the authority.

A check name on a field in immigration_rules.yaml selects the rule. Empty optional answers always pass.
"""
import difflib
import re
from datetime import date
from typing import Dict, Optional

COUNTRIES = """Afghanistan|Albania|Algeria|Andorra|Angola|Antigua and Barbuda|Argentina|Armenia|Australia|Austria|Azerbaijan|Bahamas|Bahrain|Bangladesh|Barbados|Belarus|Belgium|Belize|Benin|Bhutan|Bolivia|Bosnia and Herzegovina|Botswana|Brazil|Brunei|Bulgaria|Burkina Faso|Burundi|Cabo Verde|Cambodia|Cameroon|Canada|Central African Republic|Chad|Chile|China|Colombia|Comoros|Congo (Democratic Republic)|Congo (Republic)|Costa Rica|Cote d'Ivoire|Croatia|Cuba|Cyprus|Czech Republic|Denmark|Djibouti|Dominica|Dominican Republic|Ecuador|Egypt|El Salvador|Equatorial Guinea|Eritrea|Estonia|Eswatini|Ethiopia|Fiji|Finland|France|Gabon|Gambia|Georgia|Germany|Ghana|Greece|Grenada|Guatemala|Guinea|Guinea-Bissau|Guyana|Haiti|Honduras|Hong Kong|Hungary|Iceland|India|Indonesia|Iran|Iraq|Ireland|Israel|Italy|Jamaica|Japan|Jordan|Kazakhstan|Kenya|Kiribati|Kosovo|Kuwait|Kyrgyzstan|Laos|Latvia|Lebanon|Lesotho|Liberia|Libya|Liechtenstein|Lithuania|Luxembourg|Macau|Madagascar|Malawi|Malaysia|Maldives|Mali|Malta|Marshall Islands|Mauritania|Mauritius|Mexico|Micronesia|Moldova|Monaco|Mongolia|Montenegro|Morocco|Mozambique|Myanmar|Namibia|Nauru|Nepal|Netherlands|New Zealand|Nicaragua|Niger|Nigeria|North Korea|North Macedonia|Norway|Oman|Pakistan|Palau|Palestine|Panama|Papua New Guinea|Paraguay|Peru|Philippines|Poland|Portugal|Puerto Rico|Qatar|Romania|Russia|Rwanda|Saint Kitts and Nevis|Saint Lucia|Saint Vincent and the Grenadines|Samoa|San Marino|Sao Tome and Principe|Saudi Arabia|Senegal|Serbia|Seychelles|Sierra Leone|Singapore|Slovakia|Slovenia|Solomon Islands|Somalia|South Africa|South Korea|South Sudan|Spain|Sri Lanka|Sudan|Suriname|Sweden|Switzerland|Syria|Taiwan|Tajikistan|Tanzania|Thailand|Timor-Leste|Togo|Tonga|Trinidad and Tobago|Tunisia|Turkey|Turkmenistan|Tuvalu|Uganda|Ukraine|United Arab Emirates|United Kingdom|United States|Uruguay|Uzbekistan|Vanuatu|Vatican City|Venezuela|Vietnam|Yemen|Zambia|Zimbabwe""".split("|")

ALIASES = {"usa": "United States", "us": "United States", "u.s.": "United States", "u.s.a.": "United States",
           "united states of america": "United States", "america": "United States", "uk": "United Kingdom",
           "england": "United Kingdom", "britain": "United Kingdom", "great britain": "United Kingdom",
           "uae": "United Arab Emirates", "korea": "South Korea", "republic of korea": "South Korea",
           "burma": "Myanmar", "czechia": "Czech Republic", "ivory coast": "Cote d'Ivoire",
           "russian federation": "Russia", "viet nam": "Vietnam", "turkiye": "Turkey"}

# regex checks: name -> (pattern, message). Case-insensitive; the browser uses the same strings.
PATTERNS: Dict[str, tuple] = {
    "name":     (r"^[^\d_!@#$%^&*()+=<>?/\\|{}\[\]~`:;\"]{2,}$",
                 "Enter the name as it appears on your passport, using letters only."),
    "passport": (r"^[A-Z0-9]{6,12}$", "A passport number is 6 to 12 letters and numbers, with no spaces."),
    "phone":    (r"^\+?[0-9 ()\-.]{7,22}$", "Enter a phone number with at least 7 digits, for example +1 555 123 4567."),
    "email":    (r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$", "Enter an email address like name@example.com."),
    "a_number": (r"^A?-?\d{7,9}$", "An A-Number is 8 or 9 digits, sometimes starting with A. Leave it blank if you have none."),
    "i94":      (r"^[A-Z0-9]{11}$", "An I-94 number is 11 letters and numbers, with no spaces."),
}
NEED_DIGITS = {"phone": 7}

DATE_RULES = {
    "dob":       "Check the date of birth: it must be in the past and make you at least 16.",
    "past":      "This date must be today or in the past.",
    "future":    "This date must be in the future. If it has already passed, tell your legal team.",
    "sane":      "Check this date: the year looks wrong.",
}
MESSAGES = {"country": "Pick a country from the list.", "year": "Enter a four-digit year, for example 2016.",
            "money": "Enter the yearly salary as a number, for example 95000."}


def country_match(value: str) -> Optional[str]:
    v = (value or "").strip()
    low = v.lower()
    if low in ALIASES:
        return ALIASES[low]
    for c in COUNTRIES:
        if c.lower() == low:
            return c
    return None


def country_hint(value: str) -> Optional[str]:
    close = difflib.get_close_matches((value or "").strip().title(), COUNTRIES, n=1, cutoff=0.6)
    return close[0] if close else None


def _parse(v: str) -> Optional[date]:
    try:
        return date.fromisoformat(v.strip()[:10])
    except ValueError:
        return None


def check(name: str, value: str, today: Optional[date] = None) -> Optional[str]:
    """Return an error message, or None if the value passes (or is empty)."""
    value = (value or "").strip()
    if not value or not name:
        return None
    today = today or date.today()
    if name == "country":
        if country_match(value):
            return None
        s = country_hint(value)
        return f"“{value}” isn’t a country we recognise." + (f" Did you mean {s}?" if s else " Pick one from the list.")
    if name in PATTERNS:
        pat, msg = PATTERNS[name]
        v = value.upper() if name in ("passport", "i94", "a_number") else value
        if name in ("passport", "i94"):
            v = v.replace(" ", "")
        if not re.match(pat, v, re.I) or len(re.findall(r"\d", value)) < NEED_DIGITS.get(name, 0):
            return msg
        return None
    if name in DATE_RULES:
        d = _parse(value)
        if d is None or d.year < 1900 or d.year > today.year + 30:
            return DATE_RULES["sane"]
        if name == "dob" and (d >= today or (today - d).days < 16 * 365):
            return DATE_RULES["dob"]
        if name == "past" and d > today:
            return DATE_RULES["past"]
        if name == "future" and d < today:
            return DATE_RULES["future"]
        return None
    if name == "year":
        return None if value.isdigit() and 1950 <= int(value) <= today.year + 6 else MESSAGES["year"]
    if name == "money":
        try:
            return None if 1 <= float(value.replace(",", "")) <= 10_000_000 else MESSAGES["money"]
        except ValueError:
            return MESSAGES["money"]
    return None


def check_all(fields: Dict[str, Dict], answers: Dict[str, str]) -> Dict[str, str]:
    """{field key: message} for every answer that fails its field's check."""
    out = {}
    for k, f in fields.items():
        msg = check(f.get("check", ""), answers.get(k, ""))
        if msg:
            out[k] = msg
    return out
