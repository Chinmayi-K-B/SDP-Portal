import re

# USN format: 01FE + YY + BRANCH + NNN, e.g. 01FE23BCS064. This checks the SHAPE only; whether a student
# record exists for a USN is decided by the registration endpoint, and eligibility by the rule engine.
USN_PATTERN = r"01FE[0-9]{2}(?:BCS|BEE|BEC|BEV|BCI|BME)[0-9]{3}"
USN_RE = re.compile(rf"\b{USN_PATTERN}\b", re.IGNORECASE)
# Characters trimmed from the ends: ASCII whitespace plus NBSP and BOM (both common when a USN is pasted).
# Spelled out because str.strip() and JavaScript's trim() disagree on a few exotic characters.
_PADDING = " \t\n\r\f\v\u00a0\ufeff"


def normalize_usn(value: str) -> str:
    """Trim and upper-case. Non-ASCII input is left as typed (never upper-cased): str.upper() would
    otherwise fold look-alike letters such as 'ı' or 'ſ' into I / S and let them pass as a valid USN.
    Kept identical to normalizeUsn() in frontend/lib/usn.js."""
    stripped = value.strip(_PADDING)
    return stripped.upper() if stripped.isascii() else stripped


def is_valid_usn(value: str) -> bool:
    return re.fullmatch(USN_PATTERN, normalize_usn(value)) is not None
