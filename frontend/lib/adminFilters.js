// Phase 5: the admin application filters and report settings as plain data -> query strings. No React, no network: the backend
// (backend/app/services/admin_filters.py) validates everything again and decides what each filter means; this file only builds
// the request and does friendly pre-checks so an obvious mistake is shown before a round trip.

export const FILTER_KEYS = [
  "type", "application_id", "usn", "student_name", "status", "eligibility", "payment_status", "refund_status",
  "submitted_from", "submitted_to", "delivery_destination", "postal_status",
];
export const DEFAULT_SORT = "submitted_at";
export const DEFAULT_DIRECTION = "desc";
export const DEFAULT_PAGE_SIZE = 25;
export const PAGE_SIZES = [10, 25, 50, 100];

export function emptyFilters() {
  return Object.fromEntries(FILTER_KEYS.map((k) => [k, ""]));
}

export function initialState() {
  return { filters: emptyFilters(), sort: DEFAULT_SORT, direction: DEFAULT_DIRECTION, page: 1, pageSize: DEFAULT_PAGE_SIZE };
}

// The filters that are set (blank and whitespace-only values are "no filter").
export function activeFilters(filters) {
  const out = {};
  for (const k of FILTER_KEYS) {
    const v = String(filters?.[k] ?? "").trim();
    if (v) out[k] = v;
  }
  return out;
}

export const hasFilters = (filters) => Object.keys(activeFilters(filters)).length > 0;

function toParams(obj) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(obj)) if (v !== "" && v !== null && v !== undefined) p.set(k, String(v));
  return p;
}

// Query string for the list endpoint. Defaults are left out so a shared/bookmarked URL stays short.
export function buildListQuery({ filters, sort, direction, page, pageSize }) {
  const q = { ...activeFilters(filters) };
  if (sort && sort !== DEFAULT_SORT) q.sort = sort;
  if (direction && direction !== DEFAULT_DIRECTION) q.direction = direction;
  if (page && page > 1) q.page = page;
  if (pageSize && pageSize !== DEFAULT_PAGE_SIZE) q.page_size = pageSize;
  return toParams(q).toString();
}

// The reverse, for restoring the screen from the address bar after a refresh. Unknown keys and bad numbers are ignored.
export function parseListQuery(search) {
  const p = new URLSearchParams(search || "");
  const s = initialState();
  for (const k of FILTER_KEYS) s.filters[k] = p.get(k) || "";
  const sort = p.get("sort");
  if (sort) s.sort = sort;
  if (p.get("direction") === "asc" || p.get("direction") === "desc") s.direction = p.get("direction");
  const page = Number.parseInt(p.get("page") || "", 10);
  if (Number.isInteger(page) && page >= 1) s.page = page;
  const size = Number.parseInt(p.get("page_size") || "", 10);
  if (PAGE_SIZES.includes(size)) s.pageSize = size;
  return s;
}

// "Clear filters": every filter off and back to the first page; the chosen sort order and page size are kept.
export function clearFilters(state) {
  return { ...state, filters: emptyFilters(), page: 1 };
}

// Changing a filter or the page size starts again from page 1 (the old page number may not exist any more).
export function withFilter(state, key, value) {
  return { ...state, filters: { ...state.filters, [key]: value }, page: 1 };
}

// Clicking a column heading: same column flips the direction; a new column starts ascending (newest-first for dates).
export function nextSort(state, field) {
  if (state.sort === field) return { ...state, direction: state.direction === "asc" ? "desc" : "asc", page: 1 };
  return { ...state, sort: field, direction: field === "submitted_at" || field === "updated_at" ? "desc" : "asc", page: 1 };
}

export function filterProblem(filters) {
  const f = activeFilters(filters);
  if (f.application_id && !/^#?\d{1,10}$/.test(f.application_id)) return "Application ID must be a whole number.";
  if (f.submitted_from && f.submitted_to && f.submitted_to < f.submitted_from) return "The end date cannot be before the start date.";
  return "";
}

// ---- reports ----
export const PERIOD_KINDS = [
  { value: "custom", label: "Custom range / all dates" },
  { value: "daily", label: "Daily" },
  { value: "monthly", label: "Monthly" },
  { value: "quarterly", label: "Quarterly" },
  { value: "annual", label: "Annual (calendar year)" },
];
export const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
export const QUARTERS = [
  { value: "1", label: "Q1 (Jan-Mar)" }, { value: "2", label: "Q2 (Apr-Jun)" }, { value: "3", label: "Q3 (Jul-Sep)" }, { value: "4", label: "Q4 (Oct-Dec)" },
];

export function emptyPeriod(now = new Date()) {
  return { kind: "custom", day: "", month: String(now.getMonth() + 1), quarter: String(Math.floor(now.getMonth() / 3) + 1), year: String(now.getFullYear()) };
}

export function periodProblem(period, filters) {
  const need = (v, label) => (String(v ?? "").trim() ? "" : `Choose a ${label}.`);
  const f = activeFilters(filters);
  if (period.kind === "daily") return need(period.day, "day");
  if (period.kind === "monthly") return need(period.year, "year") || need(period.month, "month");
  if (period.kind === "quarterly") return need(period.year, "year") || need(period.quarter, "quarter");
  if (period.kind === "annual") return need(period.year, "year");
  if (f.submitted_from && f.submitted_to && f.submitted_to < f.submitted_from) return "The end date cannot be before the start date.";
  return "";
}

// Query string for the report endpoints: the same filters as the list, plus the period. For a daily/monthly/quarterly/annual
// period the start/end dates are left out (the backend refuses to mix them). The current sort order is passed on; paging is not.
export function buildReportQuery({ filters, sort, direction }, period) {
  const q = { ...activeFilters(filters) };
  if (period.kind !== "custom") {
    delete q.submitted_from;
    delete q.submitted_to;
    q.period = period.kind;
    if (period.kind === "daily") q.day = period.day;
    if (period.kind === "monthly") { q.year = period.year; q.month = period.month; }
    if (period.kind === "quarterly") { q.year = period.year; q.quarter = period.quarter; }
    if (period.kind === "annual") q.year = period.year;
  }
  if (sort && sort !== DEFAULT_SORT) q.sort = sort;
  if (direction && direction !== DEFAULT_DIRECTION) q.direction = direction;
  return toParams(q).toString();
}

export function pageSummary({ page, pageSize, total }) {
  if (!total) return "No matching applications";
  const from = (page - 1) * pageSize + 1;
  return `${from}-${Math.min(total, page * pageSize)} of ${total}`;
}
