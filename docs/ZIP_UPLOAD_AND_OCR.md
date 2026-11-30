# ZIP bundles, OCR and eligibility checks

## What a student can upload
A slot accepts PDF, JPG, PNG and (where the form says so) a ZIP. A ZIP may contain only PDF, JPG or PNG files, judged by their
**content bytes** (not their names).

## What is refused (the whole upload, with a clear message, nothing saved)
corrupt or empty ZIP; more than `ZIP_MAX_ENTRIES` files; password-protected entries; a path with `..`, an absolute path or a drive
letter; **any ZIP inside the ZIP** (nesting is not allowed at all); executables, scripts, HTML/SVG, Office files or anything else that is not
PDF/JPG/PNG (including a `.exe` renamed `.pdf`); a zip bomb (more than `ZIP_MAX_UNCOMPRESSED_MB` of real unpacked bytes, counted while
reading so forged header sizes do not help, or an unpacked:packed ratio above `ZIP_MAX_RATIO`); an archive larger than `MAX_ZIP_UPLOAD_MB`.

## How extraction works
The ZIP is stored as a "container" document. Each file inside is read **in memory** and stored as its own document under a random
name in the same secure upload folder (never under the name or path from the archive; nothing is extracted to a temporary folder, so
there is no path to traverse). Each extracted file belongs to the same application, student and upload slot, and points at its ZIP.
If anything fails midway, the database work is rolled back and every file already written is deleted. An older ZIP stored before this
phase (no extracted files) is still read as one bundle.

## Reading the documents
Per file: if a PDF page has a text layer, that text is used (`method: embedded_text`); scanned pages and images are read with
Tesseract OCR (`method: ocr`, with the mean word confidence 0-100). A PDF mixing both reports `mixed`. A file that cannot be read is
recorded as failed (the student sees "The file could not be read (<kind>)": no paths or stack traces) and **does not stop the other
files**. At most `OCR_MAX_PAGES_PER_DOCUMENT` pages are read per file.
Only **labelled** values are extracted, never guessed: USN, student name (`Name: ...`), semester, academic year, `CGPA: x`,
backlogs, a document type from keywords, plus the existing CGPA-like numbers and dates. Subject-wise marks tables are **not** extracted.

## Eligibility (decision support only; no university eligibility rules are known)
For a bundle each file counts. Sent to a person (`MANUAL_REVIEW`), never rejected automatically: a file that could not be read (named in
the reason); no USN on any file of a slot that normally shows it; **any file showing a different USN, even beside the right one**; a
name, CGPA or backlog count that differs from the student's record (CGPA/backlogs are not compared when the document states an
earlier semester). Low OCR confidence by itself never changes the outcome. An administrator can still confirm eligibility or reject,
with a reason, as before; the reasons are kept on the application.

## Malware scanning
`MALWARE_SCANNER=none` (default): **no scanning happens**; every file is marked `NOT_SCANNED` and the admin screen says "not virus-scanned".
`MALWARE_SCANNER=clamd`: the ZIP and every extracted file are streamed to a ClamAV daemon you operate (`CLAMD_HOST`/`CLAMD_PORT` or
`CLAMD_SOCKET`); clean files are marked `CLEAN`, an infected file is refused, and if the scanner is unreachable or answers unexpectedly the
upload is refused (fails closed). This project does not install or run ClamAV.
