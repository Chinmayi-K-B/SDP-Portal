"""USN format rules: 01FE + YY + BRANCH + NNN. Pure unit tests (no database).

The same vectors are in frontend/tests/usn.test.mjs so the two implementations cannot drift apart.
Format validity is NOT eligibility: a well-formed USN may still have no student record (see test_auth.py).
"""
import pytest

from app.core.usn import is_valid_usn, normalize_usn

VALID = [
    "01FE23BCS064", "01FE23BEE001", "01FE23BEC002", "01FE23BEV003", "01FE23BCI004", "01FE23BME005",
    "01FE00BCS000", "01FE99BME999",
]
# (input, normalised) for input that should be accepted after trimming / upper-casing
NORMALISED = [
    ("01fe23bcs064", "01FE23BCS064"), ("01Fe23Bcs064", "01FE23BCS064"),
    ("  01FE23BCS064  ", "01FE23BCS064"), ("\t01fe23bme005\n", "01FE23BME005"),
]
INVALID = [
    "", " ", "01FE23BCS06", "01FE23BCS0645", "01FE23BCS", "01FE2BCS064", "01FE233BCS64",
    "01FE23CSE064", "01FE23TST064", "01FE23BAA064", "01FE23BC064", "01FE23BCSS64", "01FE23BCS06A",
    "02FE23BCS064", "01FF23BCS064", "1FE23BCS064", "SIM23CSE001", "01FEXXBCS064",
    "01FE23BCS064 X", "01FE 23BCS064", "01FE-23BCS064", "01FE23BCS064\n01FE23BCS065",
    "01FE２３BCS064",          # full-width digits
    "01FE23BCſ064",           # 'ſ' would upper-case to S
    "01FE23BCı064",           # dotless 'ı' would upper-case to I
]


@pytest.mark.parametrize("usn", VALID)
def test_valid_usn(usn):
    assert is_valid_usn(usn)
    assert normalize_usn(usn) == usn


@pytest.mark.parametrize("raw,expected", NORMALISED)
def test_lowercase_and_padding_are_normalised(raw, expected):
    assert is_valid_usn(raw)
    assert normalize_usn(raw) == expected


@pytest.mark.parametrize("usn", INVALID)
def test_malformed_or_unsupported_usn_is_rejected(usn):
    assert not is_valid_usn(usn)
