"""Rule-based (deterministic) eligibility checking with three outcomes.

    ELIGIBLE       every automatic check passed - payment may start.
    INELIGIBLE     a VERIFIED policy condition is not met - payment is blocked.
                   (Stored in the database as the existing status NOT_ELIGIBLE so no data or vocabulary changes.)
    MANUAL_REVIEW  eligibility cannot be confirmed automatically (unclear/mismatching documents, or a
                   condition that is not yet verified as university policy) - payment is blocked until
                   a person verifies it. Stored as the status MANUAL_REVIEW.

PRINCIPLES
* No CGPA, backlog or fee-clearance rule exists here. No official KLE Tech policy was found for them,
  so none is invented. (The student's CGPA / backlog / fee fields remain in the database, unused.)
* A rule is only allowed to REJECT (INELIGIBLE) when `verified=True` in POLICY below. A failing rule that
  is marked unverified is downgraded to MANUAL_REVIEW, with that stated in the reason. Today every
  rule that could reject is unverified, so by default NO application is automatically rejected.
* OCR uncertainty (USN not found, no readable text) and document mismatches (a different USN) always
  mean MANUAL_REVIEW - never an academic rejection.
* Which rules apply to which request type, and whether each is verified, is configuration (POLICY).
  Which details/documents each request needs lives in app/core/request_types.py.
"""
import re
from difflib import SequenceMatcher
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy.orm import Session

from app.core.request_types import document_spec, get_request_type
from app.core.statuses import ApplicationStatus
from app.core.usn import normalize_usn
from app.models import Application, Student


class Outcome(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    INELIGIBLE = "INELIGIBLE"
    MANUAL_REVIEW = "MANUAL_REVIEW"


# Outcome -> the status stored on the application. INELIGIBLE reuses the existing NOT_ELIGIBLE value.
STATUS_FOR_OUTCOME = {
    Outcome.ELIGIBLE: ApplicationStatus.ELIGIBLE,
    Outcome.INELIGIBLE: ApplicationStatus.NOT_ELIGIBLE,
    Outcome.MANUAL_REVIEW: ApplicationStatus.MANUAL_REVIEW,
}

UNVERIFIED_NOTE = (
    "This condition is not yet confirmed as university policy, so the application is sent for "
    "verification instead of being rejected."
)

# Project-defined simulated policy thresholds. These are not official KLE Tech policy.
PROJECT_ELIGIBILITY_MIN_CGPA = 5.00
PROJECT_POLICY_BASIS = "Project-defined simulated policy (not official KLE Tech policy)"


@dataclass(frozen=True)
class RuleConfig:
    code: str  # which implementation below to run
    on_fail: Outcome  # outcome when the rule fails (INELIGIBLE only takes effect if verified)
    verified: bool  # True only once the condition is confirmed against official university policy
    basis: str  # where the rule comes from (shown to maintainers, not students)


# Messages from an implementation: (text, always_verify). always_verify=True means "this is uncertainty,
# send to MANUAL_REVIEW" regardless of the rule's on_fail.
Failure = tuple[str, bool]


def _documents_by_category(app: Application) -> dict[str, list]:
    """The files judged by the rules, grouped by upload slot. A ZIP counts through the files extracted from it (its members), so
    a bundle is judged file by file; the ZIP's own container row is not a document to read."""
    from app.services.ocr import processable_documents  # local import: ocr imports models only, keep this module light

    grouped: dict[str, list] = {}
    for d in processable_documents(app):
        if d.document_category:
            grouped.setdefault(d.document_category, []).append(d)
    return grouped


def _where(label: str, doc) -> str:
    return label if doc.parent_document_id is None else f"{label} ({doc.original_filename})"


def _rule_required_documents(app: Application, student: Student) -> list[Failure]:
    spec = get_request_type(app.document_type.code)
    if spec is None:
        return [("This document type has no online requirements configured.", True)]
    have = {d.document_category for d in app.documents if d.document_category}
    if not have and app.documents:
        return [("This application was submitted before document slots were recorded, so its files "
                 "cannot be matched to the required documents.", True)]
    missing = [d["label"] for d in spec["documents"] if d["required"] and d["code"] not in have]
    return [(f"Required document not provided: {label}.", False) for label in missing]


def _readable(doc) -> bool:
    return doc.ocr_result is not None and doc.ocr_result.status == "SUCCESS"


def _rule_usn_on_documents(app: Application, student: Student) -> list[Failure]:
    """USN check on the slots whose documents normally show it. Per slot (a ZIP slot has many files): a file that could not be
    read, or that shows a DIFFERENT USN (even next to the right one), needs a person; if no readable file shows the student's USN
    that also needs a person. Never a rejection."""
    out: list[Failure] = []
    mine = normalize_usn(student.usn)
    for category, docs in _documents_by_category(app).items():
        spec = document_spec(app.document_type.code, category)
        if not spec or not spec.get("expects_usn"):
            continue
        label = spec["label"]
        found_mine = False
        text_seen = False
        for doc in docs:
            if not _readable(doc):
                out.append((f"'{_where(label, doc)}' has not been read successfully yet.", True))
                continue
            fields = doc.ocr_result.extracted_fields or {}
            if not fields.get("word_count"):
                out.append((f"No readable text was found in '{_where(label, doc)}'.", True))
                continue
            text_seen = True
            usns = [normalize_usn(u) for u in fields.get("detected_usns") or []]
            others = [u for u in usns if u != mine]
            if others:
                out.append((f"'{_where(label, doc)}' shows a USN that differs from the one on your student record "
                            f"({', '.join(others)}); a person needs to check the document.", True))
            found_mine = found_mine or mine in usns
        if text_seen and not found_mine and not any(" differs " in m for m, _ in out[-len(docs):]):
            out.append((f"Your USN could not be found in '{label}'; a person needs to check the document.", True))
    return out


def _same_name(a: str, b: str) -> bool:
    def tokens(x: str) -> set[str]:
        return set(re.sub(r"[^a-z ]", " ", x.lower()).split())
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return True  # nothing to compare
    return ta <= tb or tb <= ta or SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio() >= 0.8


def _rule_record_consistency(app: Application, student: Student) -> list[Failure]:
    """Values READ from a document are compared with the student's record; a difference is CONFLICTING information and goes to a
    person (never an automatic rejection, and never because OCR confidence is low). Only values actually found are compared;
    a document that states an earlier semester is not compared on CGPA/backlogs (those legitimately change over time)."""
    out: list[Failure] = []
    for category, docs in _documents_by_category(app).items():
        spec = document_spec(app.document_type.code, category)
        label = spec["label"] if spec else category
        for doc in docs:
            if not _readable(doc):
                continue
            f = doc.ocr_result.extracted_fields or {}
            where = _where(label, doc)
            if f.get("student_name") and not _same_name(f["student_name"], student.full_name):
                out.append((f"'{where}' shows the name “{f['student_name']}”, which does not match the name on your student record; "
                            "a person needs to check the document.", True))
            historic = f.get("semester") is not None and f["semester"] < student.semester
            if f.get("cgpa") is not None and not historic and abs(f["cgpa"] - float(student.cgpa)) > 0.01:
                out.append((f"'{where}' shows a CGPA of {f['cgpa']:.2f}, which differs from {float(student.cgpa):.2f} on your student record; "
                            "a person needs to check the document.", True))
            if f.get("backlog_count") is not None and not historic and f["backlog_count"] != student.backlog_count:
                out.append((f"'{where}' shows {f['backlog_count']} backlog(s), which differs from {student.backlog_count} on your student record; "
                            "a person needs to check the document.", True))
    return out


def _rule_fee_clear(app: Application, student: Student) -> list[Failure]:
    if student.fee_status == "CLEAR":
        return []
    return [("Fee dues are pending on your record.", False)]


def _rule_no_backlogs(app: Application, student: Student) -> list[Failure]:
    if student.backlog_count == 0:
        return []
    return [(f"Your record shows {student.backlog_count} backlog(s); a certificate can be issued only with 0.", False)]


def _rule_programme_completed(app: Application, student: Student) -> list[Failure]:
    if student.semester == 8:
        return []
    return [(f"Your record shows semester {student.semester}; programme completion requires semester 8.", False)]


def _rule_min_cgpa(app: Application, student: Student) -> list[Failure]:
    cgpa = float(student.cgpa)
    if cgpa >= PROJECT_ELIGIBILITY_MIN_CGPA:
        return []
    return [(f"Your record shows CGPA {cgpa:.2f}; a certificate requires CGPA {PROJECT_ELIGIBILITY_MIN_CGPA:.2f} or higher.", False)]


RULE_IMPLEMENTATIONS = {
    "required_documents": _rule_required_documents,
    "usn_on_documents": _rule_usn_on_documents,
    "record_consistency": _rule_record_consistency,
    "fee_clear": _rule_fee_clear,
    "no_backlogs": _rule_no_backlogs,
    "programme_completed": _rule_programme_completed,
    "min_cgpa": _rule_min_cgpa,
}

# ---- POLICY: edit this to change the rules (no engine change needed) --------------------------------------
_REQUIRED_DOCS = RuleConfig(
    "required_documents", Outcome.INELIGIBLE, verified=False,
    basis="Portal submission requirement; the per-type document lists themselves are provisional (see request_types.py).",
)
_USN_CHECK = RuleConfig(
    "usn_on_documents", Outcome.MANUAL_REVIEW, verified=True,
    basis="Verification of uploaded documents against the student's record; never a rejection.",
)

_CONSISTENCY = RuleConfig(
    "record_consistency", Outcome.MANUAL_REVIEW, verified=True,
    basis="Values read from documents are compared with the student's record; conflicts go to a person, never to rejection.",
)

COMMON_RULES: list[RuleConfig] = [_REQUIRED_DOCS, _USN_CHECK, _CONSISTENCY]

_FEE_CLEAR = RuleConfig(
    "fee_clear", Outcome.INELIGIBLE, verified=True, basis=PROJECT_POLICY_BASIS,
)
_NO_BACKLOGS = RuleConfig(
    "no_backlogs", Outcome.INELIGIBLE, verified=True, basis=PROJECT_POLICY_BASIS,
)
_PROGRAMME_COMPLETED = RuleConfig(
    "programme_completed", Outcome.INELIGIBLE, verified=True, basis=PROJECT_POLICY_BASIS,
)
_MIN_CGPA = RuleConfig(
    "min_cgpa", Outcome.INELIGIBLE, verified=True, basis=PROJECT_POLICY_BASIS,
)

# One explicit entry per 11 application types. Project thresholds and the four completion
# certificate rules are project-defined, not official KLE Tech policy.
RULES_BY_DOCUMENT_TYPE: dict[str, list[RuleConfig]] = {
    "MIGRATION_CERTIFICATE": [_FEE_CLEAR, _NO_BACKLOGS, _PROGRAMME_COMPLETED, _MIN_CGPA],
    "PROVISIONAL_DEGREE_CERTIFICATE": [_FEE_CLEAR, _NO_BACKLOGS, _PROGRAMME_COMPLETED, _MIN_CGPA],
    "NAME_CORRECTION_GRADE_CARD": [_FEE_CLEAR],
    "NAME_CORRECTION_DEGREE_CERTIFICATE": [_FEE_CLEAR, _NO_BACKLOGS, _PROGRAMME_COMPLETED, _MIN_CGPA],
    "DUPLICATE_GRADE_CARD": [_FEE_CLEAR],
    "DUPLICATE_DEGREE_CERTIFICATE": [_FEE_CLEAR, _NO_BACKLOGS, _PROGRAMME_COMPLETED, _MIN_CGPA],
    "PHD_COURSEWORK_COMPLETION": [_FEE_CLEAR],
    "DUPLICATE_HALL_TICKET": [_FEE_CLEAR],
    "TRANSCRIPT": [_FEE_CLEAR],
    "MPC_FORM": [],
    "OTHER_FORMS": [],
}
# -----------------------------------------------------------------------------------------------------------


@dataclass
class EligibilityOutcome:
    outcome: Outcome
    reasons: list[dict]  # {code, outcome, message, verified}; empty when ELIGIBLE
    checks: list[str]  # codes of every rule that was run

    @property
    def eligible(self) -> bool:
        return self.outcome == Outcome.ELIGIBLE


def evaluate(application: Application, student: Student) -> EligibilityOutcome:
    """Run every rule configured for this application's request type. Raises KeyError only for a code with no configured rules (a configuration error caught by a test)."""
    code = application.document_type.code
    if code not in RULES_BY_DOCUMENT_TYPE:  # fail loudly: a type without an entry must not silently skip its rules
        raise KeyError(f"No eligibility rules are configured for '{code}'.")
    rules = COMMON_RULES + RULES_BY_DOCUMENT_TYPE[code]
    reasons: list[dict] = []
    for rule in rules:
        for message, always_verify in RULE_IMPLEMENTATIONS[rule.code](application, student):
            effective = Outcome.MANUAL_REVIEW if always_verify else rule.on_fail
            if effective == Outcome.INELIGIBLE and not rule.verified:
                effective = Outcome.MANUAL_REVIEW  # never reject on an unverified rule
                message = f"{message} {UNVERIFIED_NOTE}"
            reasons.append(
                {"code": rule.code, "outcome": effective.value, "message": message, "verified": rule.verified}
            )
    if any(r["outcome"] == Outcome.INELIGIBLE for r in reasons):
        outcome = Outcome.INELIGIBLE
    elif reasons:
        outcome = Outcome.MANUAL_REVIEW
    else:
        outcome = Outcome.ELIGIBLE
    return EligibilityOutcome(outcome, reasons, [r.code for r in rules])


def run_eligibility_for_application(
    db: Session, application: Application, student: Student, changed_by: int | None = None
) -> Application:
    """Evaluate, store the structured result, and record the new status via set_status()."""
    result = evaluate(application, student)
    status = STATUS_FOR_OUTCOME[result.outcome]
    if result.outcome == Outcome.ELIGIBLE:
        note = "Eligible: all automatic checks passed."
    elif result.outcome == Outcome.MANUAL_REVIEW:
        note = "Needs verification: " + "; ".join(r["message"] for r in result.reasons)
    else:
        note = "; ".join(r["message"] for r in result.reasons)

    spec = get_request_type(application.document_type.code) or {}
    application.eligibility_result = {
        "outcome": result.outcome.value,
        "reasons": result.reasons,
        "checks": result.checks,
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "eligibility_verified": bool(spec.get("eligibility_verified", False)),
        "fee_verified": bool(spec.get("fee_verified", False)),
    }

    from app.services.applications import set_status  # local import: avoids a circular import

    set_status(db, application, status, changed_by=changed_by, note=note)
    db.commit()
    db.refresh(application)
    return application


def payment_block_reason(application: Application) -> str | None:
    """None if payment may start/retry; otherwise the reason it may not.

    Payment needs BOTH the right status AND a stored eligibility decision of ELIGIBLE. An older
    application with no stored decision (decided under the former placeholder rules) must be
    re-evaluated first. Ownership is enforced by the caller loading the application per student.
    """
    status = application.status
    if status not in (ApplicationStatus.ELIGIBLE.value, ApplicationStatus.PAYMENT_PENDING.value):
        if status == ApplicationStatus.MANUAL_REVIEW.value:
            return "This application needs verification before payment can be made."
        if status == ApplicationStatus.NOT_ELIGIBLE.value:
            return "This application is not eligible, so payment is not available."
        return (f"Cannot start payment on an application with status '{status}'. "
                "The application must be ELIGIBLE first.")
    result = application.eligibility_result
    if not result or result.get("outcome") != Outcome.ELIGIBLE.value:
        return "This application has no confirmed eligibility decision; it must be re-checked before payment."
    return None
