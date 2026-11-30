# Delivery address, postal tracking and payment acknowledgement

## Postal address
Collected only when the student chooses "By post" (the same choice that adds the postal charge). Fields: recipient name, address
line 1, line 2 (optional), city, state/province, postal/ZIP code, country, contact number. The country must agree with the chosen delivery
destination (India / Abroad).
Formats are **not** assumed to be the same everywhere: for **India** the PIN must be 6 digits (not starting with 0), a state is required and the
contact number must be a 10-digit Indian mobile (`+91`, `91`, `0` prefixes accepted, stored as `+91XXXXXXXXXX`). For **any other country** the postal
code is optional and free-form (letters, digits, spaces, hyphens; some countries have none) and the contact number is an international number
with country code. Control characters are refused; whitespace is tidied.
**Privacy:** the address is stored in its own column (`applications.delivery_address`), never in `form_data`, so it is not in application lists,
the admin queue, generated certificates or the acknowledgement. It is returned only by the application's own detail view (to the owner) and the
admin detail view. It is not logged. (Phase 5 exports must leave it out unless an explicit, authorised export needs it.)

## Postal tracking (admin-entered)
There is **no courier integration**: nothing is fetched or updated automatically; what an administrator saves is the source of truth.
An administrator records provider, tracking ID, dispatch date, status, internal remarks and an optional tracking link, for a postal
application whose document is ready (VERIFIED or DOCUMENT_GENERATED). Statuses: NOT_DISPATCHED, READY_FOR_DISPATCH, DISPATCHED, IN_TRANSIT,
OUT_FOR_DELIVERY, DELIVERED, DELIVERY_FAILED, RETURNED, with guarded transitions (DELIVERED and RETURNED are final). From DISPATCHED onwards provider,
tracking ID and dispatch date are required. Every saved change adds a timestamped history row (who, when, status).
The link must be a public `https://` address of a named host (no `javascript:`/`data:`, no credentials, no IP or localhost hosts); it is checked when
saved and again before being shown. The student sees status, provider, tracking ID, dispatch date, history and the link, or "Not dispatched yet"; they do
**not** see internal remarks or administrator identities.

## Payment acknowledgement PDF
`GET /api/applications/{id}/payment-acknowledgement` (owner) and `GET /api/admin/applications/{id}/payment-acknowledgement` (admin). Only for a confirmed
(SUCCESS) payment, otherwise 409. Generated on demand from the stored records; nothing is stored and no payment record is created or changed, so repeated downloads
give the same content. It shows university/portal name, student name and USN, application ID/type and submission date, the stored transaction ID and payment date/time,
transcript copies (transcripts), document charge, postal charge, total paid, payment status and delivery destination. The itemised lines are shown only if the stored
pricing snapshot agrees with the recorded amount (otherwise just the recorded total). Sandbox payments are labelled **SANDBOX / TEST PAYMENT**. It states that it is not a
tax invoice and not an official university receipt.
