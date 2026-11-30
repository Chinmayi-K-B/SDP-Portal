import test from "node:test";
import assert from "node:assert/strict";
import {
  activeFilters, buildListQuery, buildReportQuery, clearFilters, emptyPeriod, hasFilters, initialState, nextSort, pageSummary,
  parseListQuery, periodProblem, filterProblem, withFilter,
} from "../lib/adminFilters.js";

test("blank filters are no filters and the default query is empty", () => {
  const s = initialState();
  assert.equal(hasFilters(s.filters), false);
  assert.equal(buildListQuery(s), "");
  assert.deepEqual(activeFilters({ ...s.filters, usn: "   ", type: "" }), {});
});

test("every set filter is sent; defaults are left out", () => {
  let s = initialState();
  s = withFilter(s, "type", "TRANSCRIPT");
  s = withFilter(s, "usn", " 01FE ");
  s = withFilter(s, "submitted_from", "2026-11-01");
  const q = new URLSearchParams(buildListQuery({ ...s, sort: "usn", direction: "asc", page: 3, pageSize: 50 }));
  assert.equal(q.get("type"), "TRANSCRIPT");
  assert.equal(q.get("usn"), "01FE");
  assert.equal(q.get("submitted_from"), "2026-11-01");
  assert.equal(q.get("sort"), "usn");
  assert.equal(q.get("direction"), "asc");
  assert.equal(q.get("page"), "3");
  assert.equal(q.get("page_size"), "50");
  assert.equal(q.has("status"), false);
});

test("the screen can be restored from the address bar (filters survive a refresh)", () => {
  let s = withFilter(initialState(), "status", "REJECTED");
  s = { ...nextSort(s, "usn"), page: 2, pageSize: 10 };
  const back = parseListQuery("?" + buildListQuery(s));
  assert.deepEqual(back, s);
  const junk = parseListQuery("?page=-4&page_size=7&direction=sideways&bogus=1");
  assert.deepEqual(junk, initialState());
});

test("changing a filter returns to page 1; clearing keeps the sort order", () => {
  let s = { ...initialState(), page: 4, sort: "id", direction: "asc" };
  s = withFilter(s, "payment_status", "SUCCESS");
  assert.equal(s.page, 1);
  s = { ...s, page: 3 };
  const c = clearFilters(s);
  assert.equal(c.page, 1);
  assert.equal(hasFilters(c.filters), false);
  assert.equal(c.sort, "id");
  assert.equal(c.direction, "asc");
});

test("clicking a column heading sorts, then flips", () => {
  let s = initialState();
  s = nextSort(s, "usn");
  assert.deepEqual([s.sort, s.direction], ["usn", "asc"]);
  s = nextSort(s, "usn");
  assert.equal(s.direction, "desc");
  s = nextSort(s, "submitted_at");
  assert.deepEqual([s.sort, s.direction], ["submitted_at", "desc"]);
});

test("friendly pre-checks", () => {
  assert.match(filterProblem({ application_id: "12a" }), /whole number/);
  assert.equal(filterProblem({ application_id: "#12" }), "");
  assert.match(filterProblem({ submitted_from: "2026-11-10", submitted_to: "2026-11-09" }), /cannot be before/);
  assert.equal(filterProblem({}), "");
});

test("report query: a period replaces the custom dates and carries the same filters", () => {
  const base = { filters: { ...initialState().filters, type: "TRANSCRIPT", status: "REJECTED", submitted_from: "2026-01-01" }, sort: "submitted_at", direction: "desc" };
  const monthly = new URLSearchParams(buildReportQuery(base, { ...emptyPeriod(), kind: "monthly", year: "2026", month: "11" }));
  assert.deepEqual([monthly.get("period"), monthly.get("year"), monthly.get("month")], ["monthly", "2026", "11"]);
  assert.equal(monthly.get("type"), "TRANSCRIPT");
  assert.equal(monthly.get("status"), "REJECTED");
  assert.equal(monthly.has("submitted_from"), false);
  const q = new URLSearchParams(buildReportQuery(base, { ...emptyPeriod(), kind: "quarterly", year: "2026", quarter: "4" }));
  assert.equal(q.get("quarter"), "4");
  const daily = new URLSearchParams(buildReportQuery(base, { ...emptyPeriod(), kind: "daily", day: "2026-11-13" }));
  assert.equal(daily.get("day"), "2026-11-13");
  const annual = new URLSearchParams(buildReportQuery(base, { ...emptyPeriod(), kind: "annual", year: "2026" }));
  assert.equal(annual.get("year"), "2026");
  const custom = new URLSearchParams(buildReportQuery(base, { ...emptyPeriod(), kind: "custom" }));
  assert.equal(custom.get("submitted_from"), "2026-01-01");
  assert.equal(custom.has("period"), false);
});

test("report never sends paging", () => {
  const s = { ...initialState(), page: 5, pageSize: 100 };
  const q = new URLSearchParams(buildReportQuery(s, emptyPeriod()));
  assert.equal(q.has("page"), false);
  assert.equal(q.has("page_size"), false);
});

test("period pre-checks", () => {
  const f = initialState().filters;
  assert.match(periodProblem({ kind: "daily", day: "" }, f), /day/);
  assert.match(periodProblem({ kind: "monthly", year: "", month: "3" }, f), /year/);
  assert.match(periodProblem({ kind: "quarterly", year: "2026", quarter: "" }, f), /quarter/);
  assert.equal(periodProblem({ kind: "annual", year: "2026" }, f), "");
  assert.match(periodProblem({ kind: "custom" }, { ...f, submitted_from: "2026-02-01", submitted_to: "2026-01-01" }), /cannot be before/);
});

test("page summary", () => {
  assert.equal(pageSummary({ page: 1, pageSize: 25, total: 0 }), "No matching applications");
  assert.equal(pageSummary({ page: 2, pageSize: 25, total: 31 }), "26-31 of 31");
  assert.equal(pageSummary({ page: 1, pageSize: 25, total: 10 }), "1-10 of 10");
});
