"""Phase 5 - admin filtering, sorting, pagination and the Excel report, against the real database through the real API.

Rows are created directly (hand-chosen timestamps and statuses) so every expected result below is worked out by hand. Every student
made here has a USN starting with P5T, and every query adds usn=P5T, so rows that already exist in the database never matter.

Prerequisite: `alembic upgrade head` (migration b9d4f1a7c2e5 adds the audit table).
"""
import io
import itertools
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import func, select

from app.core.config import settings
from app.models import AdminAuditLog, Application, DocumentType, PostalTracking, Refund, Student, Transaction, User
from tests.test_admin import admin_h  # noqa: F401  (fixture)

IST = timezone(timedelta(hours=5, minutes=30))
SCOPE = "P5T"
LIST = "/api/admin/applications"
REPORT = "/api/admin/reports/applications"
PREVIEW = "/api/admin/reports/applications/preview"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def ist(y, m, d, h=0, mi=0, s=0):
    return datetime(y, m, d, h, mi, s, tzinfo=IST)


_refs = itertools.count(1)


def _ref():
    return f"SBX-P5T-{next(_refs)}-{uuid.uuid4().hex[:6].upper()}"


POST_IN = {"collection_mode": "By post", "delivery_destination": "India"}
POST_OUT = {"collection_mode": "By post", "delivery_destination": "Abroad"}
HAND = {"collection_mode": "By hand"}

# key: (student number, student name, type, status, submitted (IST), form, eligibility outcome, [payment attempts], refund, tracking, fee)
SPEC = {
    "a1": (1, "P5T Anita Rao", "TRANSCRIPT", "DOCUMENT_GENERATED", ist(2026, 11, 2, 10), {**POST_IN, "number_of_copies": 2}, "ELIGIBLE",
           [("FAILED", "1400"), ("SUCCESS", "1400")], None, ("DELIVERED", "India Post", "EE1", date(2026, 11, 3)), "1400.00"),
    "b": (2, "P5T Bala Kumar", "TRANSCRIPT", "REJECTED", ist(2026, 11, 5, 12), {**POST_OUT, "number_of_copies": 1}, "ELIGIBLE",
          [("SUCCESS", "5300")], ("REFUND_PENDING", "5300"), None, "5300.00"),
    "c": (3, "P5T Chitra Nair", "MIGRATION_CERTIFICATE", "ADDITIONAL_DOCUMENTS_REQUIRED", ist(2026, 11, 12, 23, 59, 59), HAND, "ELIGIBLE",
          [("SUCCESS", "500")], None, None, "500.00"),
    "d": (4, "P5T Dev Patel", "DUPLICATE_GRADE_CARD", "UNDER_REVIEW", ist(2026, 11, 13, 0, 0, 0), HAND, "ELIGIBLE",
          [("SUCCESS", "150")], None, None, "150.00"),
    "e": (5, "P5T Esha Iyer", "PROVISIONAL_DEGREE_CERTIFICATE", "NOT_ELIGIBLE", ist(2026, 10, 31, 23, 59, 59), HAND, "INELIGIBLE",
          [("PENDING", "300")], None, None, "300.00"),
    "f": (6, "P5T Abc Student", "TRANSCRIPT", "SUBMITTED", ist(2026, 11, 20, 9), {**POST_IN, "number_of_copies": 3}, None, [], None, None, "2300.00"),
    "g": (7, "P5T A_c Student", "MIGRATION_CERTIFICATE", "VERIFIED", ist(2026, 11, 15, 9), POST_IN, "ELIGIBLE",
          [("SUCCESS", "600")], None, None, "600.00"),
    "a2": (1, "P5T Anita Rao", "TRANSCRIPT", "MANUAL_REVIEW", ist(2026, 12, 1, 9), {**POST_OUT, "number_of_copies": 2}, "MANUAL_REVIEW", [], None, None, "5800.00"),
    "h": (8, "P5T Hari Om", "TRANSCRIPT", "REJECTED", ist(2026, 11, 25, 9), {**POST_IN, "number_of_copies": 1}, "ELIGIBLE",
          [("SUCCESS", "900")], ("REFUND_FAILED", "900"), None, "900.00"),
    "i": (9, "P5T Isha Rao", "DUPLICATE_GRADE_CARD", "ELIGIBLE", ist(2026, 11, 8, 9), HAND, "ELIGIBLE",
          [("FAILED", "150"), ("PENDING", "150")], None, None, "150.00"),
    "k": (11, "P5T Kiran", "MIGRATION_CERTIFICATE", "SUBMITTED", ist(2025, 12, 31, 23, 59, 59), HAND, None, [("FAILED", "100")], None, None, None),
    "l": (12, "P5T Lata", "MIGRATION_CERTIFICATE", "SUBMITTED", ist(2026, 1, 1, 0, 0, 0), HAND, None, [], None, None, None),
    "m": (13, "P5T Mohan", "DUPLICATE_GRADE_CARD", "REJECTED", ist(2026, 11, 18, 9), HAND, "ELIGIBLE", [("SUCCESS", "150")], ("REFUNDED", "150"), None, "150.00"),
    "n": (14, "P5T Neha", "PROVISIONAL_DEGREE_CERTIFICATE", "REJECTED", ist(2026, 11, 19, 9), HAND, "ELIGIBLE",
          [("SUCCESS", "300")], ("REFUND_INITIATED", "300"), None, "300.00"),
    "o": (15, "P5T Om Prakash", "TRANSCRIPT", "DOCUMENT_GENERATED", ist(2026, 11, 10, 9), {**POST_OUT, "number_of_copies": 1}, "ELIGIBLE",
          [("SUCCESS", "5300")], None, ("DISPATCHED", "DHL", "JD0001", date(2026, 11, 11)), "5300.00"),
}


@pytest.fixture
def world(db_session, make_student):
    """The 15 applications of SPEC (and one login e-mail for the first student). Returns {key: application id}."""
    types = {c: i for c, i in db_session.execute(select(DocumentType.code, DocumentType.id))}
    students: dict[int, Student] = {}
    ids: dict[str, int] = {}
    for key, (n, name, code, status, when, form, outcome, txns, refund, tracking, fee) in SPEC.items():
        if n not in students:
            students[n] = make_student(usn=f"{SCOPE}{n:04d}", full_name=name)
        app = Application(student_id=students[n].id, document_type_id=types[code], status=status, submitted_at=when, form_data=form,
                          eligibility_result={"outcome": outcome} if outcome else None,
                          fee_amount=Decimal(fee) if fee else None, pricing_snapshot={"document_charge": fee, "postal_charge": "0.00", "total": fee} if fee else None)
        db_session.add(app)
        db_session.flush()
        ids[key] = app.id
        success_id = None
        for st, amount in txns:
            t = Transaction(application_id=app.id, amount=Decimal(amount), payment_status=st, transaction_ref=_ref(), is_sandbox=True,
                            transacted_at=when)
            db_session.add(t)
            db_session.flush()
            if st == "SUCCESS":
                success_id = t.id
        if refund:
            db_session.add(Refund(application_id=app.id, transaction_id=success_id, amount=Decimal(refund[1]), status=refund[0], is_sandbox=True))
        if tracking:
            db_session.add(PostalTracking(application_id=app.id, status=tracking[0], provider=tracking[1], tracking_id=tracking[2],
                                          dispatch_date=tracking[3], remarks="SECRET-INTERNAL-REMARK"))
        db_session.flush()
    # personal data that must never appear in the list
    a1 = db_session.get(Application, ids["a1"])
    a1.delivery_address = {"recipient_name": "SECRET-RECIPIENT", "line1": "SECRET-LINE", "city": "X", "country": "India"}
    user = User(email=f"p5t-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", role="student")
    db_session.add(user)
    db_session.flush()
    students[1].user_id = user.id
    db_session.flush()
    db_session.expire_all()
    ids["_email"] = user.email
    return ids


def get_list(api, admin_h, **params):
    r = api.get(LIST, params={"usn": SCOPE, "page_size": 100, **params}, headers=admin_h)
    assert r.status_code == 200, r.text
    return r.json()


def keys_of(world, body):
    by_id = {v: k for k, v in world.items() if not k.startswith("_")}
    return {by_id[i["id"]] for i in body["items"]}


def want(*keys):
    return set(keys)


# ------------------------------------------------------------------------------------------------ authorization
ENDPOINTS = [LIST, "/api/admin/applications/filter-options", REPORT, PREVIEW]


@pytest.mark.parametrize("path", ENDPOINTS)
def test_every_new_endpoint_requires_an_administrator(api, admin_h, student_auth, path):
    assert api.get(path).status_code == 401
    assert api.get(path, headers={"Authorization": "Bearer not-a-token"}).status_code == 401
    _student, student_h = student_auth
    assert api.get(path, headers=student_h).status_code == 403
    assert api.get(path, headers=admin_h).status_code == 200


def test_a_refused_report_request_is_not_audited(api, student_auth, db_session):
    before = db_session.scalar(select(func.count()).select_from(AdminAuditLog))
    _student, student_h = student_auth
    assert api.get(REPORT, headers=student_h).status_code == 403
    assert api.get(REPORT).status_code == 401
    assert db_session.scalar(select(func.count()).select_from(AdminAuditLog)) == before


# ------------------------------------------------------------------------------------------------ each filter on its own
SINGLE = [
    ({"type": "TRANSCRIPT"}, want("a1", "b", "f", "a2", "h", "o")),
    ({"type": "MIGRATION_CERTIFICATE"}, want("c", "g", "k", "l")),
    ({"type": "DUPLICATE_GRADE_CARD"}, want("d", "i", "m")),
    ({"type": "PROVISIONAL_DEGREE_CERTIFICATE"}, want("e", "n")),
    ({"type": "transcript"}, want("a1", "b", "f", "a2", "h", "o")),
    ({"usn": "P5T0001"}, want("a1", "a2")),
    ({"usn": "p5t0002"}, want("b")),  # case-insensitive
    ({"usn": "0014"}, want("n")),  # contains
    ({"student_name": "anita"}, want("a1", "a2")),
    ({"student_name": "P5T Rao"}, want()),  # a name is matched as one piece of text, not word by word
    ({"student_name": "rao"}, want("a1", "a2", "i")),
    ({"status": "REJECTED"}, want("b", "h", "m", "n")),
    ({"status": "VERIFIED"}, want("g")),
    ({"status": "SUBMITTED"}, want("f", "k", "l")),
    ({"status": "DOCUMENT_GENERATED"}, want("a1", "o")),
    ({"status": "ADDITIONAL_DOCUMENTS_REQUIRED"}, want("c")),
    ({"eligibility": "ELIGIBLE"}, want("a1", "b", "c", "d", "g", "h", "i", "m", "n", "o")),
    ({"eligibility": "INELIGIBLE"}, want("e")),
    ({"eligibility": "MANUAL_REVIEW"}, want("a2")),
    ({"eligibility": "NOT_CHECKED"}, want("f", "k", "l")),
    ({"payment_status": "SUCCESS"}, want("a1", "b", "c", "d", "g", "h", "m", "n", "o")),
    ({"payment_status": "PENDING"}, want("e", "i")),  # the latest attempt decides: i failed first, then a pending retry
    ({"payment_status": "FAILED"}, want("k")),
    ({"payment_status": "NOT_STARTED"}, want("f", "a2", "l")),
    ({"refund_status": "REFUND_PENDING"}, want("b")),
    ({"refund_status": "REFUND_INITIATED"}, want("n")),
    ({"refund_status": "REFUNDED"}, want("m")),
    ({"refund_status": "REFUND_FAILED"}, want("h")),
    ({"refund_status": "NOT_APPLICABLE"}, want("a1", "c", "d", "e", "f", "g", "a2", "i", "k", "l", "o")),
    ({"delivery_destination": "India"}, want("a1", "f", "g", "h")),
    ({"delivery_destination": "Abroad"}, want("b", "a2", "o")),
    ({"postal_status": "DELIVERED"}, want("a1")),
    ({"postal_status": "DISPATCHED"}, want("o")),
    ({"postal_status": "NOT_DISPATCHED"}, want("g")),  # by post, document ready, nothing entered; a rejected/unfinished one has nothing to send
    ({"postal_status": "IN_TRANSIT"}, want()),
]


@pytest.mark.parametrize("params,expected", SINGLE, ids=[f"{list(p.items())[0][0]}={list(p.items())[0][1]}" for p, _ in SINGLE])
def test_each_filter_selects_exactly_the_right_applications(api, admin_h, world, params, expected):
    body = get_list(api, admin_h, **({"usn": SCOPE, **params}))
    assert keys_of(world, body) == expected
    assert body["total"] == len(expected)


def test_application_id_filter(api, admin_h, world):
    body = get_list(api, admin_h, application_id=str(world["g"]))
    assert keys_of(world, body) == want("g") and body["total"] == 1
    assert get_list(api, admin_h, application_id=f"#{world['g']}")["total"] == 1
    assert get_list(api, admin_h, application_id="2147483647")["total"] == 0
    assert get_list(api, admin_h, application_id=str(world["g"]), type="TRANSCRIPT")["total"] == 0  # filters combine


# ------------------------------------------------------------------------------------------------ submission date range (IST)
@pytest.mark.parametrize("frm,to,expected", [
    ("2026-11-12", "2026-11-12", want("c")),  # 23:59:59 IST on the 12th belongs to the 12th ...
    ("2026-11-13", "2026-11-13", want("d")),  # ... and 00:00:00 IST on the 13th to the 13th
    ("2026-11-01", "2026-11-30", want("a1", "b", "c", "d", "f", "g", "h", "i", "m", "n", "o")),
    (None, "2026-10-31", want("e", "k", "l")),  # the end date is inclusive: 23:59:59 IST on 31 Oct is in
    ("2026-11-01", None, want("a1", "b", "c", "d", "f", "g", "h", "i", "m", "n", "o", "a2")),
    ("2026-12-01", None, want("a2")),
    ("2025-12-31", "2025-12-31", want("k")),
    ("2026-01-01", "2026-01-01", want("l")),
    ("2026-11-14", "2026-11-14", want()),
])
def test_submission_date_range_uses_ist_days_and_inclusive_ends(api, admin_h, world, frm, to, expected):
    params = {}
    if frm:
        params["submitted_from"] = frm
    if to:
        params["submitted_to"] = to
    assert keys_of(world, get_list(api, admin_h, **params)) == expected


def test_bad_dates_are_refused(api, admin_h, world):
    for params in [{"submitted_from": "13-11-2026"}, {"submitted_from": "2026-11-10", "submitted_to": "2026-11-09"},
                   {"submitted_from": "1999-01-01"}, {"submitted_to": "2101-01-01"}]:
        assert api.get(LIST, params={"usn": SCOPE, **params}, headers=admin_h).status_code == 422, params


# ------------------------------------------------------------------------------------------------ combinations
@pytest.mark.parametrize("params,expected", [
    ({"type": "TRANSCRIPT", "status": "REJECTED"}, want("b", "h")),
    ({"type": "TRANSCRIPT", "delivery_destination": "Abroad", "payment_status": "SUCCESS"}, want("b", "o")),
    ({"payment_status": "SUCCESS", "refund_status": "NOT_APPLICABLE"}, want("a1", "c", "d", "g", "o")),
    ({"status": "REJECTED", "refund_status": "REFUNDED"}, want("m")),
    ({"type": "TRANSCRIPT", "submitted_from": "2026-11-01", "submitted_to": "2026-11-30"}, want("a1", "b", "f", "h", "o")),
    ({"student_name": "anita", "status": "MANUAL_REVIEW", "eligibility": "MANUAL_REVIEW"}, want("a2")),
    ({"delivery_destination": "India", "postal_status": "NOT_DISPATCHED", "type": "MIGRATION_CERTIFICATE"}, want("g")),
    ({"usn": "P5T0001", "type": "TRANSCRIPT", "status": "DOCUMENT_GENERATED", "payment_status": "SUCCESS", "postal_status": "DELIVERED"}, want("a1")),
    ({"type": "TRANSCRIPT", "status": "VERIFIED"}, want()),  # filters narrow, never widen
    ({"eligibility": "INELIGIBLE", "payment_status": "SUCCESS"}, want()),
])
def test_filters_combine_with_and(api, admin_h, world, params, expected):
    body = get_list(api, admin_h, **({"usn": SCOPE, **params}))
    assert keys_of(world, body) == expected and body["total"] == len(expected)


def test_no_match_is_a_clean_empty_page(api, admin_h, world):
    body = get_list(api, admin_h, status="VERIFIED", type="TRANSCRIPT")
    assert body["items"] == [] and body["total"] == 0 and body["page"] == 1 and body["pages"] == 1


# ------------------------------------------------------------------------------------------------ text filters are just text
def test_like_wildcards_in_the_search_text_are_literal(api, admin_h, world):
    assert keys_of(world, get_list(api, admin_h, student_name="a_c")) == want("g")  # not "Abc" (an unescaped _ would match it)
    assert get_list(api, admin_h, usn="%")["total"] == 0
    assert get_list(api, admin_h, usn="_")["total"] == 0
    assert get_list(api, admin_h, student_name="\\")["total"] == 0


def test_sql_looking_text_is_harmless(api, admin_h, world):
    for text in ["'; DROP TABLE applications; --", "' OR '1'='1", "P5T\" OR 1=1"]:
        r = api.get(LIST, params={"usn": text}, headers=admin_h)
        assert r.status_code == 200 and r.json()["total"] == 0, text
    assert api.get(LIST, params={"usn": SCOPE, "page_size": 100}, headers=admin_h).json()["total"] == len(SPEC)  # table is intact


def test_unknown_filter_values_are_refused_not_ignored(api, admin_h, world):
    for params in [{"type": "PASSPORT"}, {"status": "DONE"}, {"payment_status": "PAID"}, {"eligibility": "MAYBE"}, {"refund_status": "GONE"},
                   {"delivery_destination": "Mars"}, {"postal_status": "LOST"}, {"application_id": "abc"}, {"application_id": "0"},
                   {"application_id": "99999999999999999999"}, {"usn": "x" * 101}]:
        assert api.get(LIST, params={"usn": SCOPE, **params} if "usn" not in params else params, headers=admin_h).status_code == 422, params


# ------------------------------------------------------------------------------------------------ sorting
def ids_in_order(body):
    return [i["id"] for i in body["items"]]


def test_default_order_is_newest_submission_first(api, admin_h, world):
    body = get_list(api, admin_h)
    times = [i["submitted_at"] for i in body["items"]]
    assert times == sorted(times, reverse=True)
    assert body["sort"] == "submitted_at" and body["direction"] == "desc"
    assert ids_in_order(body)[0] == world["a2"]  # 1 Dec 2026 is the latest


@pytest.mark.parametrize("field,key", [("submitted_at", "submitted_at"), ("id", "id"), ("updated_at", "updated_at")])
@pytest.mark.parametrize("direction", ["asc", "desc"])
def test_numeric_and_time_sort_fields_sort_in_both_directions(api, admin_h, world, field, key, direction):
    body = get_list(api, admin_h, sort=field, direction=direction)
    values = [i[key] for i in body["items"]]
    assert values == sorted(values, reverse=(direction == "desc")), (field, direction, values)
    assert body["sort"] == field and body["direction"] == direction


@pytest.mark.parametrize("field", ["status", "type", "student_name", "usn"])
def test_text_sort_fields_are_grouped_and_reversible(api, admin_h, world, field):
    """Text order depends on the database collation, so check what holds under any collation: descending is the exact reverse of
    ascending (ties broken by id the same way), and equal values sit together."""
    key = {"status": "status", "type": "type_name", "student_name": "student_name", "usn": "usn"}[field]
    asc = get_list(api, admin_h, sort=field, direction="asc")
    desc = get_list(api, admin_h, sort=field, direction="desc")
    assert sorted(ids_in_order(asc)) == sorted(ids_in_order(desc)) and len(asc["items"]) == len(SPEC)
    a, d = [i[key] for i in asc["items"]], [i[key] for i in desc["items"]]
    assert a == d[::-1]
    seen, last = set(), object()
    for v in a:  # a value never reappears after a different one
        if v != last:
            assert v not in seen, (field, v)
            seen.add(v)
            last = v
    if field == "usn":
        assert a == sorted(a)  # P5T0001... digits only: the same in every collation


def test_sorting_by_amount_puts_missing_amounts_last_in_both_directions(api, admin_h, world):
    for direction in ("asc", "desc"):
        body = get_list(api, admin_h, sort="amount", direction=direction)
        totals = [i["fee_total"] for i in body["items"]]
        assert totals[-2:] == [None, None], (direction, totals)  # k and l have no fee recorded
        known = [t for t in totals if t is not None]
        assert known == sorted(known, reverse=(direction == "desc"))


def test_equal_sort_values_keep_a_stable_order(api, admin_h, world):
    body = get_list(api, admin_h, sort="status", direction="asc")
    rejected = [i["id"] for i in body["items"] if i["status"] == "REJECTED"]
    assert rejected == sorted(rejected)  # ties are broken by id in the same direction


@pytest.mark.parametrize("bad", ["password", "id;drop table applications", "usn desc", "", "ID ", "applications.id", "-id", "email", "delivery_address"])
def test_only_allowed_sort_fields_are_accepted(api, admin_h, world, bad):
    r = api.get(LIST, params={"usn": SCOPE, "sort": bad}, headers=admin_h)
    # blank means "default"; everything else that is not on the allow-list is refused
    assert r.status_code == (200 if bad == "" else 422), bad


@pytest.mark.parametrize("bad", ["up", "ascending", "desc;", "1"])
def test_sort_direction_must_be_asc_or_desc(api, admin_h, world, bad):
    assert api.get(LIST, params={"usn": SCOPE, "direction": bad}, headers=admin_h).status_code == 422


# ------------------------------------------------------------------------------------------------ pagination
def test_pagination_covers_every_match_once_with_the_total(api, admin_h, world):
    seen, total_pages = [], None
    for page in (1, 2, 3):
        body = get_list(api, admin_h, page=page, page_size=6, sort="id", direction="asc")
        assert body["total"] == len(SPEC) and body["page_size"] == 6 and body["page"] == page
        total_pages = body["pages"]
        seen += ids_in_order(body)
    assert total_pages == 3 and len(seen) == len(SPEC) and len(set(seen)) == len(SPEC) and seen == sorted(seen)
    assert set(seen) == {v for k, v in world.items() if not k.startswith("_")}


def test_pagination_applies_after_filtering_not_before(api, admin_h, world):
    first = get_list(api, admin_h, type="TRANSCRIPT", page_size=4, page=1, sort="id", direction="asc")
    second = get_list(api, admin_h, type="TRANSCRIPT", page_size=4, page=2, sort="id", direction="asc")
    assert first["total"] == second["total"] == 6 and len(first["items"]) == 4 and len(second["items"]) == 2
    assert {i["type_code"] for i in first["items"] + second["items"]} == {"TRANSCRIPT"}  # filtered across pages, not just within one


def test_a_page_past_the_end_shows_the_last_page(api, admin_h, world):
    body = get_list(api, admin_h, page=999, page_size=10, sort="id", direction="asc")
    assert body["page"] == body["pages"] == 2 and len(body["items"]) == len(SPEC) - 10


@pytest.mark.parametrize("params", [{"page": 0}, {"page": -1}, {"page_size": 0}, {"page_size": 101}, {"page_size": "x"}, {"page": "1.5"}])
def test_bad_paging_values_are_refused(api, admin_h, world, params):
    assert api.get(LIST, params={"usn": SCOPE, **params}, headers=admin_h).status_code == 422


# ------------------------------------------------------------------------------------------------ what a list row shows
def test_a_list_row_has_the_derived_values(api, admin_h, world):
    rows = {i["id"]: i for i in get_list(api, admin_h)["items"]}
    a1 = rows[world["a1"]]
    assert (a1["type_code"], a1["student_name"], a1["usn"], a1["status"], a1["status_label"]) == ("TRANSCRIPT", "P5T Anita Rao", "P5T0001", "DOCUMENT_GENERATED", "Document ready")
    assert (a1["payment_status"], a1["payment_amount"], a1["eligibility"], a1["refund_status"]) == ("SUCCESS", 1400, "ELIGIBLE", "NOT_APPLICABLE")
    assert a1["transaction_ref"].startswith("SBX-P5T-") and a1["copies"] == 2 and a1["delivery_destination"] == "India"
    assert (a1["postal_status"], a1["tracking_id"], a1["dispatch_date"]) == ("DELIVERED", "EE1", "2026-11-03")
    assert rows[world["b"]]["refund_status"] == "REFUND_PENDING" and rows[world["b"]]["refund_amount"] == 5300
    assert rows[world["f"]]["payment_status"] == "NOT_STARTED" and rows[world["f"]]["eligibility"] == "NOT_CHECKED"
    assert rows[world["g"]]["postal_status"] == "NOT_DISPATCHED"


def test_the_list_never_exposes_addresses_remarks_or_email(api, admin_h, world):
    r = api.get(LIST, params={"usn": SCOPE, "page_size": 100}, headers=admin_h)
    text = r.text
    for secret in ("SECRET-RECIPIENT", "SECRET-LINE", "SECRET-INTERNAL-REMARK", world["_email"]):
        assert secret not in text, secret
    for item in r.json()["items"]:
        assert "email" not in item and "delivery_address" not in item and "remarks" not in item


def test_sql_filters_and_the_row_values_agree(api, admin_h, world):
    """For every derived filter, the applications the DATABASE selects are exactly those whose displayed value (computed in Python) matches."""
    rows = get_list(api, admin_h)["items"]
    assert len(rows) == len(SPEC)
    checks = [("payment_status", "payment_status", ["SUCCESS", "PENDING", "FAILED", "NOT_STARTED"]),
              ("refund_status", "refund_status", ["NOT_APPLICABLE", "REFUND_PENDING", "REFUND_INITIATED", "REFUNDED", "REFUND_FAILED"]),
              ("eligibility", "eligibility", ["ELIGIBLE", "INELIGIBLE", "MANUAL_REVIEW", "NOT_CHECKED"]),
              ("postal_status", "postal_status", ["NOT_DISPATCHED", "DISPATCHED", "DELIVERED", "IN_TRANSIT"]),
              ("delivery_destination", "delivery_destination", ["India", "Abroad"]),
              ("status", "status", ["SUBMITTED", "REJECTED", "VERIFIED", "UNDER_REVIEW", "MANUAL_REVIEW", "NOT_ELIGIBLE", "DOCUMENT_GENERATED"]),
              ("type", "type_code", ["TRANSCRIPT", "MIGRATION_CERTIFICATE", "DUPLICATE_GRADE_CARD", "PROVISIONAL_DEGREE_CERTIFICATE"])]
    for param, field, values in checks:
        for v in values:
            expected = {r["id"] for r in rows if r[field] == v}
            got = {i["id"] for i in get_list(api, admin_h, **{param: v})["items"]}
            assert got == expected, (param, v)


# ------------------------------------------------------------------------------------------------ filter options
def test_filter_options_list_the_real_values(api, admin_h, world):
    o = api.get("/api/admin/applications/filter-options", headers=admin_h).json()
    codes = {d["code"] for d in o["document_types"]}
    assert {"TRANSCRIPT", "MIGRATION_CERTIFICATE", "DUPLICATE_GRADE_CARD", "PROVISIONAL_DEGREE_CERTIFICATE"} <= codes
    assert {s["value"] for s in o["statuses"]} >= {"SUBMITTED", "REJECTED", "ADDITIONAL_DOCUMENTS_REQUIRED", "DOCUMENT_GENERATED"}
    assert [e["value"] for e in o["eligibility"]] == ["ELIGIBLE", "INELIGIBLE", "MANUAL_REVIEW", "NOT_CHECKED"]
    assert [p["value"] for p in o["payment_statuses"]] == ["NOT_STARTED", "PENDING", "SUCCESS", "FAILED"]
    assert "REFUND_PENDING" in {r["value"] for r in o["refund_statuses"]} and "NOT_APPLICABLE" in {r["value"] for r in o["refund_statuses"]}
    assert {p["value"] for p in o["postal_statuses"]} == {"NOT_DISPATCHED", "READY_FOR_DISPATCH", "DISPATCHED", "IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"}
    assert o["sort_fields"] == ["submitted_at", "id", "status", "type", "student_name", "usn", "amount", "updated_at"]
    assert o["max_page_size"] == 100 and "IST" in o["timezone"]


# ------------------------------------------------------------------------------------------------ existing admin features still work
def test_the_existing_admin_endpoints_are_not_shadowed_by_the_new_routes(api, admin_h, world):
    assert api.get("/api/admin/applications/pending", headers=admin_h).status_code == 200
    assert api.get("/api/admin/applications/flagged", headers=admin_h).status_code == 200
    assert api.get("/api/admin/overview", headers=admin_h).status_code == 200
    r = api.get(f"/api/admin/applications/{world['a1']}", headers=admin_h)
    assert r.status_code == 200 and r.json()["id"] == world["a1"]
    assert api.get("/api/admin/applications/999999999", headers=admin_h).status_code == 404
    assert api.get("/api/admin/applications/filter-options", headers=admin_h).status_code == 200  # a name, not an application id


# ------------------------------------------------------------------------------------------------ Excel report
def download(api, admin_h, **params):
    return api.get(REPORT, params={"usn": SCOPE, **params}, headers=admin_h)


def workbook(response):
    assert response.status_code == 200, response.text
    return load_workbook(io.BytesIO(response.content))


def summary_map(wb):
    return {r[0].value: [c.value for c in r[1:]] for r in wb["Summary"].iter_rows() if r[0].value is not None}


def detail_ids(wb):
    ws = wb["Detailed Applications"]
    return [ws.cell(r, 1).value for r in range(2, ws.max_row + 1) if isinstance(ws.cell(r, 1).value, int)]


def test_report_download_headers(api, admin_h, world):
    r = download(api, admin_h, period="monthly", year=2026, month=11)
    assert r.status_code == 200 and r.headers["content-type"].startswith(XLSX)
    assert r.headers["content-disposition"].startswith('attachment; filename="sdp-applications-report-') and r.headers["content-disposition"].endswith('.xlsx"')
    assert r.headers["cache-control"] == "private, no-store" and r.headers["x-content-type-options"] == "nosniff"
    assert r.content[:2] == b"PK"  # an .xlsx is a zip


def test_report_contains_every_match_and_the_same_rows_as_the_list(api, admin_h, world):
    params = {"period": "monthly", "year": 2026, "month": 11, "type": "TRANSCRIPT"}
    wb = workbook(download(api, admin_h, **params))
    expected = want("a1", "b", "f", "h", "o")
    by_id = {v: k for k, v in world.items() if not k.startswith("_")}
    assert {by_id[i] for i in detail_ids(wb)} == expected
    same_in_list = get_list(api, admin_h, type="TRANSCRIPT", submitted_from="2026-11-01", submitted_to="2026-11-30")
    assert sorted(detail_ids(wb)) == sorted(ids_in_order(same_in_list))  # the list and the report select identically
    assert wb.sheetnames == ["Summary", "Detailed Applications"]


def test_report_is_not_limited_to_the_visible_page(api, admin_h, world):
    one_page = get_list(api, admin_h, page_size=3, submitted_from="2026-11-01", submitted_to="2026-11-30")
    assert len(one_page["items"]) == 3 and one_page["total"] == 11
    wb = workbook(download(api, admin_h, period="monthly", year=2026, month=11, page_size=3))  # a page size has no effect on a report
    assert len(detail_ids(wb)) == 11


@pytest.mark.parametrize("period_params,expected", [
    ({"period": "daily", "day": "2026-11-13"}, want("d")),
    ({"period": "daily", "day": "2026-11-12"}, want("c")),
    ({"period": "monthly", "year": 2026, "month": 11}, want("a1", "b", "c", "d", "f", "g", "h", "i", "m", "n", "o")),
    ({"period": "monthly", "year": 2026, "month": 10}, want("e")),
    ({"period": "monthly", "year": 2026, "month": 12}, want("a2")),
    ({"period": "quarterly", "year": 2026, "quarter": 4}, want("a1", "b", "c", "d", "e", "f", "g", "h", "i", "m", "n", "o", "a2")),
    ({"period": "quarterly", "year": 2026, "quarter": 1}, want("l")),
    ({"period": "quarterly", "year": 2025, "quarter": 4}, want("k")),
    ({"period": "annual", "year": 2026}, want("a1", "b", "c", "d", "e", "f", "g", "h", "i", "l", "m", "n", "o", "a2")),
    ({"period": "annual", "year": 2025}, want("k")),
    ({"period": "custom", "submitted_from": "2026-11-05", "submitted_to": "2026-11-10"}, want("b", "i", "o")),
    ({"submitted_from": "2026-11-05", "submitted_to": "2026-11-10"}, want("b", "i", "o")),  # no period = a custom range
    ({}, want(*SPEC)),
])
def test_report_periods_and_their_boundaries(api, admin_h, world, period_params, expected):
    wb = workbook(download(api, admin_h, **period_params))
    by_id = {v: k for k, v in world.items() if not k.startswith("_")}
    assert {by_id[i] for i in detail_ids(wb)} == expected
    assert summary_map(wb)["Total matching applications"][0] == len(expected)


def test_report_filters_work_like_the_list_filters(api, admin_h, world):
    cases = [{"status": "REJECTED"}, {"payment_status": "SUCCESS", "refund_status": "NOT_APPLICABLE"}, {"delivery_destination": "Abroad"},
             {"postal_status": "NOT_DISPATCHED"}, {"type": "DUPLICATE_GRADE_CARD", "payment_status": "PENDING"}, {"eligibility": "NOT_CHECKED"},
             {"student_name": "a_c"}, {"application_id": None}]
    for params in cases:
        if params == {"application_id": None}:
            params = {"application_id": str(world["g"])}
        listed = sorted(ids_in_order(get_list(api, admin_h, **params)))
        reported = sorted(detail_ids(workbook(download(api, admin_h, **params))))
        assert listed == reported, params


def test_report_summary_numbers_for_november(api, admin_h, world):
    wb = workbook(download(api, admin_h, period="monthly", year=2026, month=11))
    s = summary_map(wb)
    assert s["Total matching applications"][0] == 11
    assert s["Approved (verified or document ready)"][0] == 3  # a1, o (document ready), g (verified)
    assert s["Rejected"][0] == 4  # b, h, m, n
    assert s["Requiring additional documents"][0] == 1  # c
    assert s["Pending (still in progress)"][0] == 3  # d under review, f submitted, i eligible
    assert s["Not eligible (automatic rule check)"][0] == 0  # e was submitted on 31 October
    assert s["Total confirmed payments (count)"][0] == 9
    assert s["Total confirmed payments (amount)"][0] == 14600  # 1400+5300+500+150+600+900+150+300+5300
    assert s["Refund pending"][:2] == [1, 5300] and s["Refund initiated"][:2] == [1, 300]
    assert s["Refunded"][:2] == [1, 150] and s["Refund failed"][:2] == [1, 900] and s["All refunds"][:2] == [4, 6650]
    assert s["Domestic delivery - India (by post)"][0] == 4  # a1, f, g, h
    assert s["International delivery - Abroad (by post)"][0] == 2  # b, o
    assert s["Not by post (collected by hand)"][0] == 5  # c, d, i, m, n
    assert (s["Approved (verified or document ready)"][0] + s["Rejected"][0] + s["Requiring additional documents"][0] + s["Pending (still in progress)"][0]
            + s["Not eligible (automatic rule check)"][0]) == s["Total matching applications"][0]


def test_report_summary_is_calculated_from_the_filtered_dataset(api, admin_h, world):
    wb = workbook(download(api, admin_h, period="monthly", year=2026, month=11, status="REJECTED"))
    s = summary_map(wb)
    assert s["Total matching applications"][0] == 4 and s["Rejected"][0] == 4 and s["Approved (verified or document ready)"][0] == 0
    assert s["Total confirmed payments (amount)"][0] == 6650  # 5300+900+150+300: only the rejected ones
    assert s["All refunds"][:2] == [4, 6650]


def test_report_detail_columns_and_values(api, admin_h, world):
    ws = workbook(download(api, admin_h, application_id=str(world["a1"])))["Detailed Applications"]
    header = [c.value for c in ws[1]]
    row = {h: ws.cell(2, i + 1).value for i, h in enumerate(header)}
    assert row["Application ID"] == world["a1"] and row["Student name"] == "P5T Anita Rao" and row["USN"] == "P5T0001"
    assert row["Email"] == world["_email"] and row["Application type"] and row["Application status"] == "Document ready"
    assert row["Eligibility status"] == "Eligible" and row["Payment status"] == "Paid" and row["Payment amount"] == 1400
    assert row["Payment transaction ID"].startswith("SBX-P5T-") and row["Payment mode"] == "Sandbox (test)"
    assert row["Refund status"] == "No refund due" and row["Transcript copies"] == 2 and row["Postal charge"] == 0
    assert row["Delivery destination"] == "India" and row["Postal tracking ID"] == "EE1" and row["Delivery status"] == "Delivered"
    assert row["Submission date (IST)"] == datetime(2026, 11, 2, 10, 0)  # shown as IST wall-clock time
    assert row["Dispatch date"] == datetime(2026, 11, 3)


def test_report_never_contains_the_address_or_internal_remarks(api, admin_h, world):
    r = download(api, admin_h, period="annual", year=2026)
    import zipfile
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        blob = b"".join(z.read(n) for n in z.namelist())
    for secret in (b"SECRET-RECIPIENT", b"SECRET-LINE", b"SECRET-INTERNAL-REMARK"):
        assert secret not in blob


def test_report_states_generation_time_period_and_filters(api, admin_h, world):
    s = summary_map(workbook(download(api, admin_h, period="monthly", year=2026, month=11, type="TRANSCRIPT", status="REJECTED")))
    assert s["Report generated"][0].endswith(" IST") and "Indian Standard Time" in s["Time zone"][0]
    assert s["Report period"][0] == "Monthly: November 2026"
    assert "TRANSCRIPT" in s["Application type"][0] and "REJECTED" in s["Application status"][0]
    assert "01 Nov 2026 and 30 Nov 2026" in s["Submitted between"][0]


def test_an_empty_report_is_a_clean_workbook(api, admin_h, world):
    r = download(api, admin_h, period="daily", day="2026-11-14")
    wb = workbook(r)
    assert detail_ids(wb) == [] and summary_map(wb)["Total matching applications"][0] == 0
    assert wb["Detailed Applications"]["A2"].value == "No applications match the selected filters."
    pv = api.get(PREVIEW, params={"usn": SCOPE, "period": "daily", "day": "2026-11-14"}, headers=admin_h).json()
    assert pv["total"] == 0 and pv["over_limit"] is False


def test_report_formula_injection_end_to_end(api, admin_h, db_session, make_student):
    evil = "=HYPERLINK(\"http://evil.example\",\"click\")"
    s = make_student(usn="P5T9999", full_name=evil)
    dt = db_session.scalar(select(DocumentType).where(DocumentType.code == "TRANSCRIPT"))
    app = Application(student_id=s.id, document_type_id=dt.id, status="SUBMITTED", submitted_at=ist(2026, 11, 2, 9), form_data=HAND)
    db_session.add(app)
    db_session.flush()
    db_session.expire_all()
    wb = workbook(download(api, admin_h, usn="P5T9999"))
    for ws in wb:
        for row in ws.iter_rows():
            for c in row:
                assert c.data_type != "f", (ws.title, c.coordinate)
    ws = wb["Detailed Applications"]
    assert ws["B2"].value == "'" + evil
    # the text an administrator typed into a filter is neutralised too
    s2 = summary_map(workbook(download(api, admin_h, usn="P5T9999", student_name="=1+1")))
    assert all(not str(v).startswith("=") for vals in s2.values() for v in vals if v is not None)
    assert api.get(REPORT, params={"usn": "=1+1"}, headers=admin_h).status_code == 200


def test_report_over_the_row_limit_is_refused_not_truncated(api, admin_h, world, monkeypatch):
    monkeypatch.setattr(settings, "report_max_rows", 3)
    r = download(api, admin_h, period="monthly", year=2026, month=11)
    assert r.status_code == 422 and "more than the report limit of 3" in r.json()["detail"]
    pv = api.get(PREVIEW, params={"usn": SCOPE, "period": "monthly", "year": 2026, "month": 11}, headers=admin_h).json()
    assert pv["over_limit"] is True and pv["total"] == 11 and pv["limit"] == 3


@pytest.mark.parametrize("params", [
    {"period": "monthly", "year": 2026}, {"period": "monthly", "month": 11}, {"period": "monthly", "year": 2026, "month": 13},
    {"period": "monthly", "year": 2026, "month": 0}, {"period": "quarterly", "year": 2026, "quarter": 5}, {"period": "quarterly", "year": 2026},
    {"period": "annual"}, {"period": "annual", "year": 1999}, {"period": "daily"}, {"period": "daily", "day": "2026-13-45"},
    {"period": "weekly", "year": 2026}, {"month": 11, "year": 2026}, {"period": "custom", "submitted_from": "2026-11-10", "submitted_to": "2026-11-09"},
    {"period": "monthly", "year": 2026, "month": 11, "submitted_from": "2026-11-01"}, {"period": "monthly", "year": "abc", "month": 11},
])
def test_bad_report_settings_are_refused(api, admin_h, world, params):
    assert api.get(REPORT, params={"usn": SCOPE, **params}, headers=admin_h).status_code == 422, params
    assert api.get(PREVIEW, params={"usn": SCOPE, **params}, headers=admin_h).status_code == 422, params


# ------------------------------------------------------------------------------------------------ audit log
def audit_rows(db_session):
    return list(db_session.scalars(select(AdminAuditLog).where(AdminAuditLog.action == "APPLICATIONS_REPORT_DOWNLOADED").order_by(AdminAuditLog.id)))


def test_a_report_download_is_audited_with_who_what_and_how_many(api, admin_h, db_session, world):
    before = len(audit_rows(db_session))
    assert download(api, admin_h, period="monthly", year=2026, month=11, status="REJECTED").status_code == 200
    rows = audit_rows(db_session)
    assert len(rows) == before + 1
    entry = rows[-1]
    admin = db_session.scalar(select(User).where(User.email == "boss@example.com"))
    assert entry.admin_user_id == admin.id and entry.created_at is not None
    assert entry.details["row_count"] == 4 and entry.details["format"] == "xlsx" and entry.details["period"] == "Monthly: November 2026"
    assert entry.details["filters"]["status"] == "REJECTED" and entry.details["filters"]["submitted_from"] == "2026-11-01"
    assert "P5T Anita" not in str(entry.details) and world["_email"] not in str(entry.details)  # no student data in the log


def test_previews_listing_and_failed_reports_are_not_audited(api, admin_h, db_session, world, monkeypatch):
    before = len(audit_rows(db_session))
    api.get(PREVIEW, params={"usn": SCOPE, "period": "annual", "year": 2026}, headers=admin_h)
    api.get(LIST, params={"usn": SCOPE}, headers=admin_h)
    assert download(api, admin_h, period="monthly", year=2026, month=13).status_code == 422
    monkeypatch.setattr(settings, "report_max_rows", 1)
    assert download(api, admin_h, period="annual", year=2026).status_code == 422
    assert len(audit_rows(db_session)) == before


def test_each_download_is_its_own_audit_entry(api, admin_h, db_session, world):
    before = len(audit_rows(db_session))
    for _ in range(3):
        assert download(api, admin_h, period="annual", year=2026).status_code == 200
    assert len(audit_rows(db_session)) == before + 3


# ------------------------------------------------------------------------------------------------ report preview
def test_preview_counts_without_generating_anything(api, admin_h, world):
    body = api.get(PREVIEW, params={"usn": SCOPE, "period": "quarterly", "year": 2026, "quarter": 4, "status": "REJECTED"}, headers=admin_h).json()
    assert body["total"] == 4 and body["over_limit"] is False and body["limit"] == settings.report_max_rows
    assert body["period"].startswith("Quarterly: Q4 2026") and body["start"] == "2026-10-01" and body["end"] == "2026-12-31"
    assert body["filters"]["status"] == "REJECTED" and "IST" in body["timezone"]


# ------------------------------------------------------------------------------------------------ the migration
def test_the_audit_table_exists_and_accepts_rows(db_session):
    db_session.add(AdminAuditLog(admin_user_id=None, action="TEST_ACTION", details={"x": 1}))
    db_session.flush()
    assert db_session.scalar(select(func.count()).select_from(AdminAuditLog).where(AdminAuditLog.action == "TEST_ACTION")) == 1
