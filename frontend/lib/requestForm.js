import { addressMatchesDestination, validateAddress } from "./tracking.js";
// Client-side checks that MIRROR the backend's validation for fast feedback. The backend
// (app/services/request_forms.py, app/services/uploads.py) is authoritative and re-checks everything;
// the field/document definitions and the upload limits come from GET /api/request-types.

const PHONE_RE = /^\+?[0-9][0-9 ()-]{6,18}[0-9]$/;

// extension -> accepted leading bytes (same table as the backend: the real type is decided by content)
const SIGNATURES = {
  pdf: [[0x25, 0x50, 0x44, 0x46, 0x2d]],
  jpg: [[0xff, 0xd8, 0xff]],
  jpeg: [[0xff, 0xd8, 0xff]],
  png: [[0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]],
  zip: [[0x50, 0x4b, 0x03, 0x04], [0x50, 0x4b, 0x05, 0x06]],
};

export const extOf = (name) => (name.includes(".") ? name.split(".").pop().toLowerCase() : "");

export function isRequired(field, values) {
  if (field.required) return true;
  const c = field.required_if;
  return Boolean(c && values[c.field] === c.equals);
}

const EMAIL_RE = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$/;
export const YEAR_MIN = 1990;
export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

// Types that are display-only / computed on the server: never validated or sent.
const NOT_ENTERED = new Set(["readonly", "amount", "info"]);

export function parseDate(v) {
  if (typeof v !== "string") return null;
  const s = v.trim();
  let y, m, d;
  let match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (match) [y, m, d] = [match[1], match[2], match[3]].map(Number);
  else if ((match = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(s))) [d, m, y] = [match[1], match[2], match[3]].map(Number);
  else return null;
  const dt = new Date(Date.UTC(y, m - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === m - 1 && dt.getUTCDate() === d ? { y, m, d } : null;
}

export const formatDate = (iso) => {
  const p = parseDate(iso);
  return p ? `${String(p.d).padStart(2, "0")}/${String(p.m).padStart(2, "0")}/${p.y}` : String(iso ?? "");
};

const isEmpty = (v) => v === undefined || v === null || (typeof v === "string" && v.trim() === "") ||
  (typeof v === "object" && !Array.isArray(v) && Object.values(v).every(isEmpty));

// One scalar value (a field or a table cell). Returns an error text or "".
export function validateScalar(f, raw, today = new Date()) {
  const v = typeof raw === "string" ? raw.trim() : raw;
  const label = f.label;
  const year = today.getFullYear();
  switch (f.type) {
    case "tel":
      if (v.length > (f.max_length || 200)) return `${label} is too long.`;
      return PHONE_RE.test(v) ? "" : `${label} is not a valid phone number.`;
    case "email":
      if (v.length > (f.max_length || 254)) return `${label} is too long.`;
      return EMAIL_RE.test(v) ? "" : `${label} is not a valid e-mail address.`;
    case "text":
    case "textarea":
      return v.length > (f.max_length || 200) ? `${label} is too long.` : "";
    case "number": {
      const n = Number(v);
      if (!Number.isInteger(n)) return `${label} must be a whole number.`;
      return n < f.min || n > f.max ? `${label} must be between ${f.min} and ${f.max}.` : "";
    }
    case "select":
      return f.options.includes(v) ? "" : `${label}: choose one of the listed options.`;
    case "decimal": {
      const n = Number(v);
      return /^\d+(\.\d{1,2})?$/.test(String(v)) && n >= 0 && n <= 10 ? "" : `${label} must be a number between 0 and 10 with at most 2 decimals.`;
    }
    case "amount_input": {
      const n = Number(v);
      return /^\d+(\.\d{1,2})?$/.test(String(v)) && n > 0 && n <= (f.max || 100000) ? "" : `${label} must be more than 0 and at most ${(f.max || 100000).toLocaleString("en-IN")}, with at most 2 decimals.`;
    }
    case "year": {
      const n = Number(v);
      return Number.isInteger(n) && n >= YEAR_MIN && n <= year ? "" : `${label} must be between ${YEAR_MIN} and ${year}.`;
    }
    case "date": {
      const p = parseDate(v);
      if (!p) return `${label} is not a valid date (use DD/MM/YYYY).`;
      const t = new Date(Date.UTC(p.y, p.m - 1, p.d));
      const now = new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()));
      return t > now && !f.allow_future ? `${label} cannot be in the future.` : "";
    }
    case "month_year": {
      const m = Number(v?.month), y = Number(v?.year);
      const ok = Number.isInteger(m) && Number.isInteger(y) && m >= 1 && m <= 12 && y >= YEAR_MIN && y <= year &&
        (y < year || m <= today.getMonth() + 1);
      return ok ? "" : `${label} must be a month and year between ${YEAR_MIN} and now.`;
    }
    default:
      return "";
  }
}

// Returns an error message, or "" when the value is acceptable. (Scalar fields, confirm fields.)
export function validateField(field, rawValue, values, today = new Date()) {
  if (NOT_ENTERED.has(field.type) || field.type === "table") return "";
  if (field.type === "address") {
    // Only needed (and kept) when delivery is by post; the server drops a stray one.
    if (!field.required_if || values[field.required_if.field] !== field.required_if.equals) return "";
    if (isEmpty(rawValue)) return `${field.label} is required.`;
    return validateAddress(rawValue, field.label) || addressMatchesDestination(rawValue, values.delivery_destination);
  }
  const v = typeof rawValue === "string" ? rawValue.trim() : rawValue;
  if (isEmpty(v)) return isRequired(field, values) ? `${field.label} is required.` : "";
  if (field.type === "confirm") {
    const target = String(values[field.must_equal] ?? "");
    return String(v).toUpperCase() === target.toUpperCase() ? "" : `${field.label} does not match.`;
  }
  return validateScalar(field, v, today);
}

// Table rows: the same rules as the server (selected rows only; blank rows dropped; no duplicate semester).
export function validateTable(field, rows, today = new Date()) {
  const list = Array.isArray(rows) ? rows : [];
  const select = Boolean(field.row_select);
  const errors = [];
  let counted = 0;
  const sems = [];
  list.forEach((row, i) => {
    const blank = field.columns.every((c) => isEmpty(row[c.name]));
    if (select && !row.selected) return;
    if (blank) {
      if (select) errors.push(`${field.label}, row ${i + 1} is selected but empty.`);
      return;
    }
    let ok = true;
    for (const c of field.columns) {
      if (isEmpty(row[c.name])) { errors.push(`${field.label}, row ${i + 1}: ${c.label} is required.`); ok = false; continue; }
      const m = validateScalar(c, row[c.name], today);
      if (m) { errors.push(`${field.label}, row ${i + 1}: ${m}`); ok = false; }
    }
    if (ok) { counted += 1; if (row.semester) sems.push(row.semester); }
  });
  if (new Set(sems).size !== sems.length) errors.push(`${field.label}: a semester appears more than once.`);
  if (!errors.length && counted < (field.min_rows || 0)) {
    errors.push(`${field.label}: ${select ? "select and fill in at least one row." : "enter at least one row."}`);
  }
  return errors.join(" ");
}

// Every field of a request type -> { fieldName: message } (empty object = valid). Cross-field rules included.
export function validateAll(rt, values, today = new Date()) {
  const errors = {};
  for (const f of rt.fields) {
    const m = f.type === "table" ? validateTable(f, values[f.name], today) : validateField(f, values[f.name], values, today);
    if (m) errors[f.name] = m;
  }
  for (const rule of rt.rules || []) {
    if (rule.kind !== "at_least_one_change") continue;
    const filled = rule.pairs.filter(([n]) => !isEmpty(values[n]));
    if (!filled.length) errors[rule.pairs[0][0]] = "Enter at least one correction: the name, the father's name or the mother's name.";
  }
  return errors;
}

// The details to send: entered fields only (prefilled / computed values are NOT sent - the server fills them).
export function cleanValues(fields, values) {
  const out = {};
  for (const f of fields) {
    if (NOT_ENTERED.has(f.type) || f.type === "confirm") {
      if (f.type === "confirm" && !isEmpty(values[f.name])) out[f.name] = String(values[f.name]).trim();
      continue;
    }
    const raw = values[f.name];
    if (f.type === "address") {
      if (f.required_if && values[f.required_if.field] === f.required_if.equals && !isEmpty(raw)) {
        const o = {};
        for (const [k, v] of Object.entries(raw)) if (typeof v === "string" && v.trim() !== "") o[k] = v.trim();
        out[f.name] = o;
      }
      continue;
    }
    if (f.type === "table") {
      const rows = (Array.isArray(raw) ? raw : []).filter((r) => (f.row_select ? r.selected : true))
        .map((r) => { const o = {}; if (f.row_select) o.selected = true; f.columns.forEach((c) => { if (!isEmpty(r[c.name])) o[c.name] = typeof r[c.name] === "string" ? r[c.name].trim() : r[c.name]; }); return o; })
        .filter((r) => f.columns.some((c) => c.name in r));
      out[f.name] = rows;
      continue;
    }
    const v = typeof raw === "string" ? raw.trim() : raw;
    if (isEmpty(v)) continue;
    out[f.name] = ["number", "year"].includes(f.type) ? Number(v) : f.type === "month_year" ? { month: Number(v.month), year: Number(v.year) } : v;
  }
  return out;
}

// A stored value as text (for the detail pages).
export function formatValue(field, value) {
  if (field.type === "date") return formatDate(value);
  if (field.type === "month_year" && value && typeof value === "object") return `${MONTHS[Number(value.month) - 1] ?? value.month} ${value.year}`;
  if (field.type === "amount_input") return `₹${Number(value).toLocaleString("en-IN", { minimumFractionDigits: 2 })}`;
  return String(value);
}

// form_data -> [{label, text}] for scalar fields and [{label, table:{columns, rows}}] for tables, in the form's order.
export function describeFormData(requestType, formData) {
  if (!formData) return [];
  if (!requestType) return Object.entries(formData).map(([k, v]) => ({ label: k, text: typeof v === "object" ? JSON.stringify(v) : String(v) }));
  const out = [];
  for (const f of requestType.fields) {
    const v = formData[f.name];
    if (v === undefined || v === null || v === "" || NOT_ENTERED.has(f.type) && f.type !== "readonly") continue;
    if (f.type === "table") {
      if (!v.length) continue;
      out.push({ label: f.label, table: { columns: f.columns.map((c) => c.label), rows: v.map((r) => f.columns.map((c) => formatValue(c, r[c.name] ?? ""))) } });
    } else out.push({ label: f.label, text: formatValue(f, v) });
  }
  return out;
}

function readHead(file, n = 8) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(new Uint8Array(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file.slice(0, n));
  });
}

// Checks type (extension), size, emptiness and real content (leading bytes). Returns "" if OK.
export async function validateFile(file, limits, accept) {
  const ext = extOf(file.name);
  const allowed = (accept || limits.allowed_extensions).map((x) => (x === "jpeg" ? "jpg" : x));
  if (!limits.allowed_extensions.includes(ext) || !allowed.includes(ext === "jpeg" ? "jpg" : ext)) {
    return `“${file.name}” is not allowed here. Use ${allowed.map((x) => x.toUpperCase()).join(", ")}.`;
  }
  if (file.size === 0) return `“${file.name}” is empty.`;
  const maxMb = ext === "zip" ? limits.max_zip_mb : limits.max_file_mb;
  if (file.size > maxMb * 1024 * 1024) {
    return `“${file.name}” is larger than ${maxMb} MB.`;
  }
  try {
    const head = await readHead(file);
    const ok = SIGNATURES[ext].some((sig) => sig.every((b, i) => head[i] === b));
    if (!ok) return `“${file.name}” does not look like a real ${ext.toUpperCase()} file (its content does not match its extension).`;
  } catch {
    return `“${file.name}” could not be read.`;
  }
  return "";
}
