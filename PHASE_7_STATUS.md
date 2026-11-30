# PHASE 7 STATUS — Admin Review and Document Generation

Verified state of `PHASE_7_COMPLETE.zip` (Sessions 7.1 + 7.2 + 7.3). Anything not tested is marked **"Not tested because: …"**.

## 1. Phase Goal
Close the loop: an administrator reviews a paid application, verifies or rejects it, and a verified application produces a real,
downloadable PDF that the student gets from their own status page.

## 2. What Was Completed
* **7.1 Review backend:** start review / approve / reject / confirm eligibility, with enforced transitions, row locking, required rejection reason and a real audit trail.
* **7.2 Document generation:** four PDF templates, a `generated_documents` table, atomic generation, authenticated download for the owning student and preview for admins.
* **7.3 Frontend:** admin review panel, student download card, rejection reason, live status tracking, corrected student-page wording, one continuous end-to-end browser test.
* README Appendix H; 109 new backend tests; clean-room verification.

## 3. Files Created
* `backend/app/services/review.py` — allowed transitions, locking, notes, admin detail view
* `backend/app/services/documents.py` — document content, PDF rendering, storage
* `backend/app/models/generated_document.py` — `GeneratedDocument`
* `backend/alembic/versions/20261024_9a4e2c7d1f05_add_generated_documents.py` — new table (additive)
* `backend/tests/test_review.py` (76 tests), `backend/tests/test_documents.py` (33 tests)
* `frontend/app/admin/ReviewPanel.js` — the review panel

## 4. Files Modified
* `backend/app/api/routes/admin.py` — review actions, detail, uploaded-file view, generate, preview
* `backend/app/api/routes/applications.py` — student `GET /{id}/document`; re-evaluation refused after an admin confirmation (409)
* `backend/app/services/admin_insights.py` — queue includes VERIFIED, per-item `actions`; "needed review" history proxy fixed (see §10.8)
* `backend/app/services/applications.py`, `backend/app/models/application.py`, `backend/app/models/__init__.py`, `backend/app/schemas/application.py` — `generated_document` relationship and schema field
* `backend/requirements.txt` — `reportlab==5.1.0`
* `backend/tests/test_admin.py` — queue and history-feature tests updated for Phase 7
* `frontend/app/admin/page.js` — Review button/column, review panel wiring, narrower table padding
* `frontend/app/applications/[id]/page.js` — status wording, rejection reason, document card, polling, admin-confirmed wording
* `frontend/lib/api.js` — authenticated file download/open helpers
* `frontend/app/globals.css` — review panel, document card, table fixes
* `README.md` — status note, Appendix H

Unchanged on purpose: authentication, `set_status()`, the payment gate (`payment_block_reason`), eligibility rules, OCR, the three ML modules, existing migrations.

## 5. Current Project Structure
As Phase 6 plus the files above. Generated PDFs are written to `UPLOAD_DIR/<application_id>/document-<random>.pdf` (the same upload volume; never a public path).

## 6. Database Changes
One migration, **additive only**: new table `generated_documents` (`application_id` unique FK with cascade, `stored_path`, `filename`, `content_type`, `size_bytes`, `reference_number`, `generated_at`, `generated_by` FK users). Verified: upgrade → downgrade → upgrade, and from an empty database in the clean-room. Existing tables and rows are untouched (`applications.approved_at`, which already existed, is now filled on approval).

## 7. APIs/Endpoints Added
Admin-only (student 403, no token 401):
| Endpoint | Effect |
|---|---|
| `GET /api/admin/applications/{id}` | student record, request details, files + OCR, history (with actor role), allowed actions |
| `POST …/{id}/start-review` | PAYMENT_COMPLETED → UNDER_REVIEW |
| `POST …/{id}/approve` | UNDER_REVIEW → VERIFIED (note optional) |
| `POST …/{id}/reject` | UNDER_REVIEW or MANUAL_REVIEW → REJECTED (reason ≥ 5 characters, shown to the student) |
| `POST …/{id}/confirm-eligibility` | MANUAL_REVIEW → ELIGIBLE (the student may then pay) |
| `POST …/{id}/generate-document` | VERIFIED → DOCUMENT_GENERATED |
| `GET …/{id}/documents/{doc_id}/file` | stream a student's uploaded file (inline, nosniff, path-confined) |
| `GET …/{id}/document` | preview the generated PDF |

Student: `GET /api/applications/{id}/document` (owner only, only while DOCUMENT_GENERATED, attachment). `GET /api/applications/{id}` now includes `generated_document` (`filename`, `reference_number`, `size_bytes`, `generated_at`; never the storage path).

## 8. Features Currently Working
The full workflow (§9), rejection with a visible reason, manual-review confirmation, live tracking on the student page, admin file viewing, PDF preview/download, access control on every new route.

## 9. Testing Performed
* **Backend, full suite, clean database:** 358 passed, 1 failed (359 total; Phase 6 had 250). The 1 failure is the **pre-existing** `test_eligibility::test_usn_on_a_different_student_goes_to_manual_review` (this sandbox's Tesseract reads `01FE23BEC001` as `01FE23BECO0O1`); unrelated to Phase 7.
* **Review tests (76):** every one of the 11 statuses × 4 actions checked against the transition table (illegal = 409 and nothing written); full real trail for an approval and a rejection (statuses, acting admin id, notes, `approved_at`); the student's own API shows the outcome and the reason and never exposes admin ids; rejection reason rules (none/blank/short/over-long); manual-review confirm → student can pay, student cannot re-run eligibility; access control; file serving incl. path traversal and cross-application ids; **a real two-session race test** (approve vs reject at once: exactly one wins).
* **Document tests (33):** content per template; the generated file opened with `pdfinfo` (1 page, A4), text extracted with `pdftotext` (name, USN, department, title, reference, request details, disclaimer, watermark, no phone number) and **rasterised to pixels** (red header, real text, not blank); escaping of markup in user text; unsupported characters; very long text; atomicity (render failure leaves the application VERIFIED and untouched; a failure after the file is written removes the file); one document per application; owner-only download; tampered stored path never served; the document is only served in the issued state.
* **Tests can fail (mutation checks):** removing the row lock, the reason rule, the transition check, the phone-number exclusion, the status gate on generation, the orphan-file cleanup, text escaping, and the "routine review is not a problem" rule each made the matching tests fail. One mutation initially survived (the download status gate); a test was added and it is now caught.
* **Real data trail:** approve/reject performed through the API on applications created by the real student flow; the rows read back from PostgreSQL showed student actions then admin actions, each with its role.
* **Continuous browser test (headless Chrome, 47 checks, all through the UI, student and admin in separate sessions):** submit with two files → OCR → eligibility → payment → admin opens the review panel (student record, labelled request details, OCR result, opens the uploaded scan in a new tab) → start review → approve with a note → generate → admin previews the PDF → **the student's open page updated by itself after 4.7 s and 7.9 s with no refresh** → downloads `Transcript_01FE23BCS001.pdf` → the saved file is a valid one-page A4 PDF whose text has the right data and a reference matching the page; timeline shows all 8 statuses in order. Rejection path: rejecting without a reason is stopped, with a reason the student sees it prominently; no download offered; API download 404. Needs-verification path: shown unscored; admin confirms; the student's page updates, can pay, and cannot undo the confirmation by re-running eligibility (409). No console errors or HTTP 5xx for any of the four sessions.
* **Phase 6 regression:** Phase 6 dashboard browser test 35/35. It initially caught a real regression from this phase (see §11).
* **Clean-room (final code):** checkpoint unzipped to a fresh directory, new virtualenv (reportlab installed from the pinned requirements), `npm ci`, production build, brand-new empty database → migrations from scratch (including the new one) → seeds → backend suite 358 passed / 1 pre-existing failure → admin created → the 47-check browser test passed.
* **Student-page check from the guide:** the existing stepper, status pill and timeline did reflect the new statuses and admin notes without change. It also had text that became wrong (payment card said review is "not part of this prototype yet", a stale "we're now processing" banner, rejection reason only on the timeline); those were fixed in 7.3.
* **Not tested because: no Docker in the sandbox** — `docker compose up --build` was not run for Phase 7 (the entrypoint runs `alembic upgrade head`, which was verified separately).
* **Not tested because: not feasible here** — true multi-process concurrency beyond the two-session test; PDFs with non-Latin text (they print `?`); very large numbers of applications.

## 10. Known Issues
1. **Student updates are polling, not push:** every 8 s while waiting on an administrator, paused while the tab is hidden. Admin dashboards do not auto-refresh (Refresh button).
2. **One document per application, no re-issue or revoke.** If the data on a generated PDF is wrong there is no admin path to correct it. DOCUMENT_GENERATED and REJECTED are terminal.
3. **Notes are student-visible** (approval notes too). The box says so.
4. **Rejection after payment: no refunds.** Payments are sandbox only; the student page says refunds are not processed.
5. **PDF scope:** the document states only what the records hold (no course-wise grades — it says so); signature/seal are labelled placeholders; Latin-1 text only (other characters print as `?`); no QR/hash/digital signature (out of scope per the guide). Every page is marked SAMPLE / not official.
6. **Files live on local disk** (the `uploads` volume) with no backup or cleanup of old PDFs.
7. **Admin identity:** the database records which admin acted (`changed_by`); the screens show only the role ("Administrator").
8. **Fixed during this phase (Phase 6 logic corrected):** the risk model's "prior manual review" feature was approximated as "history contains MANUAL_REVIEW or UNDER_REVIEW". Now that every paid application passes through UNDER_REVIEW, that would have marked every earlier application and inflated risk for repeat applicants. It now counts MANUAL_REVIEW or REJECTED only, with a test. It is still a **proxy** for the simulation's label, not the same thing.
9. Phase 6 caveats still apply: the demand forecast is the model's simulated-history day-ahead (not live), alumni/past-fee-delay inputs are defaulted, scores are recomputed per request with no caching.
10. Carried over: `frontend/public/kle-logo.png` has not been supplied (a "KLE" mark is shown); eligibility policy has no fee-clearance rule; wide admin tables scroll sideways inside their own box on phones.

## 11. Important Decisions
* **Confirm eligibility** was added for `MANUAL_REVIEW` applications (not in the guide) because otherwise they dead-end. Payment requires both status ELIGIBLE and a stored outcome of ELIGIBLE (`payment_block_reason`), so the stored result becomes `outcome: ELIGIBLE` while the automatic verdict stays as `automatic_outcome` with its reasons, and the human decision is recorded as `admin_confirmation`. The payment gate itself was not loosened.
* **Explicit steps:** review is claimed (Start review), then decided, then the document is generated by a separate admin action, rather than approve auto-generating.
* All status changes go through the existing `set_status()`; transitions are validated in one table (`review.ACTIONS`), which also drives the buttons the UI shows.
* Verified-but-ungenerated applications stay in the admin queue so they are not forgotten.
* A student cannot re-run eligibility over an admin's confirmation (small guard in an existing student route).
* Admin file viewing was added (the admin must see what they are verifying), served inline with `nosniff` and confined to the upload folder.
* Bug found by the Phase 6 regression test: the screen-reader-only text I added to the new queue column was absolutely positioned inside a non-positioned scroll box, which widened the whole page to ~986 px on a phone. The table box is now `position: relative`.

## 12. Environment/Setup Requirements
As Phase 6 plus `reportlab==5.1.0` (pinned in `requirements.txt`; installs from PyPI) and **Poppler** (already needed for OCR; tests use `pdftotext`/`pdfinfo`/`pdftoppm`). One new migration: `alembic upgrade head` (the Docker entrypoint runs it).

## 13. How to Run This Phase
1. Update and start as before: `docker compose up --build -d` (**never** `-v` / `down -v`: that deletes the database volume). Manual setup: `pip install -r requirements.txt`, `alembic upgrade head`.
2. Create an admin if you have none: `docker compose exec backend python -m app.db.create_admin --email you@example.com`.
3. As a student: apply, upload, pay. As the admin: `/admin` → **Review** on the queue row → Start review → Approve → Generate document. The student's page shows "Document ready" with a Download PDF button.
Tests: `cd backend && python -m pytest -q` (clean test database).

## 14. What Is NOT Implemented Yet
Re-issuing/revoking a document, refunds, admin notifications/e-mail, bulk actions, search/filter/pagination in the admin queue, per-admin attribution on screen, an admin-side editor for templates, QR/hash/digital signature (out of scope).

## 15. Next Phase
**Phase 8** per `SDP_BUILD_GUIDE`. Not started; waiting for your go-ahead.

## 16. Handoff Instructions
Attach `PHASE_7_COMPLETE.zip` and this file. The single source of truth for what an admin may do is `backend/app/services/review.py` (`ACTIONS`); add a new action there, a route in `admin.py`, and it appears in the UI automatically. Status changes alter the Phase 6 model features (queue size, prior-review history), so re-run `tests/test_admin.py` and `tests/test_review.py` after touching statuses. `PHASE_6_STATUS.md` is included for history.
