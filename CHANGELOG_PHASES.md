# Phase changelog

## Enhancement pass - eligibility, OTP, alternate email and student TAT
- USN terminology standardized; 40 fictional seeded students; project-defined eligibility rules (not official policy).
- Student login restored to password + OTP with alternate-email verification; account-security UI added.
- Student application detail adds an application-only turnaround estimate or completed elapsed time; admin TAT queue columns removed while forecast TAT endpoint remains admin-only.

## Phase 5 - Admin filtering, sorting and Excel reports (WORK IN PROGRESS: backend DB tests not yet run)
- `GET /api/admin/applications` (12 filters, allow-listed sorting, database paging, total), filter options, report preview, `.xlsx` report (Summary + Detailed Applications, IST periods, formula-injection safe, audited). Admin UI: Find applications + Excel report panel. Migration `b9d4f1a7c2e5` (audit table); `openpyxl` added; `docs/ADMIN_FILTERS_AND_REPORTS.md`.

## Phase 4 - Postal address, tracking and payment acknowledgement 
- Validated domestic/international delivery address (stored apart from form data), admin-entered postal tracking with history and validated links, student tracking view, downloadable payment acknowledgement PDF (sandbox-labelled, not an invoice/receipt). Migration `a8c3e6f1b5d7`; `docs/DELIVERY_TRACKING_AND_ACKNOWLEDGEMENT.md`.

## Phase 3 - Secure ZIP upload, OCR and eligibility verification
- ZIP members stored and tracked as individual documents; per-file OCR/embedded-text with confidence and method; labelled field extraction; bundle-aware eligibility (conflicts -> manual review); optional ClamAV hook (off by default); hardened ZIP validation (images allowed, nesting refused, content-sniffed). Migration `f7b2d5c8a914`; `docs/ZIP_UPLOAD_AND_OCR.md`.

## Phase 2 - Student email OTP sign-in
- Students sign in with password + emailed 6-digit code (5-min expiry, single use, resend cooldown, attempt limit, hourly cap, rate limits); registration no longer issues a token; admin sign-in unchanged.
- Student tokens must prove the code was verified. New table `login_otps` (migration `e3a9c1d4f6b2`), SMTP email service, two-step login page, `docs/EMAIL_OTP_SETUP.md`. 36 new backend tests, 3 new frontend tests.

## Phase 1 - Payment, pricing, refunds and additional-document resubmission
- Transcript pricing: Rs.800 first copy + Rs.500 per additional copy; postal charge (India Rs.100 / Abroad Rs.4,500) added once per application when delivery is "By post". Server-calculated, itemised, frozen as a snapshot on the application and on every payment attempt.
- Payments: unique transaction reference (SBX-...), one successful payment per application (also enforced by the database), idempotent initiate, browser amounts only compared never trusted, browser-supplied results accepted in sandbox mode only.
- Additional documents: new status `ADDITIONAL_DOCUMENTS_REQUIRED`; admin request (items + instructions) and student upload on the same application and payment; any number of cycles with full history.
- Refunds: rejecting a paid application opens a `REFUND_PENDING` record (separate from the application status); sandbox initiate/confirm workflow; `REFUNDED` only on confirmation; one refund per payment.
- Migration `d1f4a7b92c30` (additive). 93 new backend tests, 2 new frontend test cases.
- Earlier work (Phases 1-7.4 of the original build) is unchanged apart from the points above.
