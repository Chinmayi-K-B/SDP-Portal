"use client";

import { useEffect, useRef, useState } from "react";
import { apiDownload, apiGet } from "../../lib/api";
import { activeFilters } from "../../lib/adminFilters";
import { MONTHS, PERIOD_KINDS, QUARTERS, buildReportQuery, emptyPeriod, periodProblem } from "../../lib/adminFilters";
import { Alert, Spinner } from "../components/ui";

// The Excel report. It reports on EXACTLY the filters currently applied in the list above (same parameters, same server-side
// rules), restricted to the period chosen here. Everything that matches is exported, not just the visible page.
export default function ReportsPanel({ scope }) {
  const [period, setPeriod] = useState(() => emptyPeriod());
  const [preview, setPreview] = useState({ loading: false, data: null, error: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const seq = useRef(0);

  const problem = periodProblem(period, scope.filters);
  const query = buildReportQuery(scope, period);
  const set = (k, v) => setPeriod((p) => ({ ...p, [k]: v }));

  useEffect(() => {
    if (problem) { setPreview({ loading: false, data: null, error: "" }); return; }
    const mine = ++seq.current;
    setPreview((p) => ({ ...p, loading: true, error: "" }));
    apiGet(`/api/admin/reports/applications/preview?${query}`, { auth: true })
      .then((data) => { if (mine === seq.current) setPreview({ loading: false, data, error: "" }); })
      .catch((e) => { if (mine === seq.current) setPreview({ loading: false, data: null, error: e.message }); });
  }, [query, problem]);

  async function download() {
    setBusy(true); setError("");
    try {
      const stamp = new Date().toISOString().slice(0, 10);
      await apiDownload(`/api/admin/reports/applications?${query}`, `sdp-applications-report-${stamp}.xlsx`);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  const d = preview.data;
  const nFilters = Object.keys(activeFilters(scope.filters)).length;
  return (
    <section className="card admin-section" aria-labelledby="report-title">
      <div className="card-head"><h2 id="report-title">Excel report</h2></div>
      <p className="section-note">
        Downloads an Excel workbook (Summary and Detailed Applications) of every application matching the filters applied above
        ({nFilters ? `${nFilters} filter${nFilters === 1 ? "" : "s"} set` : "no filters set"}) within the period you choose.
        Dates are Indian Standard Time (IST); end dates are inclusive. The workbook contains student personal data and each download is recorded.
      </p>
      <div className="report-grid">
        <div>
          <label htmlFor="rp-kind">Period</label>
          <select id="rp-kind" value={period.kind} onChange={(e) => set("kind", e.target.value)}>
            {PERIOD_KINDS.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
        </div>
        {period.kind === "daily" && (
          <div><label htmlFor="rp-day">Day</label><input id="rp-day" type="date" value={period.day} onChange={(e) => set("day", e.target.value)} /></div>
        )}
        {period.kind === "monthly" && (
          <div><label htmlFor="rp-month">Month</label>
            <select id="rp-month" value={period.month} onChange={(e) => set("month", e.target.value)}>
              {MONTHS.map((m, i) => <option key={m} value={String(i + 1)}>{m}</option>)}
            </select></div>
        )}
        {period.kind === "quarterly" && (
          <div><label htmlFor="rp-quarter">Quarter</label>
            <select id="rp-quarter" value={period.quarter} onChange={(e) => set("quarter", e.target.value)}>
              {QUARTERS.map((q) => <option key={q.value} value={q.value}>{q.label}</option>)}
            </select></div>
        )}
        {["monthly", "quarterly", "annual"].includes(period.kind) && (
          <div><label htmlFor="rp-year">Year</label>
            <input id="rp-year" type="number" min="2000" max="2100" value={period.year} onChange={(e) => set("year", e.target.value)} /></div>
        )}
        {period.kind === "custom" && (
          <p className="hint report-note">Custom uses the Start and End dates in the filters above; leave both empty for all dates.</p>
        )}
      </div>
      {period.kind === "annual" && <p className="hint">Annual means the calendar year, 1 January to 31 December. Quarters are Jan-Mar, Apr-Jun, Jul-Sep, Oct-Dec.</p>}
      {problem && <p className="field-error" role="alert">{problem}</p>}
      {preview.error && <Alert title="This report cannot be made">{preview.error}</Alert>}
      {error && <Alert title="The download failed">{error}</Alert>}
      <div className="report-actions">
        <button className="btn" onClick={download} disabled={busy || !!problem || preview.loading || !!preview.error || d?.over_limit}>
          {busy ? "Preparing…" : "Download Excel report"}
        </button>
        <span className="muted small" aria-live="polite">
          {preview.loading && <Spinner label="Counting…" />}
          {!preview.loading && d && (d.over_limit
            ? `${d.total} applications match, more than the limit of ${d.limit}. Narrow the filters or the period.`
            : d.total === 0 ? "No applications match: the workbook would be empty." : `${d.total} application${d.total === 1 ? "" : "s"} will be included (${d.period}).`)}
        </span>
      </div>
    </section>
  );
}
