# PHASE 6 STATUS — Admin Dashboard

Verified state of `PHASE_6_COMPLETE.zip` (Sessions 6.1 + 6.2). Anything not tested is marked **"Not tested because: …"**.

## 1. Phase Goal
Give an administrator one place to see what needs attention, powered by the three Phase 5 models: a work queue, risk-flagged
applications, anomalous payments, a demand/turnaround forecast and basic analytics. **Read-only decision support** — approve/reject
and document generation are Phase 7.

## 2. What Was Completed
* **6.1 Backend:** five admin-only endpoints under `/api/admin`, a service that rebuilds the models' training-time features from live
  rows, an admin bootstrap script. No schema change.
* **6.2 Frontend:** `/admin` dashboard (5 independent sections), a server-verified admin route guard, role-aware sign-in redirect and nav.
* README Appendix G; 33 new backend tests; headless-browser walk-through of the whole flow.

## 3. Files Created
* `backend/app/api/routes/admin.py` — the five endpoints (one router-level `require_admin` guard covers all of them)
* `backend/app/services/admin_insights.py` — feature builders, model calls, aggregates
* `backend/app/db/create_admin.py` — `python -m app.db.create_admin --email …` (password prompt or `ADMIN_PASSWORD`)
* `backend/tests/test_admin.py` — 33 tests
* `frontend/app/admin/page.js` — the dashboard
* `frontend/lib/useRequireAdmin.js` — asks the server (`/api/auth/me`) who the user is before rendering anything

## 4. Files Modified
* `backend/app/main.py` — registers the admin router
* `frontend/lib/auth.js` — adds `getRole()` (reads the token claim; UX only, not a security check)
* `frontend/lib/useRequireAuth.js` — student pages send an admin to `/admin`
* `frontend/app/login/page.js` — admins land on `/admin`, students on `/dashboard`
* `frontend/app/nav-bar.js` — admin nav ("Admin dashboard", label "Administration"); student nav unchanged
* `frontend/app/globals.css` — admin dashboard styles appended
* `README.md` — status note updated, Appendix G added

Unchanged on purpose: authentication backend, `require_admin`, database config, migrations, the three ML modules, all student pages.

## 5. Current Project Structure
Unchanged apart from the files above (`backend/`, `frontend/`, `ml/`, `scripts/`, `compose.yaml`, `README.md`, `.env.example`).
`frontend/public/` exists for the logo (see Known Issues).

## 6. Database Changes
**None.** No migration. Admin access reuses `users.role = 'admin'`.

## 7. APIs/Endpoints Added (all admin-only: student → 403, no/invalid token → 401)
| Endpoint | Purpose |
|---|---|
| `GET /api/admin/overview` | counts by status/type, payments, 14-day submissions, headline totals |
| `GET /api/admin/applications/pending?sort=oldest\|risk` | work queue with risk + expected TAT + payment-anomaly flag |
| `GET /api/admin/applications/flagged` | queued applications at/above the risk threshold |
| `GET /api/admin/transactions/anomalies[?include_normal=true]` | flagged (or all) payment attempts with score, threshold, rule flags |
| `GET /api/admin/forecast` | day-ahead demand per document type + expected-TAT summary of the queue |

**Queue definition:** status `PAYMENT_COMPLETED`, `UNDER_REVIEW` (reserved for Phase 7) or `MANUAL_REVIEW`.
**Risk is scored only for `PAYMENT_COMPLETED`/`UNDER_REVIEW`** (the model's training population: rule-passing, paid); `MANUAL_REVIEW` items show "Not scored".

## 8. Features Currently Working (all verified, see §9)
Admin bootstrap · admin/student/anonymous access control on API **and** pages · queue with risk, expected TAT and payment flag · queue sort
(oldest / highest risk) · risk-flagged list · anomalous-payment list with reasons · forecast with caveats · analytics (bars, 14-day chart, payments) ·
role-aware login redirect and nav · admin bounced from student pages · refresh · phone width.

## 9. Testing Performed
* **Backend, full suite, clean database:** 249 passed, 1 failed. The 1 failure is `test_eligibility::test_usn_on_a_different_student_goes_to_manual_review`,
  **pre-existing** (fails identically before any Phase 6 edit): this sandbox's Tesseract reads `01FE23BEC001` as `01FE23BECO0O1`. Environmental, unrelated to Phase 6.
* **New admin tests (33):** access control on every endpoint; queue membership across all statuses; risk equals a direct model call; "not scored" rule; sort;
  flagged = pending ≥ threshold; 14-day review lag, ambiguous/failed OCR handling; anomaly features checked against **hand-calculated** values; endpoint score equals
  direct model call; amount-mismatch rule; forecast equals the model and its date equals history-end + 1; overview counts move by exactly what was added;
  `create_admin` rules (short password, student email refused, reset).
* **Tests can fail (mutation check):** deliberately changing the 14-day lag, the queue statuses and the first-attempt sentinel each made the matching test fail; file restored byte-for-byte.
* **Numbers trace to the models:** risk #259 (0.3254) and anomaly txn 52 (score 0.704811) recomputed from raw SQL rows and called on `ml.*` directly — identical to the endpoints.
* **Real-flow scenarios** (register → upload → OCR → eligibility → payment over HTTP): normal case 2% risk; CGPA-mismatch case 33% (flag threshold 28%) → flagged;
  four rapid payment failures then success and three duplicate paid requests → 3 of 10 attempts flagged; wrong-USN case → "needs verification", not scored;
  eligible-but-unpaid case → correctly absent from the queue. Forecast: 25.6 applications expected for 1 Sep 2026; queue turnaround ≈ 16.4 h.
* **Browser walk-through (headless Chrome, 35 checks, passed twice — dev DB and clean room):** anonymous → `/login`; forged admin token → rejected, cleared, `/login`; a real student
  visiting `/admin` is sent to `/dashboard`, renders no admin content and **never requests any `/api/admin/` data**; the same student token gets 403 on all five endpoints;
  admin lands on `/admin`; every number on screen equals the API's; sort toggle; refresh; admin bounced from `/dashboard` and `/apply`; no sideways page scroll at 390 px; no console errors; sign-out.
  A bug found by this run and fixed: eligibility reasons are objects (`{code,message,…}`), not strings — rendering them crashed the page. A test now pins that shape.
* **Clean-room check:** checkpoint unzipped to a fresh directory, new virtualenv, `npm ci`, production build, brand-new empty database (migrate → seed → create admin) → backend suite 248 passed
  with 2 failing, then the browser walk-through 35/35. The 2nd failure (`test_admin_account_cannot_use_student_endpoints`) was caused by my own script creating `admin@example.com` before the suite (that
  existing test inserts the same email); with that row removed it passes — rechecked. So: effectively 249 passed + the 1 pre-existing OCR failure.
* **Frontend:** production build passes. `npm test` (USN, 4 tests) unchanged this phase; last run 4/4.
* **Not tested because: no Docker in the sandbox** — `docker compose up --build` was not run for Phase 6. The clean-room used a fresh venv/DB instead, which does not exercise the images.
* **Not tested because: no large dataset** — dashboard timing/scaling measured only with ≤ 10 applications.

## 10. Known Issues
1. **Demand forecast is not live.** The model only forecasts the day after its *simulated* history (31 Aug 2026 → 1 Sep 2026), far from today. The page says so; live-DB forecasting would need a different design.
2. **Risk inputs the portal does not store** (`is_alumni`, `past_fee_delays_12m`) use the model's default; the page lists them. Scores use the student's *current* CGPA/backlogs (no submission-time snapshot).
3. **OCR CGPA rule:** exactly one distinct CGPA-like figure across documents is used; none or several → treated as "none detected" (picking the closest would hide a mismatch).
4. **"Needed manual review" for history features** is approximated by "status history contains MANUAL_REVIEW/UNDER_REVIEW" (the simulation's label has no live equivalent).
5. **Anomaly model is per-attempt:** in the rapid-retry case the 4th and 5th attempts were flagged, the 2nd and 3rd were not. Reported as is; nothing is blocked.
6. **Expected turnaround barely varies on a small database** (16.0–16.5 h across all 7 queued items); it reflects training-time patterns, not a live service level.
7. **Campus-time assumption:** the TAT model's calendar features use IST (UTC+5:30), as the simulation used campus-local times.
8. **Performance:** every request recomputes scores from all rows (no caching; the five calls each rebuild data). Fine at prototype size; needs caching or SQL aggregation for volume.
9. **Admin page code is downloadable** (static Next page). For non-admins it renders nothing and requests nothing (tested); all data is protected by the API.
10. **Phones:** wide tables scroll sideways inside their own box rather than reflowing.
11. Carried over from the UI task: `frontend/public/kle-logo.png` has **not been supplied** (a "KLE" mark is shown); the apply form's "not submitted" banner persists after fixing fields (pre-existing behaviour).
12. Eligibility policy currently has **no fee-clearance rule**, so fee-DUE students pass eligibility (a policy fact, not a Phase 6 defect).

## 11. Important Decisions
* Reuse Phase 5's `require_admin`; guard the whole router once rather than per endpoint.
* Compute features with the **training-time definitions** (from `ml/prepare.py`) and report any input that had to be defaulted, rather than hiding gaps.
* Do not score what the model never saw (needs-verification applications) — show "Not scored".
* Forecast labelled with its simulated basis instead of presented as live.
* The dashboard **never mutates** anything; flags are advice. Admin creation is a script, not self-registration; a student email is never converted.
* Frontend admin gate asks the server (`/api/auth/me`) rather than trusting the token's role claim.

## 12. Environment/Setup Requirements
Unchanged from Phase 5 (Python 3.12 deps in `backend/requirements.txt`, Node deps via `package-lock.json`, PostgreSQL, Tesseract + Poppler for OCR). `.env.example` has placeholders only; copy to `.env` and set real values.

## 13. How to Run This Phase
1. Start the stack as before (`docker compose up --build -d`, or backend + frontend manually per README). **Do not** add `-v`/`down -v` — that deletes your database volume.
2. Create an admin: `docker compose exec backend python -m app.db.create_admin --email you@example.com` (or run it from `backend/`).
3. Sign in on the normal sign-in page → you land on `/admin`.
4. To see it populated, register students (seeded USNs such as 01FE23BCS001) and submit/pay applications as a student; the dashboard reads the live rows.
Tests: `cd backend && python -m pytest -q` (needs a clean test database; leftover rows make some existing tests fail).

## 14. What Is NOT Implemented Yet
Approve/reject (admin review), document generation, notifications, any write action from the dashboard, caching/pagination, a live-data forecast, per-application admin detail page.

## 15. Next Phase
**Phase 7 — Admin review and document generation** (status `UNDER_REVIEW` → `VERIFIED`/`REJECTED`, document output). Not started; waiting for your go-ahead.

## 16. Handoff Instructions
Attach `PHASE_6_COMPLETE.zip` + this file. Admin data flows through `backend/app/services/admin_insights.py`; to add admin actions, add routes under the same router (they inherit the admin guard) and remember the models' inputs come from the status history, so changing statuses changes the dashboard's features. Re-run `tests/test_admin.py` after any change to status or payment logic.
