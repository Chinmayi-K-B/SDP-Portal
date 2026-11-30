"""Phase 1 C: an admin asks for more documents; the student answers on the SAME application with NO new payment."""
import pytest
from sqlalchemy import select

from app.models import AdditionalDocumentRequest, Transaction, UploadedDocument
from tests.conftest import PDF_BYTES, PNG_BYTES
from tests.helpers_phase1 import get, under_review_app
from tests.test_admin import admin_h  # noqa: F401  (fixture)
from tests.test_eligibility import register_seeded

ITEMS = ["Latest semester grade card", "Fee receipt"]


def ask(api, admin_h, app_id, documents=ITEMS, reason="Please upload clearer copies."):
    return api.post(f"/api/admin/applications/{app_id}/request-documents", headers=admin_h, json={"documents": documents, "reason": reason})


def answer(api, headers, app_id, indexes=(0, 1), names=("a.pdf", "b.png")):
    parts = [("files", (n, PDF_BYTES if n.endswith("pdf") else PNG_BYTES, "application/pdf" if n.endswith("pdf") else "image/png")) for n in names]
    return api.post(f"/api/applications/{app_id}/additional-documents", headers=headers, data={"item_indexes": [str(i) for i in indexes]}, files=parts)


def tx_snapshot(db_session, app_id):
    db_session.expire_all()
    return [(t.id, t.transaction_ref, t.payment_status, str(t.amount)) for t in db_session.scalars(select(Transaction).where(Transaction.application_id == app_id).order_by(Transaction.id))]


def test_admin_request_is_recorded_with_documents_reason_time_and_admin(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    r = ask(api, admin_h, app_id)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["status"] == "ADDITIONAL_DOCUMENTS_REQUIRED" and d["status_label"] == "Additional documents required"
    req = d["additional_requests"][0]
    assert [i["label"] for i in req["required_documents"]] == ITEMS and req["reason"] == "Please upload clearer copies."
    assert req["status"] == "OPEN" and req["requested_at"] and req["requested_by"] == "boss@example.com"
    mine = get(api, headers, app_id)  # the student sees what is asked, not which admin asked
    assert mine["status"] == "ADDITIONAL_DOCUMENTS_REQUIRED" and "requested_by" not in mine["additional_requests"][0]
    assert any("Additional documents requested" in (h["note"] or "") for h in mine["history"])


def test_resubmission_keeps_the_application_and_the_original_payment_and_asks_for_no_new_one(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    before = tx_snapshot(db_session, app_id)
    assert len(before) == 1 and before[0][2] == "SUCCESS"
    ask(api, admin_h, app_id)
    r = answer(api, headers, app_id)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["id"] == app_id and d["status"] == "UNDER_REVIEW"  # back where it was, no payment step in between
    assert tx_snapshot(db_session, app_id) == before  # same transaction id, same reference, same amount, no new row
    assert "PAYMENT_PENDING" not in [h["status"] for h in d["history"][-3:]]
    assert [x["payment_status"] for x in d["transactions"]] == ["SUCCESS"]
    extra = [x for x in d["documents"] if x["additional_request_id"]]
    assert len(extra) == 2 and {x["additional_item_index"] for x in extra} == {0, 1} and all(x["document_category"] == "additional" for x in extra)
    assert d["additional_requests"][0]["status"] == "FULFILLED" and d["additional_requests"][0]["fulfilled_at"]
    assert len(d["additional_requests"][0]["documents"]) == 2
    assert "no new payment is needed" in d["history"][-1]["note"]
    # initiating a payment is still refused: it is paid
    assert api.post(f"/api/applications/{app_id}/payment/initiate", headers=headers).status_code == 409


def test_several_request_cycles_keep_a_full_history(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    before = tx_snapshot(db_session, app_id)
    for n in range(3):
        assert ask(api, admin_h, app_id, [f"Document {n}"], f"Round {n} instructions").status_code == 200
        assert answer(api, headers, app_id, [0], [f"r{n}.pdf"]).json()["status"] == "UNDER_REVIEW"
    d = get(api, headers, app_id)
    assert [r["status"] for r in d["additional_requests"]] == ["FULFILLED"] * 3
    assert [r["reason"] for r in d["additional_requests"]] == [f"Round {n} instructions" for n in range(3)]
    assert [len(r["documents"]) for r in d["additional_requests"]] == [1, 1, 1]
    assert [h["status"] for h in d["history"]].count("ADDITIONAL_DOCUMENTS_REQUIRED") == 3
    assert tx_snapshot(db_session, app_id) == before


def test_every_requested_document_must_be_provided(api, db_session, admin_h, upload_dir):
    app_id, headers = under_review_app(api, db_session, admin_h)
    ask(api, admin_h, app_id)
    files_before = len([p for p in upload_dir.rglob("*") if p.is_file()])
    r = answer(api, headers, app_id, [0], ["only_one.pdf"])
    assert r.status_code == 400 and "Fee receipt" in r.json()["detail"]
    assert get(api, headers, app_id)["status"] == "ADDITIONAL_DOCUMENTS_REQUIRED"
    assert len([p for p in upload_dir.rglob("*") if p.is_file()]) == files_before  # nothing stored


@pytest.mark.parametrize("indexes", [[0, 5], [0, -1]])
def test_a_file_for_a_document_that_was_not_requested_is_refused(api, db_session, admin_h, indexes):
    app_id, headers = under_review_app(api, db_session, admin_h)
    ask(api, admin_h, app_id)
    assert answer(api, headers, app_id, indexes).status_code == 400


def test_files_and_indexes_must_line_up_and_be_valid_files(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    ask(api, admin_h, app_id)
    assert answer(api, headers, app_id, [0]).status_code == 400  # two files, one index
    bad = api.post(f"/api/applications/{app_id}/additional-documents", headers=headers, data={"item_indexes": ["0", "1"]},
                   files=[("files", ("x.exe", b"MZ", "application/octet-stream")), ("files", ("y.pdf", PDF_BYTES, "application/pdf"))])
    assert bad.status_code == 400


def test_only_the_owner_can_upload_and_only_while_requested(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    assert answer(api, headers, app_id).status_code == 409  # nothing requested yet
    ask(api, admin_h, app_id)
    other = register_seeded(api, "01FE23BCS002")
    assert answer(api, other, app_id).status_code == 404  # someone else's application looks like it does not exist
    assert api.post(f"/api/applications/{app_id}/additional-documents", data={"item_indexes": ["0"]}).status_code == 401
    assert get(api, headers, app_id)["status"] == "ADDITIONAL_DOCUMENTS_REQUIRED"
    assert answer(api, headers, app_id).status_code == 200
    assert answer(api, headers, app_id).status_code == 409  # already answered


def test_an_admin_account_cannot_use_the_student_upload_route(api, db_session, admin_h):
    app_id, _ = under_review_app(api, db_session, admin_h)
    ask(api, admin_h, app_id)
    assert answer(api, admin_h, app_id).status_code == 403


def test_request_rules(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    assert ask(api, admin_h, app_id, reason="no").status_code == 422
    assert ask(api, admin_h, app_id, documents=["  "]).status_code == 422
    assert ask(api, admin_h, app_id, documents=["x" * 201]).status_code == 422
    assert api.post(f"/api/admin/applications/{app_id}/request-documents", headers=admin_h, json={"documents": [], "reason": "enough text"}).status_code == 422
    assert ask(api, admin_h, app_id).status_code == 200
    assert ask(api, admin_h, app_id).status_code == 409  # one open request at a time
    assert api.post(f"/api/admin/applications/{app_id}/request-documents", headers=headers, json={"documents": ["x"], "reason": "enough text"}).status_code == 403
    assert api.post(f"/api/admin/applications/{app_id}/request-documents", json={"documents": ["x"], "reason": "enough text"}).status_code == 401


def test_documents_cannot_be_requested_in_the_wrong_status(api, db_session, admin_h):
    from tests.helpers_phase1 import paid_app
    app_id, _ = paid_app(api, db_session)  # PAYMENT_COMPLETED: not yet under review
    assert ask(api, admin_h, app_id).status_code == 409


def test_request_from_manual_review_returns_to_manual_review(api, db_session, admin_h):
    from app.models import Application
    app_id, headers = under_review_app(api, db_session, admin_h)
    db_session.expire_all()
    db_session.get(Application, app_id).status = "MANUAL_REVIEW"
    db_session.flush()
    assert ask(api, admin_h, app_id).status_code == 200
    assert answer(api, headers, app_id).json()["status"] == "MANUAL_REVIEW"


def test_rejecting_while_a_request_is_open_closes_it(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    ask(api, admin_h, app_id)
    r = api.post(f"/api/admin/applications/{app_id}/reject", headers=admin_h, json={"note": "Documents never arrived."})
    assert r.status_code == 200 and r.json()["status"] == "REJECTED"
    db_session.expire_all()
    assert db_session.scalar(select(AdditionalDocumentRequest.status).where(AdditionalDocumentRequest.application_id == app_id)) == "CANCELLED"
    assert answer(api, headers, app_id).status_code == 409


def test_admin_can_open_the_additional_files(api, db_session, admin_h):
    app_id, headers = under_review_app(api, db_session, admin_h)
    ask(api, admin_h, app_id)
    answer(api, headers, app_id)
    d = api.get(f"/api/admin/applications/{app_id}", headers=admin_h).json()
    doc = next(x for x in d["documents"] if x["additional_request_id"])
    assert api.get(f"/api/admin/applications/{app_id}/documents/{doc['id']}/file", headers=admin_h).status_code == 200
    assert d["can_request_documents"] is True and d["additional_requests"][0]["requested_by"] == "boss@example.com"
