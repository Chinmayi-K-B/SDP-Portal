"""Per-request-type configuration: the 11 application forms of the university's Examination Section.

THE ONE PLACE to change what each request asks for. The student portal renders its forms from this
(GET /api/request-types) and the backend validates every submission against it, so the two cannot drift.

SOURCE: the 12 screenshots of the university's online application page (Session 7.4 spec). Field names, order, upload
slots and the fee texts come from there. Items the screenshots did not show or showed unreadably are PROVISIONAL and are
flagged in the data, never presented to students as policy:
  fields_verified: True      the fields were read from the official forms
  fee_verified:   bool       False while the fee (or the way the number of years is counted) is a guess
  eligibility_verified: False  no university eligibility rule is known for any form, so none is implemented

Field spec keys
  name, label, type, required, help, max_length, min, max, options, required_if ({"field","equals"}), must_equal,
  prefill (student column), prefill_label (for the error text), allow_future, text (for type "info"),
  table: row_select, min_rows, initial_rows, max_rows, columns[{name,label,type,options}]
Field types
  text | textarea | tel | number | select | email | decimal | date | month_year | year   entered by the student
  readonly      prefilled from the student record on the SERVER; a posted value is ignored; snapshot stored
  confirm       must equal another field (must_equal); not stored
  amount        total amount to pay, computed by the fee engine; a posted value is ignored
  amount_input  amount typed by the student (MPC / Other forms)
  address       the postal address object (recipient_name, line1, line2, city, state, postal_code, country, contact_number)
  info          display-only text
  table         repeating rows (see section 5.1 of the spec)
Document (upload slot) keys
  code, label, required, expects_usn (the document normally shows the student's USN, so OCR may check it),
  accept (extensions), help
Fee spec (see services/payments.compute_fee)
  {"kind": "flat", "amount"} | {"kind": "base_plus_years", "base", "per_year", "year_field"} |
  {"kind": "per_selected_row", "base", "per_year", "table", "date_column"} | {"kind": "per_copy", "amount", "field"} |
  {"kind": "first_plus_additional", "first", "additional", "field"}   (transcripts: first + (copies - 1) x additional) |
  {"kind": "entered", "field", "max"}
"""

from app.core.config import settings

_YEAR_MIN = 1990
TEXT_MAX_DEFAULT = 200
AMOUNT_MAX = 100000  # decision D5: a cap on the amount a student may enter on the MPC / Other forms

# ----------------------------------------------------------------------------------------------- shared blocks
_ALL = ["pdf", "zip", "jpg", "png"]  # decision D3: the university says "PDF, zipped"; images stay accepted
_PDF_OR_IMAGE = ["pdf", "jpg", "png"]
_SEMESTERS = [str(i) for i in range(1, 9)]
_MODES = ["By hand", "By post"]  # PROVISIONAL: only "By hand" is visible in the screenshots (question Q4)


def _ro(name, label, prefill, prefill_label=None):
    return {"name": name, "label": label, "type": "readonly", "prefill": prefill,
            "prefill_label": prefill_label or label.lower()}


_NAME = _ro("student_name", "Student's Name", "full_name", "name")
_GENDER = _ro("gender", "Gender", "gender")
# Internal keys stay srn/confirm_srn for compatibility with existing saved form_data.
_SRN = _ro("srn", "USN", "usn", "USN")
_PROGRAM = _ro("program", "Program", "program")
_FATHER = _ro("father_name", "Father Name", "father_name", "father's name")
_MOTHER = _ro("mother_name", "Mother Name", "mother_name", "mother's name")

# POSTAL CHARGE (Phase 1): added ONCE per application when the student chooses delivery "By post", whatever the document
# type, and never otherwise. The amounts are the university's stated charges.
POSTAL_CHARGES = {"India": 100, "Abroad": 4500}
_POSTAL_RULE = {"mode_field": "collection_mode", "when": "By post", "destination_field": "delivery_destination",
                "charges": POSTAL_CHARGES}
_DESTINATION = {"name": "delivery_destination", "label": "Delivery Destination", "type": "select",
                "options": list(POSTAL_CHARGES), "required_if": {"field": "collection_mode", "equals": "By post"},
                "help": "Needed for postal delivery: the postal charge depends on it (India Rs.100, Abroad Rs.4,500)."}

_MODE = {"name": "collection_mode", "label": "Mode of Certificate Collection", "type": "select", "required": True,
         "options": _MODES, "help": "Options provisional (not all are visible on the university page)."}
_TOTAL = {"name": "total_amount", "label": "Total Amount to Pay", "type": "amount"}
_REMARKS = {"name": "remarks", "label": "Remarks", "type": "textarea", "required": True, "max_length": 1000}
_CREDITS = {"name": "total_credits", "label": "Total Credits Earned", "type": "number", "required": True,
            "min": 1, "max": 500}
_FINAL_CGPA = {"name": "final_cgpa", "label": "Final CGPA", "type": "decimal", "required": True}
_YEAR_OF_COMPLETION = {"name": "year_of_completion", "label": "Year of Completion", "type": "year", "required": True}

_CHANGE_HELP = "Please leave blank if no correction required"
_NAME_CHANGE_FIELDS = [
    _NAME,
    {"name": "corrected_name", "label": "Student Name to be corrected", "type": "text", "required": False,
     "max_length": 150, "help": _CHANGE_HELP},
    _SRN, _FATHER,
    {"name": "corrected_father_name", "label": "Father Name change to", "type": "text", "required": False,
     "max_length": 150, "help": _CHANGE_HELP},
    _MOTHER,
    {"name": "corrected_mother_name", "label": "Mother Name change to", "type": "text", "required": False,
     "max_length": 150, "help": _CHANGE_HELP},
]
_NAME_CHANGE_RULE = {"kind": "at_least_one_change", "pairs": [
    ["corrected_name", "student_name"], ["corrected_father_name", "father_name"], ["corrected_mother_name", "mother_name"]]}

_DEGREE_FEE_INFO = {"name": "fee_info", "label": "Duplicate Degree Certificate Fees", "type": "info",
                    "text": "Fees per Duplicate Degree certificate Rs.2000 + 200 x No. of years since issue of grade card."}
_GRADE_FEE_INFO = {"name": "fee_info", "label": "Duplicate Grade Card Fees", "type": "info",
                   "text": "Fees per Duplicate Grade card Rs.300 + 100 x No. of years since issue of grade card."}


def _table(name, label, columns, *, row_select, min_rows=1, initial_rows=10, max_rows=20, help=None):
    t = {"name": name, "label": label, "type": "table", "required": True, "row_select": row_select,
         "min_rows": min_rows, "initial_rows": initial_rows, "max_rows": max_rows, "columns": columns}
    if help:
        t["help"] = help
    return t


_SEM_COL = {"name": "semester", "label": "Semester", "type": "select", "options": _SEMESTERS}
_EXAM_DATE_COL = {"name": "exam_date", "label": "Month and Year of Exam", "type": "date"}
_SGPA_COL = {"name": "sgpa", "label": "SGPA", "type": "decimal"}
_CGPA_COL = {"name": "cgpa", "label": "CGPA", "type": "decimal"}
_GRADE_ROWS = [_SEM_COL, _EXAM_DATE_COL, _SGPA_COL, _CGPA_COL]


def _doc(code, label, *, required=True, expects_usn=False, accept=None, help=None):
    d = {"code": code, "label": label, "required": required, "expects_usn": expects_usn,
         "accept": list(accept or _ALL)}
    if help:
        d["help"] = help
    return d


_DOWNLOAD_NOTE = ("The university page also asks you to download its blank application form from a Downloads section; "
                  "this portal does not host those forms yet.")

# ----------------------------------------------------------------------------------------------- the 11 forms
REQUEST_TYPES: dict[str, dict] = {
    "MIGRATION_CERTIFICATE": {
        "order": 1,
        "summary": "Certificate for students leaving to take admission at another institution.",
        "fields_verified": True, "fee_verified": True, "eligibility_verified": False,
        "abbr": "MIG",
        "instructions": [
            "Fill in all the required details.",
            "Obtain the signature of the institute where you have taken admission.",
            "Keep the duly signed application form ready for uploading.",
        ],
        "fee": {"kind": "flat", "amount": 2000},
        "fields": [
            _NAME, _GENDER, _SRN, _PROGRAM,
            {"name": "admission_date", "label": "Month and Year of Admission", "type": "date", "required": True},
            {"name": "course_status", "label": "Completed the Course or Discontinued", "type": "select",
             "required": True, "options": ["Completed", "Discontinued"],
             "help": "Only \"Completed\" is visible on the university page; \"Discontinued\" is provisional."},
            {"name": "qualifying_exam_date", "label": "Qualifying Examination Passed or Discontinued (Month & Year)",
             "type": "date", "required": True},
            {"name": "institute_address", "label": "Name and Address of the Institute where the admission is taken",
             "type": "textarea", "required": True, "max_length": 500},
            _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("supporting_documents",
                 "No Objection Certificate, Migration application form, all sem grade cards along with the degree "
                 "certificate and all necessary documents", expects_usn=True),
        ],
    },
    "PROVISIONAL_DEGREE_CERTIFICATE": {
        "order": 2,
        "summary": "Duplicate of the Provisional Degree Certificate (PDC).",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "PDC",
        "instructions": [],
        "fee": {"kind": "flat", "amount": 600},  # PROVISIONAL: low-resolution in the screenshot (Q1)
        "fields": [
            _NAME, _SRN, _PROGRAM,
            _table("grade_cards", "Grade Card Particulars", [
                _SEM_COL,
                {"name": "year", "label": "Year", "type": "year"},
                _SGPA_COL, _CGPA_COL], row_select=False),
            _CREDITS, _FINAL_CGPA, _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("supporting_documents", "No Objection Certificate and all the necessary documents", expects_usn=True),
        ],
    },
    "NAME_CORRECTION_GRADE_CARD": {
        "order": 3,
        "summary": "Correct your name (or your parents' names) in the original grade cards.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "NCG",
        "instructions": [],
        "fee": {"kind": "flat", "amount": 300},  # PROVISIONAL placeholder: no rule is visible (Q2)
        "rules": [_NAME_CHANGE_RULE],
        "fields": _NAME_CHANGE_FIELDS + [
            _table("grade_cards", "Grade particulars requesting for Name Correction", _GRADE_ROWS, row_select=True),
            _CREDITS, _FINAL_CGPA, _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("sslc_and_degree", "SSLC Marks card, Degree Certificate"),
        ],
    },
    "NAME_CORRECTION_DEGREE_CERTIFICATE": {
        "order": 4,
        "summary": "Correct your name (or your parents' names) in the original degree certificate.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "NCD",
        "instructions": [],
        "fee": {"kind": "base_plus_years", "base": 2000, "per_year": 200, "year_field": "year_of_completion"},
        "rules": [_NAME_CHANGE_RULE],
        "fields": _NAME_CHANGE_FIELDS + [
            _DEGREE_FEE_INFO, _YEAR_OF_COMPLETION, _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("sslc_and_affidavit", "SSLC Marks card, Court affidavit"),
        ],
    },
    "DUPLICATE_GRADE_CARD": {
        "order": 5,
        "summary": "Duplicate of lost or damaged grade cards.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "DGC",
        "instructions": [],
        "fee": {"kind": "per_selected_row", "base": 300, "per_year": 100, "table": "grade_cards",
                "date_column": "exam_date"},
        "fields": [
            _NAME, _SRN, _GRADE_FEE_INFO, _YEAR_OF_COMPLETION,
            _table("grade_cards", "Grade Card Particulars requesting for Duplicate", _GRADE_ROWS, row_select=True),
            _CREDITS, _FINAL_CGPA, _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("court_affidavit", "Court Affidavit"),
            _doc("police_complaint", "Police Complaint"),
        ],
    },
    "DUPLICATE_DEGREE_CERTIFICATE": {
        "order": 6,
        "summary": "Duplicate of a lost or damaged degree certificate.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "DDC",
        "instructions": [],
        "fee": {"kind": "base_plus_years", "base": 2000, "per_year": 200, "year_field": "year_of_completion"},
        "fields": [
            _NAME, _SRN, _DEGREE_FEE_INFO, _YEAR_OF_COMPLETION, _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("court_affidavit", "Court Affidavit"),
            _doc("police_complaint", "Police Complaint"),
        ],
    },
    "PHD_COURSEWORK_COMPLETION": {
        "order": 7,
        "summary": "Course Work Completion Certificate for PhD students.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "PCW",
        "instructions": [],
        "fee": {"kind": "flat", "amount": 500},  # PROVISIONAL placeholder: no rule is visible (Q2)
        "fields": [
            _NAME, _SRN, _PROGRAM,
            {"name": "registration_date", "label": "Date of Registration", "type": "date", "required": True},
            {"name": "registration_type", "label": "Type of Registration", "type": "text", "required": True,
             "max_length": 100, "help": "Options are not visible on the university page, so this is free text for now."},
            _table("courses", "Course Work Completion Details", [
                {"name": "course_code", "label": "Course Code", "type": "text"},
                {"name": "course_title", "label": "Course Title", "type": "text"},
                {"name": "course_type", "label": "Course Type", "type": "text"},
                {"name": "exam_date", "label": "Month & Year of Exam", "type": "date"},
                {"name": "grade", "label": "Grade", "type": "text"}], row_select=True),
            _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("necessary_documents", "Necessary documents"),
        ],
    },
    "DUPLICATE_HALL_TICKET": {
        "order": 8,
        "summary": "Duplicate of a hall ticket. No documents need to be uploaded.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "DHT",
        "instructions": [],
        "fee": {"kind": "flat", "amount": 500},  # PROVISIONAL: low-resolution in the screenshot (Q1)
        "fields": [
            _NAME, _GENDER, _SRN, _PROGRAM,
            {"name": "semester", "label": "Semester", "type": "select", "required": True, "options": _SEMESTERS},
            _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [],
    },
    "TRANSCRIPT": {
        "order": 9,
        "summary": "Official transcript of your academic record.",
        "fields_verified": True, "fee_verified": True, "eligibility_verified": False,
        "abbr": "TRN",
        "instructions": [
            "Fill in the details.",
            "Keep the duly signed application form ready for uploading.",
        ],
        # Phase 1: first copy Rs.800, each additional copy Rs.500 (the university's stated transcript price).
        "fee": {"kind": "first_plus_additional", "first": 800, "additional": 500, "field": "number_of_copies"},
        "fields": [
            _NAME, _SRN,
            {"name": "confirm_srn", "label": "Confirm USN", "type": "confirm", "required": True, "must_equal": "srn"},
            _PROGRAM,
            {"name": "number_of_copies", "label": "No. of copies", "type": "number", "required": True,
             "min": 1, "max": settings.max_transcript_copies,
             "help": f"Between 1 and {settings.max_transcript_copies} (configurable: MAX_TRANSCRIPT_COPIES). "
                     "First copy Rs.800, each additional copy Rs.500."},
            {"name": "recent_exam", "label": "Month & Year of recently appeared exam", "type": "month_year",
             "required": True},
            {"name": "dispatch_address", "label": "Address for Sending Transcript", "type": "textarea",
             "required": True, "max_length": 500},
            {"name": "mobile_number", "label": "Enter Mobile Number", "type": "tel", "required": True, "max_length": 20},
            {"name": "email", "label": "Email Address for Sending Transcript (only for official mails)", "type": "email",
             "required": True},
            _MODE, _DESTINATION, _TOTAL, _REMARKS,
        ],
        "documents": [
            _doc("transcript_bundle", "Zip file containing B.E grade cards, SSLC grade card, PDC/Degree certificate",
                 expects_usn=True, help="A ZIP of PDFs (or a single PDF)."),
        ],
    },
    "MPC_FORM": {
        "order": 10,
        "summary": "Payment form for an MPC meeting resolution.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "MPC",
        "instructions": [],
        "fee": {"kind": "entered", "field": "total_amount", "max": AMOUNT_MAX},
        "fields": [
            _NAME, _GENDER, _SRN, _PROGRAM,
            {"name": "total_amount", "label": "Total Amount to Pay", "type": "amount_input", "required": True,
             "max": AMOUNT_MAX},
            {"name": "remarks", "label": "Enter Remarks", "type": "textarea", "required": True, "max_length": 1000},
        ],
        "documents": [
            _doc("resolution_letter", "The MPC meeting resolution letter (in PDF)", accept=_PDF_OR_IMAGE),
        ],
    },
    "OTHER_FORMS": {
        "order": 11,
        "summary": "Payment form for other university payments.",
        "fields_verified": True, "fee_verified": False, "eligibility_verified": False,
        "abbr": "OTH",
        "instructions": [],
        "fee": {"kind": "entered", "field": "total_amount", "max": AMOUNT_MAX},
        "fields": [
            _NAME, _GENDER, _SRN, _PROGRAM,
            {"name": "total_amount", "label": "Total Amount to Pay", "type": "amount_input", "required": True,
             "max": AMOUNT_MAX},
            {"name": "remarks", "label": "Enter the purpose of the payment made", "type": "textarea", "required": True,
             "max_length": 1000},
        ],
        "documents": [
            _doc("resolution_letter", "The OTHERs meeting resolution letter (in PDF)", accept=_PDF_OR_IMAGE),
        ],
    },
}

DOWNLOAD_NOTE = _DOWNLOAD_NOTE

# The delivery address (Phase 4): collected ONLY when the student chooses delivery by post. It is validated with
# services/request_forms._check_address (India: 6-digit PIN and an Indian mobile number; elsewhere: free-form codes/numbers) and is
# stored on applications.delivery_address - never inside form_data, so it cannot leak into documents, exports or summaries.
_ADDRESS = {"name": "postal_address", "label": "Postal address", "type": "address",
            "required_if": {"field": "collection_mode", "equals": "By post"},
            "help": "Where the document is to be posted. It must be in the country you chose as the delivery destination."}

for _spec in REQUEST_TYPES.values():  # every type that asks how the certificate is collected can add a postal charge
    if any(f["name"] == "collection_mode" for f in _spec["fields"]):
        _spec["postal"] = _POSTAL_RULE
        at = next(i for i, f in enumerate(_spec["fields"]) if f["name"] == "delivery_destination")
        _spec["fields"] = _spec["fields"][:at + 1] + [_ADDRESS] + _spec["fields"][at + 1:]


def get_request_type(code: str) -> dict | None:
    return REQUEST_TYPES.get(code)


def ordered_codes() -> list[str]:
    return sorted(REQUEST_TYPES, key=lambda c: REQUEST_TYPES[c]["order"])


def document_spec(code: str, category: str) -> dict | None:
    rt = REQUEST_TYPES.get(code)
    return next((d for d in rt["documents"] if d["code"] == category), None) if rt else None
