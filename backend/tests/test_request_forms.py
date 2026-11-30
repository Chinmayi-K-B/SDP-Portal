"""The 11 university forms: configuration, server-side validation (every rule), prefill from the record, the public
request-types description, and the fee engine with hand-calculated values."""
import json
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.config import settings
from app.core.request_types import REQUEST_TYPES, ordered_codes
from app.models import Application
from app.services import payments, request_forms
from app.services.request_forms import validate_form_data
from tests.conftest import PNG_BYTES, valid_details
from tests.test_eligibility import doc_type_id

CODES = ordered_codes()
TODAY = date(2026, 11, 9)
STUDENT = SimpleNamespace(full_name="Test Student", gender="Female", usn="01FE23BCS001", program="B.E Computer Science",
                          father_name="Dad Test", mother_name="Mum Test")
UNIVERSITY_ORDER = [
    "Migration Certificate", "Duplicate Provisional Degree Certificate (PDC)", "Name Correction in Original Grade Cards",
    "Name Correction in Original Degree Certificate", "Duplicate Grade Cards", "Duplicate Degree Certificate",
    "Course Work Completion Certificate (PhD)", "Duplicate Hall Ticket", "Transcript", "MPC Form", "Other Forms"]


def post(api, headers, db_session, code, *, details=None, categories=None, files=None, raw_form=None):
    """POST a submission built by hand (so tests control every part)."""
    spec = REQUEST_TYPES[code]
    categories = categories if categories is not None else [d["code"] for d in spec["documents"] if d["required"]]
    files = files if files is not None else [(f"{c}.png", PNG_BYTES, "image/png") for c in categories]
    data = {
        "document_type_id": str(doc_type_id(db_session, code)),
        "form_data": raw_form if raw_form is not None else json.dumps(valid_details(code, srn="01FE23BEV001") if details is None else details),
        "file_categories": categories,
    }
    return api.post("/api/applications", headers=headers, data=data, files=[("files", f) for f in files] or None)


def app_count(db_session, student):
    return db_session.scalar(select(func.count()).select_from(Application).where(Application.student_id == student.id))


def check(code, **patch):
    """validate_form_data on valid details with `patch` applied (None removes a key)."""
    d = {**valid_details(code, srn=STUDENT.usn), **patch}
    d = {k: v for k, v in d.items() if v is not None}
    return validate_form_data(code, d, student=STUDENT, today=TODAY)


def problems(code, **patch) -> str:
    with pytest.raises(HTTPException) as e:
        check(code, **patch)
    assert e.value.status_code == 400
    return e.value.detail


# ---------------------------------------------------------------- configuration
def test_config_is_consistent():
    request_forms.assert_config_consistent()
    assert len(REQUEST_TYPES) == 11


def test_every_type_has_a_fee_rule_instructions_and_honest_flags():
    for code, t in REQUEST_TYPES.items():
        assert t["fee"]["kind"] in payments.FEE_KINDS
        assert t["fields_verified"] is True and t["eligibility_verified"] is False  # no university eligibility rule is known
        assert isinstance(t["instructions"], list)
    verified_fees = [c for c, t in REQUEST_TYPES.items() if t["fee_verified"]]
    assert verified_fees == ["MIGRATION_CERTIFICATE", "TRANSCRIPT"]  # Migration (screenshots) and Transcript (stated pricing, Phase 1)


def test_legacy_fields_are_gone():
    names = {f["name"] for t in REQUEST_TYPES.values() for f in t["fields"]}
    assert not names & {"contact_phone", "final_result_declared", "all_requirements_completed", "year_of_passing"}
    slots = {d["code"] for t in REQUEST_TYPES.values() for d in t["documents"]}
    assert "id_proof" not in slots  # the university forms ask for no photo ID


def test_hall_ticket_has_no_upload_slot():
    assert REQUEST_TYPES["DUPLICATE_HALL_TICKET"]["documents"] == []


# ---------------------------------------------------------------- GET /api/request-types
def test_request_types_lists_all_eleven_in_the_universitys_order(api):
    body = api.get("/api/request-types").json()
    assert [t["name"] for t in body["request_types"]] == UNIVERSITY_ORDER
    assert [t["code"] for t in body["request_types"]] == CODES
    for t in body["request_types"]:
        assert {"instructions", "fee", "fee_verified", "eligibility_verified", "fields_verified", "fields", "documents"} <= set(t)
    assert body["download_note"]


def test_request_types_exposes_no_student_data(api, student_auth):
    text = api.get("/api/request-types").text
    student, _ = student_auth
    assert student.full_name not in text and student.usn not in text and "Test Father" not in text


def test_upload_limits_come_from_settings(api, monkeypatch):
    lim = api.get("/api/request-types").json()["upload_limits"]
    assert lim["max_files"] == settings.max_files_per_application and lim["max_file_mb"] == settings.max_upload_mb
    assert lim["max_zip_mb"] == settings.max_zip_upload_mb and "zip" in lim["allowed_extensions"]
    monkeypatch.setattr(settings, "max_files_per_application", 3)
    assert api.get("/api/request-types").json()["upload_limits"]["max_files"] == 3


# ---------------------------------------------------------------- validation: every type accepts its valid details
@pytest.mark.parametrize("code", CODES)
def test_valid_details_are_accepted_and_prefill_comes_from_the_record(code):
    cleaned = check(code)
    for f in REQUEST_TYPES[code]["fields"]:
        if f["type"] == "readonly":
            assert cleaned[f["name"]] == str(getattr(STUDENT, f["prefill"]))
        if f["type"] in ("amount", "info", "confirm"):
            assert f["name"] not in cleaned  # computed / display only / validation only: never stored from the client


@pytest.mark.parametrize("code", CODES)
def test_every_required_field_is_enforced(code):
    for f in REQUEST_TYPES[code]["fields"]:
        if f["type"] in ("readonly", "amount", "info") or not f.get("required"):
            continue
        assert f["label"] in problems(code, **{f["name"]: None}), f["name"]


# ---------------------------------------------------------------- prefill is server-sourced
def test_posted_prefilled_values_are_ignored_not_trusted():
    cleaned = check("MIGRATION_CERTIFICATE", student_name="Somebody Else", srn="01FE23BCS999", gender="X", program="Hacked", total_amount="1")
    assert cleaned["student_name"] == STUDENT.full_name and cleaned["srn"] == STUDENT.usn
    assert cleaned["gender"] == STUDENT.gender and cleaned["program"] == STUDENT.program
    assert "total_amount" not in cleaned


def test_missing_record_value_is_refused_with_a_clear_message():
    no_father = SimpleNamespace(**{**vars(STUDENT), "father_name": None})
    with pytest.raises(HTTPException) as e:
        validate_form_data("NAME_CORRECTION_DEGREE_CERTIFICATE", valid_details("NAME_CORRECTION_DEGREE_CERTIFICATE"), student=no_father, today=TODAY)
    assert "no father's name" in e.value.detail and "Examination Section" in e.value.detail


def test_over_http_a_tampered_name_and_srn_are_replaced_by_the_record(api, db_session, student_auth):
    student, headers = student_auth
    details = {**valid_details("MIGRATION_CERTIFICATE"), "student_name": "Mallory", "srn": "01FE23BCS999", "total_amount": "1.00"}
    r = post(api, headers, db_session, "MIGRATION_CERTIFICATE", details=details)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["form_data"]["student_name"] == student.full_name and body["form_data"]["srn"] == student.usn
    assert "total_amount" not in body["form_data"]
    assert body["fee_amount"] == "2000.00"  # a posted fee is ignored


# ---------------------------------------------------------------- validation rules
def test_unknown_fields_are_rejected():
    assert "Unexpected field 'is_admin'" in problems("MIGRATION_CERTIFICATE", is_admin=True)


def test_dates_must_be_real_and_not_in_the_future():
    assert "not a valid date" in problems("MIGRATION_CERTIFICATE", admission_date="31/02/2024")
    assert "cannot be in the future" in problems("MIGRATION_CERTIFICATE", admission_date="2026-11-10")
    assert check("MIGRATION_CERTIFICATE", admission_date="2026-11-09")["admission_date"] == "2026-11-09"  # today is fine


@pytest.mark.parametrize("typed,iso", [("30/05/2024", "2024-05-30"), ("30/05/24", "2024-05-30"), ("2024-05-30", "2024-05-30")])
def test_dates_are_accepted_in_the_universitys_formats_and_stored_as_iso(typed, iso):
    assert check("MIGRATION_CERTIFICATE", admission_date=typed)["admission_date"] == iso


def test_year_bounds():
    assert "between 1990 and 2026" in problems("DUPLICATE_DEGREE_CERTIFICATE", year_of_completion=1989)
    assert "between 1990 and 2026" in problems("DUPLICATE_DEGREE_CERTIFICATE", year_of_completion=2027)
    assert "must be a year" in problems("DUPLICATE_DEGREE_CERTIFICATE", year_of_completion="abc")
    assert check("DUPLICATE_DEGREE_CERTIFICATE", year_of_completion=1990)["year_of_completion"] == 1990
    assert check("DUPLICATE_DEGREE_CERTIFICATE", year_of_completion=2026)["year_of_completion"] == 2026


def test_month_year_rules():
    assert check("TRANSCRIPT", recent_exam={"month": 5, "year": 2026})["recent_exam"] == {"month": 5, "year": 2026}
    for bad in ({"month": 13, "year": 2024}, {"month": 0, "year": 2024}, {"month": 12, "year": 2026}, {"month": 5, "year": 1989}, {"month": 5}, "May 2024"):
        assert "Month & Year of recently appeared exam" in problems("TRANSCRIPT", recent_exam=bad)


def test_confirm_srn_must_match_and_is_not_stored():
    assert "Confirm USN does not match" in problems("TRANSCRIPT", confirm_srn="01FE23BCS002")
    assert "Confirm USN is required" in problems("TRANSCRIPT", confirm_srn=None)
    assert "confirm_srn" not in check("TRANSCRIPT", confirm_srn=" 01fe23bcs001 ")  # case-insensitive after trimming


def test_transcript_contact_fields():
    assert "not a valid phone number" in problems("TRANSCRIPT", mobile_number="12ab")
    assert "not a valid e-mail address" in problems("TRANSCRIPT", email="not-an-email")
    assert "not a valid e-mail address" in problems("TRANSCRIPT", email="a@b")
    assert "too long" in problems("TRANSCRIPT", email="a" * 250 + "@example.com")
    assert "between 1 and 10" in problems("TRANSCRIPT", number_of_copies=0)
    assert "between 1 and 10" in problems("TRANSCRIPT", number_of_copies=11)


def test_remarks_and_address_length_limits():
    assert "too long" in problems("MIGRATION_CERTIFICATE", remarks="x" * 1001)
    assert check("MIGRATION_CERTIFICATE", remarks="x" * 1000)
    assert "too long" in problems("MIGRATION_CERTIFICATE", institute_address="x" * 501)


@pytest.mark.parametrize("value", ["10.01", "-0.1", "8.555", "abc", "NaN", "Infinity"])
def test_cgpa_must_be_between_0_and_10_with_two_decimals(value):
    assert "Final CGPA must be a number between 0 and 10" in problems("PROVISIONAL_DEGREE_CERTIFICATE", final_cgpa=value)


def test_cgpa_boundaries_are_normalised():
    assert check("PROVISIONAL_DEGREE_CERTIFICATE", final_cgpa="10")["final_cgpa"] == "10.00"
    assert check("PROVISIONAL_DEGREE_CERTIFICATE", final_cgpa="0")["final_cgpa"] == "0.00"


# ---------------------------------------------------------------- name correction rules
def test_name_correction_needs_at_least_one_change():
    assert "at least one correction" in problems("NAME_CORRECTION_DEGREE_CERTIFICATE", corrected_name=None)


@pytest.mark.parametrize("field,current", [("corrected_name", "Test Student"), ("corrected_father_name", "Dad Test"), ("corrected_mother_name", "Mum Test")])
def test_a_correction_equal_to_the_current_value_is_rejected_case_insensitively(field, current):
    assert "same as the name on record" in problems("NAME_CORRECTION_DEGREE_CERTIFICATE", **{field: current.upper()})


def test_name_correction_accepts_changing_only_a_parent_name():
    cleaned = check("NAME_CORRECTION_GRADE_CARD", corrected_name=None, corrected_father_name="New Father")
    assert cleaned["corrected_father_name"] == "New Father" and "corrected_name" not in cleaned


# ---------------------------------------------------------------- tables
def rows(code="DUPLICATE_GRADE_CARD", **row_patch):
    return [{**r, **row_patch} for r in valid_details(code)["grade_cards"]]


def test_table_needs_a_selected_row():
    assert "select and fill in at least one row" in problems("DUPLICATE_GRADE_CARD", grade_cards=[])
    unselected = [{**r, "selected": False} for r in rows()]
    assert "select and fill in at least one row" in problems("DUPLICATE_GRADE_CARD", grade_cards=unselected)


def test_unselected_rows_are_dropped_and_only_selected_rows_are_stored():
    mixed = rows() + [{"selected": False, "semester": "7", "exam_date": "garbage", "sgpa": "x", "cgpa": "y"}]
    cleaned = check("DUPLICATE_GRADE_CARD", grade_cards=mixed)["grade_cards"]
    assert [r["semester"] for r in cleaned] == ["1", "2"] and all(r["selected"] is True for r in cleaned)


def test_half_filled_selected_row_is_rejected():
    bad = rows()
    bad[1] = {"selected": True, "semester": "3", "exam_date": "2024-05-30"}
    msg = problems("DUPLICATE_GRADE_CARD", grade_cards=bad)
    assert "row 2: SGPA is required" in msg and "row 2: CGPA is required" in msg


def test_selected_but_empty_row_is_rejected():
    assert "row 1 is selected but empty" in problems("DUPLICATE_GRADE_CARD", grade_cards=[{"selected": True}])


def test_duplicate_semester_is_rejected():
    assert "a semester appears more than once" in problems("DUPLICATE_GRADE_CARD", grade_cards=rows(semester="4"))


def test_too_many_rows_are_rejected_but_twenty_are_fine():
    def many(n):
        return [{"selected": True, "semester": str(i % 8 + 1), "exam_date": "2024-05-30", "sgpa": "8.00", "cgpa": "8.00"} for i in range(n)]
    assert "at most 20 rows" in problems("DUPLICATE_GRADE_CARD", grade_cards=many(21))
    blank = [{"selected": False} for _ in range(20)]
    assert "select and fill in at least one row" in problems("DUPLICATE_GRADE_CARD", grade_cards=blank)


def test_unknown_row_keys_and_bad_cell_values_are_rejected():
    assert "unexpected field 'role'" in problems("DUPLICATE_GRADE_CARD", grade_cards=rows(role="admin"))
    assert "SGPA must be a number between 0 and 10" in problems("DUPLICATE_GRADE_CARD", grade_cards=rows(sgpa="11"))
    assert "Semester: choose one of the listed options" in problems("DUPLICATE_GRADE_CARD", grade_cards=rows(semester="9"))
    assert "cannot be in the future" in problems("DUPLICATE_GRADE_CARD", grade_cards=rows(exam_date="2027-01-01"))
    assert "must be a list of rows" in problems("DUPLICATE_GRADE_CARD", grade_cards="nope")


def test_pdc_table_has_no_select_column_and_blank_rows_are_dropped():
    pdc = valid_details("PROVISIONAL_DEGREE_CERTIFICATE")["grade_cards"]
    cleaned = check("PROVISIONAL_DEGREE_CERTIFICATE", grade_cards=pdc + [{}, {"semester": "", "year": ""}])["grade_cards"]
    assert len(cleaned) == 2 and all("selected" not in r for r in cleaned)
    assert "enter at least one row" in problems("PROVISIONAL_DEGREE_CERTIFICATE", grade_cards=[{}])
    assert "row 2: CGPA is required" in problems("PROVISIONAL_DEGREE_CERTIFICATE", grade_cards=[pdc[0], {**pdc[1], "cgpa": ""}])


def test_phd_course_table():
    courses = valid_details("PHD_COURSEWORK_COMPLETION")["courses"]
    assert check("PHD_COURSEWORK_COMPLETION", courses=courses)["courses"][0]["course_code"] == "Test"
    assert "row 1: Grade is required" in problems("PHD_COURSEWORK_COMPLETION", courses=[{**courses[0], "grade": ""}])


# ---------------------------------------------------------------- MPC / Other amounts
@pytest.mark.parametrize("code", ["MPC_FORM", "OTHER_FORMS"])
@pytest.mark.parametrize("value", ["0", "-5", "100000.01", "abc", "12.345", "", None])
def test_entered_amount_out_of_range_is_rejected(code, value):
    assert "Total Amount to Pay" in problems(code, total_amount=value)


@pytest.mark.parametrize("code", ["MPC_FORM", "OTHER_FORMS"])
def test_entered_amount_boundaries(code):
    assert check(code, total_amount="100000")["total_amount"] == "100000.00"
    assert check(code, total_amount="0.01")["total_amount"] == "0.01"


# ---------------------------------------------------------------- over HTTP: slots, accept lists, atomicity
def test_all_eleven_types_submit_over_http(api, db_session, make_student, register):
    for n, code in enumerate(CODES):
        s = make_student(usn=f"01FE23BEV{900 + n}")
        headers = {"Authorization": "Bearer " + register(s.usn, f"s{n}@example.com").json()["access_token"]}
        r = post(api, headers, db_session, code, details=valid_details(code, srn=s.usn))
        assert r.status_code == 201, (code, r.text)
        assert r.json()["document_type"]["code"] == code and r.json()["fee_amount"] is not None


def test_missing_required_document_is_rejected_and_nothing_is_saved(api, db_session, student_auth):
    student, headers = student_auth
    r = post(api, headers, db_session, "DUPLICATE_GRADE_CARD", categories=["court_affidavit"])
    assert r.status_code == 400 and "Police Complaint" in r.json()["detail"]
    assert app_count(db_session, student) == 0


def test_hall_ticket_submits_with_no_files_and_rejects_any_file(api, db_session, student_auth):
    student, headers = student_auth
    assert post(api, headers, db_session, "DUPLICATE_HALL_TICKET", categories=[], files=[]).status_code == 201
    r = post(api, headers, db_session, "DUPLICATE_HALL_TICKET", categories=["anything"], files=[("a.png", PNG_BYTES, "image/png")])
    assert r.status_code == 400 and "not a document slot" in r.json()["detail"]


def test_slot_accept_list_is_enforced_for_the_mpc_pdf_slot(api, db_session, student_auth):
    from tests.test_zip_uploads import make_zip, pdf_with_text
    _, headers = student_auth
    z = make_zip({"a.pdf": pdf_with_text("Resolution")})
    r = post(api, headers, db_session, "MPC_FORM", details={"total_amount": "10", "remarks": "x"},
             files=[("bundle.zip", z, "application/zip")], categories=["resolution_letter"])
    assert r.status_code == 400 and "accepts only PDF, JPG, PNG" in r.json()["detail"]


def test_invalid_details_save_nothing(api, db_session, student_auth):
    student, headers = student_auth
    r = post(api, headers, db_session, "MIGRATION_CERTIFICATE", details={**valid_details("MIGRATION_CERTIFICATE"), "admission_date": "2999-01-01"})
    assert r.status_code == 400 and "admission" in r.json()["detail"].lower()
    assert app_count(db_session, student) == 0


@pytest.mark.parametrize("raw", [None, "", "not json", "[1,2]", "42"])
def test_malformed_form_data_is_rejected(api, db_session, student_auth, raw):
    _, headers = student_auth
    data = {"document_type_id": str(doc_type_id(db_session, "MIGRATION_CERTIFICATE")), "file_categories": ["supporting_documents"]}
    if raw is not None:
        data["form_data"] = raw
    r = api.post("/api/applications", headers=headers, data=data, files=[("files", ("a.png", PNG_BYTES, "image/png"))])
    assert r.status_code == 400


# ================================================================== FEE ENGINE (hand-calculated, today = 2026-11-09)
def fee(code, data, today=TODAY):
    return payments.compute_fee(code, data, today)


def test_flat_fees():
    assert fee("MIGRATION_CERTIFICATE", {}) == Decimal("2000.00")
    assert fee("PROVISIONAL_DEGREE_CERTIFICATE", {}) == Decimal("600.00")
    assert fee("DUPLICATE_HALL_TICKET", None) == Decimal("500.00")
    assert fee("NAME_CORRECTION_GRADE_CARD", {}) == Decimal("300.00")
    assert fee("PHD_COURSEWORK_COMPLETION", {}) == Decimal("500.00")


@pytest.mark.parametrize("year,expected", [(2026, "2000.00"), (2025, "2200.00"), (2020, "3200.00"), (1990, "9200.00"), (2030, "2000.00")])
@pytest.mark.parametrize("code", ["DUPLICATE_DEGREE_CERTIFICATE", "NAME_CORRECTION_DEGREE_CERTIFICATE"])
def test_base_plus_years(code, year, expected):
    """2000 + 200 x years, years = max(0, 2026 - year): the screenshot's 2026 -> 2000 case, a boundary, a very old year, a future year."""
    assert fee(code, {"year_of_completion": year}) == Decimal(expected)


def test_base_plus_years_without_a_year_is_none():
    assert fee("DUPLICATE_DEGREE_CERTIFICATE", {}) is None and fee("DUPLICATE_DEGREE_CERTIFICATE", {"year_of_completion": "x"}) is None


def test_per_selected_row():
    def row(date_, selected=True):
        return {"selected": selected, "exam_date": date_}
    f = lambda rows: fee("DUPLICATE_GRADE_CARD", {"grade_cards": rows})  # noqa: E731
    assert f([]) == Decimal("0.00")  # the screenshot: nothing selected -> 0.00
    assert f([row("2025-05-30", False)]) == Decimal("0.00")  # unselected rows do not count
    assert f([row("2026-05-30")]) == Decimal("300.00")  # same year: 0 years
    assert f([row("2025-05-30")]) == Decimal("400.00")  # 1 year
    assert f([row("2025-05-30"), row("2020-12-01"), row("2010-01-01", False)]) == Decimal("1300.00")  # 400 + (300+600)
    assert f([row("2030-01-01")]) == Decimal("300.00")  # never negative
    assert f([row("2025-05-30"), {"selected": True, "exam_date": "garbage"}]) == Decimal("400.00")  # unfinished rows add nothing


def test_transcript_copies_outside_the_allowed_range_have_no_price():
    assert fee("TRANSCRIPT", {"number_of_copies": 0}) is None and fee("TRANSCRIPT", {}) is None
    assert fee("TRANSCRIPT", {"number_of_copies": settings.max_transcript_copies + 1}) is None
    assert fee("TRANSCRIPT", {"number_of_copies": 1.5}) is None and fee("TRANSCRIPT", {"number_of_copies": True}) is None


@pytest.mark.parametrize("value,expected", [("1500", "1500.00"), ("0.01", "0.01"), ("100000", "100000.00"), (250.5, "250.50"),
                                            ("100000.01", None), ("0", None), ("-1", None), ("1.234", None), ("abc", None), (None, None)])
def test_entered_amount(value, expected):
    assert fee("MPC_FORM", {"total_amount": value}) == (Decimal(expected) if expected else None)


def test_fee_rounds_half_up_to_two_places():
    assert payments._money(Decimal("0.125")) == Decimal("0.13") and payments._money(Decimal("0.124")) == Decimal("0.12")


def test_fee_preview_endpoint_equals_the_server_fee(api, db_session, student_auth):
    student, headers = student_auth
    details = valid_details("DUPLICATE_DEGREE_CERTIFICATE")
    prev = api.post("/api/fee-preview", headers=headers, json={"code": "DUPLICATE_DEGREE_CERTIFICATE", "form_data": details})
    assert prev.status_code == 200 and prev.json()["fee_verified"] is False
    r = post(api, headers, db_session, "DUPLICATE_DEGREE_CERTIFICATE", details=details)
    assert r.json()["fee_amount"] == prev.json()["amount"]
    # 2000 + 200 x (this year - 2022): the preview and the stored snapshot agree with a hand calculation
    assert Decimal(prev.json()["amount"]) == Decimal(2000 + 200 * (request_forms.campus_today().year - 2022))


def test_fee_preview_is_null_until_the_inputs_exist_and_needs_login(api, student_auth):
    _, headers = student_auth
    assert api.post("/api/fee-preview", headers=headers, json={"code": "DUPLICATE_DEGREE_CERTIFICATE", "form_data": {}}).json()["amount"] is None
    assert api.post("/api/fee-preview", json={"code": "TRANSCRIPT", "form_data": {}}).status_code == 401
    assert api.post("/api/fee-preview", headers=headers, json={"code": "NOPE", "form_data": {}}).status_code == 404
