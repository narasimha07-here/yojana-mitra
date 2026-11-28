"""Facts supplied by the caller and deterministic checks for reviewed rules.

The language model extracts facts from speech. This module validates them (clean_facts) and answers
the rule questions that have an unambiguous meaning (rule_answer), so ages and similar values are
never judged by the model.
"""
import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, Field, StrictBool


class CallerFacts(BaseModel):
    age: int | None = Field(default=None, ge=0, le=120, strict=True)
    gender: Literal["woman", "man"] | None = None
    farmer: StrictBool | None = None
    household_lpg: StrictBool | None = None  # True means the household HAS an LPG connection
    poor_household: StrictBool | None = None
    construction_registered: StrictBool | None = None
    accident_disability: StrictBool | None = None
    work: str | None = Field(default=None, max_length=70)


BOOLEAN_FACTS = (
    "farmer", "household_lpg", "poor_household", "construction_registered", "accident_disability",
)

# Only fields with an unambiguous meaning across the named, reviewed schemes.
FACT_RULES = {
    "pmuy": {"adult": "age", "woman": "gender", "no_lpg": "household_lpg", "poor_household": "poor_household"},
    "pmjjby": {"entry_age": "age"},
    "pmsby": {"entry_age": "age"},
    "farmer-insurance": {"entry_age": "age", "resident_farmer": "farmer"},
    "daaa": {"registered": "construction_registered", "injury": "accident_disability"},
}

# Plain statements of each check. "True" for a check always means the statement holds.
RULE_TEXT = {
    ("pmuy", "adult"): "the applicant is an adult",
    ("pmuy", "woman"): "the applicant is a woman",
    ("pmuy", "no_lpg"): "the household has no LPG connection",
    ("pmuy", "poor_household"): "the applicant belongs to a poor household",
    ("pmuy", "beneficiary_route"): "the applicant meets a listed category or can submit the prescribed declaration",
    ("pmjjby", "entry_age"): "the applicant is aged 18 to 50 for new enrolment",
    ("pmjjby", "account"): "the applicant holds an individual account with a participating bank or post office",
    ("pmsby", "entry_age"): "the applicant meets the scheme's age rule",
    ("pmsby", "account"): "the applicant has an eligible account with a participating bank",
    ("pmsby", "consent"): "the applicant can consent to the premium auto-debit",
    ("farmer-insurance", "resident_farmer"): "the applicant is a farmer living in Telangana",
    ("farmer-insurance", "entry_age"): "the farmer is aged 18 to 60",
    ("daaa", "registered"): "the worker is registered with the Telangana construction welfare board",
    ("daaa", "injury"): "the disability resulted from an accident",
}

SENSITIVE = re.compile(
    r"\b(?:aadhaar|aadhar|otp|password|bank account number|card pin|upi pin|pan number|"
    r"ifsc|bank details)\b|ఆధార్|ఓటీపీ|आधार|ओटीपी", re.IGNORECASE,
)


def normalise_digits(text: str) -> str:
    """Turn Telugu, Hindi, Tamil and other native digits into 0-9."""
    return "".join(str(unicodedata.decimal(char)) if char.isdecimal() else char for char in text)


def contains_sensitive(text: str) -> bool:
    """True when the caller seems to be reading out an identity, bank or login detail.

    Checked before any model sees the text. A long digit run (Aadhaar, phone, account number) is
    blocked on its own; a keyword such as "Aadhaar" or "OTP" is blocked when digits follow it.
    """
    text = normalise_digits(text)
    digits = re.sub(r"[\s-]", "", text)
    if re.search(r"\d{9,}", digits):
        return True
    return bool(SENSITIVE.search(text) and re.search(r"\d{4,}", digits))


def clean_facts(raw: object) -> dict:
    """Keep only well-typed facts from the model's output."""
    if not isinstance(raw, dict):
        return {}
    facts: dict = {}
    age = raw.get("age")
    if isinstance(age, str) and age.strip().isdigit():
        age = int(age.strip())
    if isinstance(age, float) and age.is_integer():
        age = int(age)
    if isinstance(age, int) and not isinstance(age, bool) and 0 <= age <= 120:
        facts["age"] = age
    gender = str(raw.get("gender") or "").strip().casefold()
    if gender in {"woman", "female"}:
        facts["gender"] = "woman"
    elif gender in {"man", "male"}:
        facts["gender"] = "man"
    for key in BOOLEAN_FACTS:
        value = raw.get(key)
        if isinstance(value, str) and value.strip().casefold() in {"true", "false"}:
            value = value.strip().casefold() == "true"
        if isinstance(value, bool):
            facts[key] = value
    work = raw.get("work")
    if isinstance(work, str) and work.strip():
        facts["work"] = work.strip()[:70]
    return facts


def rule_answer(slug: str, key: str, facts: CallerFacts, region: str | None) -> bool | None:
    field = FACT_RULES.get(slug, {}).get(key)
    if field is None:
        return None
    value = getattr(facts, field)
    if value is None:
        return None
    if field == "age":
        if slug == "pmuy":
            return value >= 18
        if slug == "pmjjby":
            return 18 <= value <= 50
        if slug == "farmer-insurance":
            return 18 <= value <= 60
        # Age at the boundary needs the published nearest-birthday rule.
        if value == 69 or value == 70:
            return None
        return 18 <= value < 69
    if field == "gender":
        return value == "woman"
    if field == "household_lpg":
        return not value
    if field == "farmer":
        if not value:
            return False
        if region not in (None, "*"):
            return region == "Telangana"
        return None
    return value