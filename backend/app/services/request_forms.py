"""Server-side validation of a request's details and document slots against app/core/request_types.py.

Authoritative: the frontend validates the same rules for fast feedback, but nothing is trusted from it. In particular
PREFILLED values (name, USN, programme, parents) and the TOTAL AMOUNT TO PAY are never taken from the client: they are
filled from the student record / the fee engine on the server and any posted value is ignored.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException

from app.core.config import settings
from app.core.request_types import REQUEST_TYPES, TEXT_MAX_DEFAULT, get_request_type

_PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()\-]{6,18}[0-9]$")
_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
_YEAR_MIN = 1990
IST = timezone(timedelta(hours=5, minutes=30))  # campus time

# Types that are never stored from the client.
NOT_FROM_CLIENT = ("readonly", "amount", "info")


def campus_today() -> date:
    return datetime.now(IST).date()


def _bad(errors: list[str]) -> HTTPException:
    return HTTPException(400, " ".join(errors))


def parse_form_data(raw: str | None) -> dict:
    if raw is None or not raw.strip():
        raise HTTPException(400, "The request details are missing.")
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "The request details are not valid.")
    if not isinstance(data, dict):
        raise HTTPException(400, "The request details are not valid.")
    return data


# ---------------------------------------------------------------------------------------------- scalar parsers
def parse_date(v) -> date | None:
    """ISO (YYYY-MM-DD), DD/MM/YYYY or DD/MM/YY. None when it is not a real date."""
    if not isinstance(v, str):
        return None
    v = v.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y"):
        try:
            d = datetime.strptime(v, fmt).date()
        except ValueError:
            continue
        if d.year < 1900:
            return None
        return d
    return None


def parse_decimal(v, max_places: int = 2) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or -d.as_tuple().exponent > max_places:
        return None
    return d


def _check_scalar(f: dict, v, today: date):
    """Validate one non-empty value of a scalar field/column. Returns (cleaned value, error text or None)."""
    kind, label = f["type"], f["label"]
    if kind in ("text", "textarea", "tel", "email"):
        if not isinstance(v, str):
            return None, f"{label} must be text."
        v = v.strip()
        limit = f.get("max_length", 254 if kind == "email" else TEXT_MAX_DEFAULT)
        if len(v) > limit:
            return None, f"{label} is too long."
        if kind == "tel" and not _PHONE_RE.match(v):
            return None, f"{label} is not a valid phone number."
        if kind == "email" and not _EMAIL_RE.match(v):
            return None, f"{label} is not a valid e-mail address."
        return v, None
    if kind == "number":
        try:
            if isinstance(v, bool) or (isinstance(v, float) and v != int(v)):
                raise ValueError
            n = int(v)
        except (TypeError, ValueError):
            return None, f"{label} must be a whole number."
        if not (f["min"] <= n <= f["max"]):
            return None, f"{label} must be between {f['min']} and {f['max']}."
        return n, None
    if kind == "select":
        if v not in f["options"]:
            return None, f"{label}: choose one of the listed options."
        return v, None
    if kind == "decimal":
        d = parse_decimal(v)
        if d is None or not (Decimal(0) <= d <= Decimal(10)):
            return None, f"{label} must be a number between 0 and 10 with at most 2 decimals."
        return f"{d:.2f}", None
    if kind == "amount_input":
        d = parse_decimal(v)
        cap = Decimal(str(f.get("max", 100000)))
        if d is None or not (Decimal(0) < d <= cap):
            return None, f"{label} must be more than 0 and at most {cap:,.0f}, with at most 2 decimals."
        return f"{d:.2f}", None
    if kind == "year":
        try:
            if isinstance(v, bool):
                raise ValueError
            y = int(v)
        except (TypeError, ValueError):
            return None, f"{label} must be a year."
        if not (_YEAR_MIN <= y <= today.year):
            return None, f"{label} must be between {_YEAR_MIN} and {today.year}."
        return y, None
    if kind == "date":
        d = parse_date(v)
        if d is None:
            return None, f"{label} is not a valid date (use DD/MM/YYYY)."
        if d > today and not f.get("allow_future"):
            return None, f"{label} cannot be in the future."
        return d.isoformat(), None
    if kind == "month_year":
        if not isinstance(v, dict) or set(v) - {"month", "year"}:
            return None, f"{label}: choose a month and a year."
        try:
            if isinstance(v.get("month"), bool) or isinstance(v.get("year"), bool):
                raise ValueError
            m, y = int(v["month"]), int(v["year"])
        except (KeyError, TypeError, ValueError):
            return None, f"{label}: choose a month and a year."
        if not (1 <= m <= 12) or not (_YEAR_MIN <= y <= today.year) or (y, m) > (today.year, today.month):
            return None, f"{label} must be a month and year between {_YEAR_MIN} and now."
        return {"month": m, "year": y}, None
    if kind == "address":
        return _check_address(label, v)
    return None, f"{label}: unsupported field type."


_INDIA = {"india", "in", "bharat", "republic of india"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_PIN_RE = re.compile(r"^[1-9][0-9]{5}$")
_INTL_POSTAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 \-]{0,10}[A-Za-z0-9]$")
_INTL_PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()\-]{5,18}[0-9]$")
ADDRESS_KEYS = ("recipient_name", "line1", "line2", "city", "state", "postal_code", "country", "contact_number")


def is_india(country: str | None) -> bool:
    return bool(country) and country.strip().lower() in _INDIA


def _check_address(label: str, v) -> tuple[dict | None, str | None]:
    """Validate a postal address. Formats are NOT assumed to be the same everywhere: India gets a strict PIN code and mobile
    number check; any other country gets permissive, free-form postal-code and phone rules."""
    if not isinstance(v, dict):
        return None, f"{label}: enter the address."
    unknown = set(v) - set(ADDRESS_KEYS)
    if unknown:
        return None, f"{label}: unexpected field '{sorted(unknown)[0]}'."
    clean: dict = {}
    for k in ADDRESS_KEYS:
        raw = v.get(k)
        if raw is not None and not isinstance(raw, str):
            return None, f"{label}: {k.replace('_', ' ')} must be text."
        text = " ".join((raw or "").split())
        if _CONTROL.search(text):
            return None, f"{label}: {k.replace('_', ' ')} contains invalid characters."
        clean[k] = text
    errs: list[str] = []

    def need(key, name, lo, hi):
        if not clean[key]:
            errs.append(f"{name} is required.")
        elif not (lo <= len(clean[key]) <= hi):
            errs.append(f"{name} must be {lo}-{hi} characters.")

    need("recipient_name", "Recipient name", 2, 100)
    need("line1", "Address line 1", 3, 150)
    if len(clean["line2"]) > 150:
        errs.append("Address line 2 must be at most 150 characters.")
    need("city", "City", 2, 80)
    need("country", "Country", 2, 60)
    if clean["country"] and not re.fullmatch(r"[A-Za-z][A-Za-z .,'()\-]+", clean["country"]):
        errs.append("Country must be a country name.")
    india = is_india(clean["country"])
    if india:
        clean["country"] = "India"
        need("state", "State", 2, 80)
        if not _PIN_RE.fullmatch(clean["postal_code"].replace(" ", "")):
            errs.append("PIN code must be 6 digits (not starting with 0).")
        else:
            clean["postal_code"] = clean["postal_code"].replace(" ", "")
        digits = re.sub(r"[ \-()]", "", clean["contact_number"])
        digits = re.sub(r"^(\+91|0091|91|0)", "", digits) if len(re.sub(r"\D", "", digits)) > 10 else digits
        if not re.fullmatch(r"[6-9][0-9]{9}", digits):
            errs.append("Contact number must be a 10-digit Indian mobile number.")
        else:
            clean["contact_number"] = "+91" + digits
    else:
        if len(clean["state"]) > 80:
            errs.append("State/province must be at most 80 characters.")
        if clean["postal_code"] and not _INTL_POSTAL_RE.fullmatch(clean["postal_code"]):
            errs.append("Postal code may contain letters, digits, spaces and hyphens (2-12 characters).")
        if not clean["contact_number"]:
            errs.append("Contact number is required.")
        elif not _INTL_PHONE_RE.fullmatch(clean["contact_number"]) or len(re.sub(r"\D", "", clean["contact_number"])) < 7:
            errs.append("Contact number must be a valid phone number with country code (digits, spaces, - and ( ) allowed).")
    if errs:
        return None, f"{label}: " + " ".join(errs)
    return {k: val for k, val in clean.items() if val != "" or k in ("line2",)}, None


def _is_empty(v) -> bool:
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip() == ""
    if isinstance(v, dict):
        return all(_is_empty(x) for x in v.values())
    return False


# ---------------------------------------------------------------------------------------------------- tables
def _validate_table(f: dict, raw, today: date, errors: list[str]) -> list[dict] | None:
    label = f["label"]
    if raw is None or raw == "":
        raw = []
    if not isinstance(raw, list):
        errors.append(f"{label} must be a list of rows.")
        return None
    if len(raw) > f.get("max_rows", 20):
        errors.append(f"{label}: at most {f.get('max_rows', 20)} rows are allowed.")
        return None
    cols = {c["name"]: c for c in f["columns"]}
    select = f.get("row_select", False)
    kept: list[dict] = []
    problems: list[str] = []
    for i, row in enumerate(raw, start=1):
        if not isinstance(row, dict):
            problems.append(f"{label}, row {i} is not valid.")
            continue
        unknown = set(row) - set(cols) - {"selected"}
        if unknown:
            problems.append(f"{label}, row {i}: unexpected field '{sorted(unknown)[0]}'.")
            continue
        selected = row.get("selected") is True
        blank = all(_is_empty(row.get(c)) for c in cols)
        if select and not selected:
            continue  # only selected rows count; the rest are dropped
        if blank:
            if select:
                problems.append(f"{label}, row {i} is selected but empty.")
            continue
        out: dict = {"selected": True} if select else {}
        row_ok = True
        for c in f["columns"]:
            v = row.get(c["name"])
            if _is_empty(v):
                problems.append(f"{label}, row {i}: {c['label']} is required.")
                row_ok = False
                continue
            cleaned, err = _check_scalar(c, v.strip() if isinstance(v, str) else v, today)
            if err:
                problems.append(f"{label}, row {i}: {err}")
                row_ok = False
            else:
                out[c["name"]] = cleaned
        if row_ok:
            kept.append(out)
    errors.extend(problems)
    if "semester" in cols:
        sems = [r["semester"] for r in kept if "semester" in r]
        if len(sems) != len(set(sems)):
            errors.append(f"{label}: a semester appears more than once.")
    if not problems and len(kept) < f.get("min_rows", 0):
        errors.append(f"{label}: " + ("select and fill in at least one row." if select else "enter at least one row."))
    return kept


# ------------------------------------------------------------------------------------------------- prefill
PREFILL_COLUMNS = {"full_name", "gender", "usn", "program", "father_name", "mother_name"}


def prefill_values(spec: dict, student) -> tuple[dict, list[str]]:
    """The read-only values of a form from the student record (never from the client). Also the errors for missing ones."""
    out, errors = {}, []
    for f in spec["fields"]:
        if f["type"] != "readonly":
            continue
        value = getattr(student, f["prefill"], None) if student is not None else None
        if value is None or str(value).strip() == "":
            errors.append(f"Your student record has no {f.get('prefill_label', f['label'].lower())}; "
                          "contact the Examination Section.")
        else:
            out[f["name"]] = str(value).strip()
    return out, errors


def validate_form_data(code: str, data: dict, student=None, today: date | None = None) -> dict:
    """Return the cleaned details (known fields only, trimmed, normalised) or raise 400 listing every problem.

    With `student` given, read-only fields are filled from the record (a posted value is ignored). Without a student
    (configuration-level tests) they are simply left out.
    """
    spec = get_request_type(code)
    if spec is None:
        raise HTTPException(400, "This document type is not available for online requests.")
    today = today or campus_today()
    errors: list[str] = []
    cleaned: dict = {}
    known = {f["name"] for f in spec["fields"]}
    for name in data:
        if name not in known:
            errors.append(f"Unexpected field '{name}'.")

    if student is not None:
        values, missing = prefill_values(spec, student)
        errors.extend(missing)
        cleaned.update(values)  # server-sourced; whatever was posted for these names is ignored
    srn_value = lambda name: cleaned.get(name)  # noqa: E731

    def value_of(name):
        v = data.get(name)
        return v.strip() if isinstance(v, str) else v

    for f in spec["fields"]:
        name, label, kind = f["name"], f["label"], f["type"]
        if kind in NOT_FROM_CLIENT:
            continue
        v = value_of(name)
        required = f.get("required", False)
        cond = f.get("required_if")
        if cond and value_of(cond["field"]) == cond["equals"]:
            required = True

        if kind == "address":
            cond = f.get("required_if")
            if not cond or value_of(cond["field"]) != cond["equals"]:
                continue  # an address is only collected (and kept) for delivery by post; a stray one is dropped
        if kind == "table":
            rows = _validate_table(f, v, today, errors)
            if rows is not None:
                cleaned[name] = rows
            continue
        if kind == "confirm":
            target = f["must_equal"]
            if _is_empty(v):
                if required:
                    errors.append(f"{label} is required.")
            elif not isinstance(v, str) or v.strip().upper() != str(srn_value(target) or "").strip().upper():
                errors.append(f"{label} does not match.")
            continue  # validation only: never stored
        if _is_empty(v):
            if required:
                errors.append(f"{label} is required.")
            continue
        value, err = _check_scalar(f, v, today)
        if err:
            errors.append(err)
        else:
            cleaned[name] = value

    postal = spec.get("postal")
    if postal and "postal_address" in cleaned and cleaned.get(postal["destination_field"]):
        india_address = is_india(cleaned["postal_address"].get("country"))
        if cleaned[postal["destination_field"]] == "India" and not india_address:
            errors.append("The address country must be India for the delivery destination you chose.")
        if cleaned[postal["destination_field"]] == "Abroad" and india_address:
            errors.append("The address is in India, but the delivery destination chosen is Abroad.")
    for rule in spec.get("rules", []):
        if rule["kind"] == "at_least_one_change":
            filled = [(new, cur) for new, cur in rule["pairs"] if new in cleaned]
            if not filled:
                errors.append("Enter at least one correction: the name, the father's name or the mother's name.")
            for new, cur in filled:
                if str(cleaned[new]).strip().lower() == str(cleaned.get(cur, "")).strip().lower():
                    label = next(f["label"] for f in spec["fields"] if f["name"] == new)
                    errors.append(f"{label} is the same as the name on record.")
    if errors:
        raise _bad(errors)
    return cleaned


# ------------------------------------------------------------------------------------------------- uploads
def validate_document_slots(code: str, categories: list[str], file_count: int) -> list[str]:
    """Check the parallel `file_categories` list: one known slot per file, no repeats, all required slots filled."""
    spec = get_request_type(code)
    if spec is None:
        raise HTTPException(400, "This document type is not available for online requests.")
    if len(categories) != file_count:
        raise HTTPException(400, "Each uploaded file must be assigned to one of the listed document slots.")
    by_code = {d["code"]: d for d in spec["documents"]}
    errors: list[str] = []
    seen: set[str] = set()
    for c in categories:
        if c not in by_code:
            errors.append(f"'{c}' is not a document slot for this request.")
        elif c in seen:
            errors.append(f"'{by_code[c]['label']}' was attached more than once.")
        seen.add(c)
    for d in spec["documents"]:
        if d["required"] and d["code"] not in seen:
            errors.append(f"Required document missing: {d['label']}.")
    if errors:
        raise _bad(errors)
    return categories


def check_slot_accept(code: str, items) -> None:
    """Each file's type must be one the slot accepts (e.g. the MPC resolution letter is a PDF, not a ZIP)."""
    spec = get_request_type(code)
    by_code = {d["code"]: d for d in spec["documents"]}
    errors = []
    for item in items:
        slot = by_code.get(item.category)
        accept = set(slot["accept"]) if slot else set()
        ext = "jpg" if item.extension == "jpeg" else item.extension
        if slot and ext not in accept:
            errors.append(f"'{item.original_filename}': '{slot['label']}' accepts only {', '.join(x.upper() for x in slot['accept'])}.")
    if errors:
        raise _bad(errors)


def assert_config_consistent() -> None:
    """Every request type's configuration must be internally consistent (checked by a test)."""
    from app.services.payments import FEE_KINDS
    for code, spec in REQUEST_TYPES.items():
        if len(spec["documents"]) > settings.max_files_per_application:
            raise RuntimeError(f"{code}: more document slots than MAX_FILES_PER_APPLICATION")
        names = {f["name"] for f in spec["fields"]}
        if len(names) != len(spec["fields"]):
            raise RuntimeError(f"{code}: duplicate field names")
        for f in spec["fields"]:
            if f["type"] == "table" and not f.get("columns"):
                raise RuntimeError(f"{code}.{f['name']}: a table needs columns")
            if f["type"] == "confirm" and f.get("must_equal") not in names:
                raise RuntimeError(f"{code}.{f['name']}: must_equal target does not exist")
            if f["type"] == "readonly" and f.get("prefill") not in PREFILL_COLUMNS:
                raise RuntimeError(f"{code}.{f['name']}: unknown prefill column")
        fee = spec.get("fee")
        if not fee or fee.get("kind") not in FEE_KINDS:
            raise RuntimeError(f"{code}: missing or unknown fee rule")
        for key in ("field", "year_field"):
            if key in fee and fee[key] not in names:
                raise RuntimeError(f"{code}: fee refers to unknown field '{fee[key]}'")
        if "table" in fee and fee["table"] not in names:
            raise RuntimeError(f"{code}: fee refers to unknown table '{fee['table']}'")
        postal = spec.get("postal")
        if postal and (postal["mode_field"] not in names or postal["destination_field"] not in names
                       or set(postal["charges"]) != set(next(f for f in spec["fields"] if f["name"] == postal["destination_field"])["options"])):
            raise RuntimeError(f"{code}: postal rule does not match its fields")
        if "order" not in spec:
            raise RuntimeError(f"{code}: missing dropdown order")
