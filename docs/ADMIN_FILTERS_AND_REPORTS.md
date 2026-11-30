# Admin filters, sorting and Excel reports (Phase 5)

## Endpoints (all admin-only: no token 401, student 403)
| Method / path | What it does |
|---|---|
| `GET /api/admin/applications` | Filtered, sorted, paged list. Returns `items`, `total`, `page`, `page_size`, `pages`, `sort`, `direction`, `filters`. |
| `GET /api/admin/applications/filter-options` | Choices for every filter and the allowed sort fields. |
| `GET /api/admin/reports/applications/preview` | Count of applications a report would hold (nothing generated, nothing logged). |
| `GET /api/admin/reports/applications` | The `.xlsx` report. Recorded in the audit log. |

### Filters (query parameters, all optional, combined with AND)
`type` (e.g. `TRANSCRIPT`, `MIGRATION_CERTIFICATE`, `DUPLICATE_GRADE_CARD`, `PROVISIONAL_DEGREE_CERTIFICATE`, ...every supported type), `application_id`,
`usn` and `student_name` (case-insensitive *contains*; `%` and `_` are literal), `status`, `eligibility`, `payment_status`, `refund_status`,
`submitted_from`, `submitted_to` (inclusive IST days), `delivery_destination` (`India`/`Abroad`), `postal_status`.
Unknown values are refused with 422, never ignored.

Derived values: **payment** = SUCCESS if any successful payment, else the latest attempt (PENDING/FAILED), else NOT_STARTED. **refund** = the refund record's status, else NOT_APPLICABLE.
**eligibility** = stored outcome (ELIGIBLE/INELIGIBLE/MANUAL_REVIEW) or NOT_CHECKED. **delivery destination** applies to "By post" applications only.
**postal status** = the recorded tracking status; otherwise NOT_DISPATCHED for a by-post application whose document is ready (VERIFIED / DOCUMENT_GENERATED).

### Sorting and paging
`sort` is one of `submitted_at` (default), `id`, `status`, `type`, `student_name`, `usn`, `amount`, `updated_at`; `direction` `asc`/`desc` (default desc). Anything else is 422.
Ties break by id; missing amounts sort last. `page` (>=1) and `page_size` (1-100, default 25); a page past the end returns the last page. The database filters, sorts, counts and pages.

## Excel report
Parameters: the same filters, plus `period` = `daily` (`day`), `monthly` (`year`,`month`), `quarterly` (`year`,`quarter` 1-4), `annual` (`year`) or `custom`
(`submitted_from`/`submitted_to`, either may be omitted; no period = all dates). A period cannot be combined with a custom range. `sort`/`direction` set the row order.
Quarters are calendar quarters (Q1 Jan-Mar ... Q4 Oct-Dec); *annual* is the calendar year 1 Jan - 31 Dec.

**Time zone: IST (UTC+05:30).** A day is 00:00 IST to 00:00 IST the next day; end dates are inclusive. Times in the workbook are IST wall-clock times.

Workbook: **Summary** (generation time, period, filters applied, totals: approved = verified or document ready; rejected; pending = still in progress; additional documents required;
not eligible; confirmed payments count and amount; refund count/amount per status; India / Abroad by-post counts; status breakdown) and **Detailed Applications**
(one row per matching application: ID, name, USN, e-mail, type, submission date, status, eligibility, transaction ID, payment status/amount/mode, refund status/amount,
transcript copies, document/postal/total charge, delivery destination, courier, tracking ID, dispatch date, delivery status). The Summary is computed from the same rows as the Detailed sheet.
All matching applications are exported (not a page). If more than `REPORT_MAX_ROWS` (default 20000) match, the request is refused with 422 rather than cut short. No match gives a clean workbook saying so.

Sandbox payments/refunds are labelled as test records: no real money moved.

**Safety:** text cells that could be read as formulas (start with `= + - @`, tab or line break) are prefixed with `'` and stored as strings; characters XML cannot hold are removed.
The delivery address, internal tracking remarks and document text are never included. Each download is stored in `admin_audit_log` (admin, time, period, filters, row count; no student data).

## Setup
`pip install -r backend/requirements.txt` (adds `openpyxl==3.1.5`), then `alembic upgrade head` (migration `b9d4f1a7c2e5`, one new table). Optional env: `REPORT_MAX_ROWS`.
