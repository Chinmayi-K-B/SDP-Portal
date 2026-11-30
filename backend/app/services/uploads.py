"""Validation and storage of supporting-document uploads."""
import os
import re
import uuid
import zipfile
from io import BytesIO
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile

from app.core.config import settings

# Kept as a module name for existing imports; the value lives in settings (app/core/config.py).
MAX_FILES_PER_APPLICATION = settings.max_files_per_application

# extension -> (content type, required leading bytes). The real file type is decided from the
# file's own bytes, never from the browser-supplied content type.
_TYPES = {
    "pdf": ("application/pdf", (b"%PDF-",)),
    "jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    "jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    "png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
    # A ZIP of PDFs. "PK\x05\x06" is the signature of an EMPTY archive: it passes here and is rejected as empty below.
    "zip": ("application/zip", (b"PK\x03\x04", b"PK\x05\x06")),
}
ALLOWED_DESCRIPTION = "PDF, a ZIP of PDFs, JPG or PNG"

# ZIP safety limits (a security feature: a ZIP is attacker-controlled input). See inspect_zip(); the numbers come from settings.
ZIP_CONTENT_TYPE = "application/zip"
# What may be INSIDE an archive: PDF and images, recognised by their content bytes (never by name). Everything else -
# executables, scripts, documents with macros, nested archives - is refused.
_INNER_TYPES = {
    "pdf": ("application/pdf", (b"%PDF-",)),
    "jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    "png": ("image/png", (b"\x89PNG\r\n\x1a\n",)),
}


def allowed_extensions() -> list[str]:
    return sorted(_TYPES)


@dataclass
class ValidatedUpload:
    original_filename: str
    extension: str
    content_type: str
    data: bytes
    category: str | None = None  # which required-document slot this file fills (set by the submit route)
    malware_scan: str = "NOT_SCANNED"  # "CLEAN" only if a configured scanner checked it (services/malware_scan.py)
    archive_member_name: str | None = None  # set for a file taken out of an uploaded ZIP


def _clean_filename(name: str) -> str:
    """Keep only the base name (no directories) and cap the length."""
    base = os.path.basename(name.replace("\\", "/")).strip()
    return (base or "file")[:255]


def validate_upload(upload: UploadFile) -> ValidatedUpload:
    filename = _clean_filename(upload.filename or "")
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if extension not in _TYPES:
        raise HTTPException(400, f"'{filename}': only {ALLOWED_DESCRIPTION} files are allowed.")

    # Read one byte past the limit so an oversized file is detected without loading all of it.
    limit_mb = settings.max_zip_upload_mb if extension == "zip" else settings.max_upload_mb
    limit = limit_mb * 1024 * 1024
    data = upload.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"'{filename}': file is larger than {limit_mb} MB.")
    if not data:
        raise HTTPException(400, f"'{filename}': file is empty.")

    content_type, signatures = _TYPES[extension]
    if not data.startswith(signatures):
        raise HTTPException(400, f"'{filename}': file content does not match its {extension.upper()} extension.")

    if extension == "zip":
        inspect_zip(data, filename)  # raises 400 for anything unsafe or not a ZIP of PDFs/images

    from app.services import malware_scan  # local import: keeps this module importable without the scanner

    return ValidatedUpload(filename, extension, content_type, data, malware_scan=malware_scan.scan(data))


# ------------------------------------------------------------------------------------------------- ZIP bundles
@dataclass
class ZipEntry:
    index: int  # position in the archive's file list (stable; used by the admin viewer)
    name: str  # display name only, NEVER used to build a file system path
    size: int  # real uncompressed size
    extension: str = "pdf"  # detected from the content bytes
    content_type: str = "application/pdf"


_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _unsafe_name(name: str) -> bool:
    n = name.replace("\\", "/")
    return n.startswith("/") or bool(_DRIVE_RE.match(n)) or ".." in n.split("/") or "\x00" in n


def _read_capped(zf: zipfile.ZipFile, info: zipfile.ZipInfo, cap: int) -> bytes:
    """Decompress one entry, counting the REAL bytes (the header's declared size can lie) and stopping at `cap`."""
    out = bytearray()
    with zf.open(info) as f:
        while chunk := f.read(64 * 1024):
            out += chunk
            if len(out) > cap:
                raise ValueError("too large")
    return bytes(out)


def _walk_zip(data: bytes, filename: str, keep_content: bool):
    """Validate an uploaded ZIP and yield (ZipEntry, content). Raises 400 with a clear message for anything unsafe.

    Rejected: not a real archive (corrupt); empty; more than ZIP_MAX_ENTRIES files; encrypted entries; a path with '..', an absolute
    path or a drive letter (ZIP Slip); a ZIP inside the ZIP (nesting is not allowed at all); any entry that is not a PDF, JPG or
    PNG - judged by its CONTENT bytes, never its name, so executables and scripts renamed .pdf are refused; and a zip bomb (more
    than ZIP_MAX_UNCOMPRESSED_MB of REAL unpacked bytes - counted while reading, so forged header sizes do not help - or an
    unpacked:packed ratio above ZIP_MAX_RATIO). Nothing is written to disk here.
    """
    def bad(reason: str) -> HTTPException:
        return HTTPException(400, f"'{filename}': {reason}")

    max_entries, max_unpacked, max_ratio = settings.zip_max_entries, settings.zip_max_uncompressed_mb * 1024 * 1024, settings.zip_max_ratio
    try:
        zf = zipfile.ZipFile(BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        raise bad("this is not a valid ZIP file.")
    out = []
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if not infos:
            raise bad("the ZIP file is empty.")
        if len(infos) > max_entries:
            raise bad(f"the ZIP contains more than {max_entries} files.")
        total = 0
        for index, info in enumerate(zf.infolist()):
            if info.is_dir():
                continue
            if _unsafe_name(info.filename):
                raise bad("the ZIP contains a file with an unsafe path.")
            if info.flag_bits & 0x1:
                raise bad("the ZIP is password-protected and cannot be read.")
            if info.filename.lower().endswith(".zip"):
                raise bad("the ZIP contains another ZIP file; zips inside zips are not allowed.")
            try:
                content = _read_capped(zf, info, max_unpacked - total)
            except ValueError:
                raise bad("the ZIP is too large when unpacked.")
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError):
                raise bad("the ZIP is damaged or uses an unsupported format.")
            if content.startswith(b"PK"):
                raise bad("the ZIP contains another ZIP file; zips inside zips are not allowed.")
            kind = next((ext for ext, (_, sigs) in _INNER_TYPES.items() if content.startswith(sigs)), None)
            if kind is None:
                raise bad(f"'{os.path.basename(info.filename)[:80]}' inside the ZIP is not a PDF, JPG or PNG; "
                          "only those file types are allowed in a ZIP.")
            if not content:
                raise bad("the ZIP contains an empty file.")
            total += len(content)
            out.append((ZipEntry(index, _clean_filename(info.filename), len(content), kind, _INNER_TYPES[kind][0]),
                        content if keep_content else None))
        if total > max(1, len(data)) * max_ratio:
            raise bad("the ZIP is compressed suspiciously well (possible zip bomb) and was rejected.")
    return out


def inspect_zip(data: bytes, filename: str = "file.zip") -> list["ZipEntry"]:
    """Validate an uploaded ZIP and list its entries (see _walk_zip for everything that is refused)."""
    return [entry for entry, _ in _walk_zip(data, filename, keep_content=False)]


def extract_zip(data: bytes, filename: str) -> list[ValidatedUpload]:
    """The files inside a validated ZIP as in-memory uploads (each content-checked and, if a scanner is configured, scanned).
    No path from the archive is ever used to write anything: the caller stores each file under a random name."""
    from app.services import malware_scan  # local import: keeps this module importable without the scanner

    files = []
    for entry, content in _walk_zip(data, filename, keep_content=True):
        files.append(ValidatedUpload(entry.name, entry.extension, entry.content_type, content,
                                     malware_scan=malware_scan.scan(content), archive_member_name=entry.name))
    return files


def read_zip_entry(zip_bytes_or_path, index: int, cap: int | None = None) -> tuple[str, bytes]:
    """One inner file by its position in the archive. The name is for display only; no path is ever built from it."""
    cap = cap if cap is not None else settings.zip_max_uncompressed_mb * 1024 * 1024
    source = BytesIO(zip_bytes_or_path) if isinstance(zip_bytes_or_path, bytes) else zip_bytes_or_path
    with zipfile.ZipFile(source) as zf:
        infos = zf.infolist()
        if not (0 <= index < len(infos)) or infos[index].is_dir() or _unsafe_name(infos[index].filename):
            raise IndexError(index)
        return _clean_filename(infos[index].filename), _read_capped(zf, infos[index], cap)


def validate_uploads(uploads: list[UploadFile]) -> list[ValidatedUpload]:
    # Browsers send an empty file part when no file was chosen; ignore those.
    real = [u for u in uploads if u.filename]
    if len(real) > settings.max_files_per_application:
        raise HTTPException(400, f"At most {settings.max_files_per_application} files can be uploaded per application.")
    return [validate_upload(u) for u in real]


def store_file(application_id: int, item: ValidatedUpload) -> str:
    """Write the file under UPLOAD_DIR/<application_id>/ with a random name; return the relative path."""
    folder = settings.upload_path / str(application_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{'jpg' if item.extension == 'jpeg' else item.extension}"
    (folder / name).write_bytes(item.data)
    return f"{application_id}/{name}"


def remove_stored_files(relative_paths: list[str]) -> None:
    """Best-effort cleanup used when saving an application fails part-way."""
    for rel in relative_paths:
        try:
            (settings.upload_path / rel).unlink(missing_ok=True)
        except OSError:
            pass
    for folder in {Path(rel).parent for rel in relative_paths}:
        try:
            (settings.upload_path / folder).rmdir()  # only succeeds if empty
        except OSError:
            pass
