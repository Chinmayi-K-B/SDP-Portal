"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet } from "../../lib/api";
import {
  PAGE_SIZES, buildListQuery, clearFilters, filterProblem, hasFilters, initialState, nextSort, pageSummary, parseListQuery, withFilter,
} from "../../lib/adminFilters";
import { formatDateTime, formatRupees } from "../../lib/status";
import { Alert, EmptyState, Spinner, StatusPill } from "../components/ui";
import ReportsPanel from "./ReportsPanel";

const labelOf = (list, value) => list?.find((o) => o.value === value)?.label || value;

function SortHeader({ field, label, state, onSort }) {
  const on = state.sort === field;
  return (
    <th aria-sort={on ? (state.direction === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" className="th-sort" onClick={() => onSort(field)}>
        {label}<span aria-hidden="true">{on ? (state.direction === "asc" ? " ▲" : " ▼") : ""}</span>
      </button>
    </th>
  );
}

function Select({ id, label, value, onChange, options, any = "Any" }) {
  return (
    <div>
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{any}</option>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );
}

// Find and sort applications (the database does the filtering, sorting and paging) and make an Excel report of the same selection.
export default function ApplicationsExplorer({ onOpen, refreshKey }) {
  const [state, setState] = useState(initialState());
  const [draft, setDraft] = useState(initialState().filters);
  const [ready, setReady] = useState(false);
  const [options, setOptions] = useState(null);
  const [result, setResult] = useState({ data: null, error: "", loading: true });
  const [formError, setFormError] = useState("");
  const seq = useRef(0);

  // restore the screen from the address bar (filters survive a refresh and can be bookmarked)
  useEffect(() => {
    const s = parseListQuery(window.location.search);
    setState(s);
    setDraft(s.filters);
    setReady(true);
    apiGet("/api/admin/applications/filter-options", { auth: true }).then(setOptions).catch(() => {});
  }, []);

  const query = buildListQuery(state);
  const load = useCallback(() => {
    const mine = ++seq.current;
    setResult((r) => ({ ...r, loading: true, error: "" }));
    apiGet(`/api/admin/applications${query ? `?${query}` : ""}`, { auth: true })
      .then((data) => { if (mine === seq.current) setResult({ data, error: "", loading: false }); })
      .catch((e) => { if (mine === seq.current) setResult({ data: null, error: e.message, loading: false }); });
  }, [query]);

  useEffect(() => {
    if (!ready) return;
    window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
    load();
  }, [ready, query, load, refreshKey]);

  function apply(e) {
    e.preventDefault();
    const problem = filterProblem(draft);
    setFormError(problem);
    if (!problem) setState((s) => ({ ...s, filters: { ...draft }, page: 1 }));
  }
  function clear() {
    const c = clearFilters(state);
    setDraft(c.filters);
    setFormError("");
    setState(c);
  }
  const setField = (k) => (v) => setDraft((d) => ({ ...d, [k]: v }));
  const d = result.data;
  const o = options;
  const types = o?.document_types?.map((t) => ({ value: t.code, label: t.name })) || [];

  return (
    <>
      <section className="card admin-section" aria-labelledby="find-title">
        <div className="card-head"><h2 id="find-title">Find applications</h2></div>
        <p className="section-note">Filters combine (an application must match all of them). Dates are Indian Standard Time and the end date is inclusive.</p>
        <form onSubmit={apply} className="filter-grid">
          <Select id="f-type" label="Application type" value={draft.type} onChange={setField("type")} options={types} />
          <div><label htmlFor="f-id">Application ID</label><input id="f-id" type="text" inputMode="numeric" value={draft.application_id} onChange={(e) => setField("application_id")(e.target.value)} /></div>
          <div><label htmlFor="f-usn">Student USN</label><input id="f-usn" type="text" value={draft.usn} maxLength={100} onChange={(e) => setField("usn")(e.target.value)} /></div>
          <div><label htmlFor="f-name">Student name</label><input id="f-name" type="text" value={draft.student_name} maxLength={100} onChange={(e) => setField("student_name")(e.target.value)} /></div>
          <Select id="f-status" label="Application status" value={draft.status} onChange={setField("status")} options={o?.statuses || []} />
          <Select id="f-elig" label="Eligibility" value={draft.eligibility} onChange={setField("eligibility")} options={o?.eligibility || []} />
          <Select id="f-pay" label="Payment status" value={draft.payment_status} onChange={setField("payment_status")} options={o?.payment_statuses || []} />
          <Select id="f-refund" label="Refund status" value={draft.refund_status} onChange={setField("refund_status")} options={o?.refund_statuses || []} />
          <div><label htmlFor="f-from">Submitted from</label><input id="f-from" type="date" value={draft.submitted_from} onChange={(e) => setField("submitted_from")(e.target.value)} /></div>
          <div><label htmlFor="f-to">Submitted to</label><input id="f-to" type="date" value={draft.submitted_to} onChange={(e) => setField("submitted_to")(e.target.value)} /></div>
          <Select id="f-dest" label="Delivery destination" value={draft.delivery_destination} onChange={setField("delivery_destination")} options={o?.destinations || []} />
          <Select id="f-postal" label="Postal status" value={draft.postal_status} onChange={setField("postal_status")} options={o?.postal_statuses || []} />
          <div className="filter-actions">
            <button type="submit" className="btn">Apply filters</button>
            <button type="button" className="btn btn-secondary" onClick={clear} disabled={!hasFilters(draft) && !hasFilters(state.filters)}>Clear filters</button>
          </div>
        </form>
        {formError && <p className="field-error" role="alert">{formError}</p>}
      </section>

      <section className="card admin-section" aria-busy={result.loading}>
        <div className="card-head">
          <h2>Applications</h2>
          <span className="muted small" aria-live="polite">{d ? `${d.total} match${d.total === 1 ? "" : "es"}` : ""}</span>
        </div>
        {result.error ? (
          <Alert title="The applications could not be loaded" action={<button className="btn btn-secondary btn-sm" onClick={load}>Try again</button>}>{result.error}</Alert>
        ) : !d ? (
          <Spinner label="Loading…" />
        ) : d.items.length === 0 ? (
          <EmptyState title="No applications match" action={hasFilters(state.filters) ? <button className="btn btn-secondary" onClick={clear}>Clear filters</button> : null}>
            {hasFilters(state.filters) ? "Try removing a filter or widening the dates." : "There are no applications yet."}
          </EmptyState>
        ) : (
          <>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <SortHeader field="id" label="ID" state={state} onSort={(f) => setState((s) => nextSort(s, f))} />
                    <SortHeader field="type" label="Type" state={state} onSort={(f) => setState((s) => nextSort(s, f))} />
                    <SortHeader field="student_name" label="Student" state={state} onSort={(f) => setState((s) => nextSort(s, f))} />
                    <SortHeader field="submitted_at" label="Submitted" state={state} onSort={(f) => setState((s) => nextSort(s, f))} />
                    <SortHeader field="status" label="Status" state={state} onSort={(f) => setState((s) => nextSort(s, f))} />
                    <th>Eligibility</th>
                    <SortHeader field="amount" label="Payment" state={state} onSort={(f) => setState((s) => nextSort(s, f))} />
                    <th>Refund</th><th>Delivery</th><th><span className="sr-only">Action</span></th>
                  </tr>
                </thead>
                <tbody>
                  {d.items.map((i) => (
                    <tr key={i.id}>
                      <td className="strong">#{i.id}</td>
                      <td>{i.type_name}</td>
                      <td className="nowrap"><div className="strong">{i.student_name}</div><div className="muted small">{i.usn}</div></td>
                      <td className="small nowrap">{formatDateTime(i.submitted_at)}</td>
                      <td><StatusPill status={i.status} label={i.status_label} /></td>
                      <td className="small">{labelOf(o?.eligibility, i.eligibility)}</td>
                      <td className="small">{labelOf(o?.payment_statuses, i.payment_status)}
                        {i.payment_amount != null && <div className="muted">{formatRupees(i.payment_amount)}{i.payment_is_sandbox ? " (sandbox)" : ""}</div>}</td>
                      <td className="small">{i.refund_status === "NOT_APPLICABLE" ? <span className="muted">None</span> : <>{labelOf(o?.refund_statuses, i.refund_status)}<div className="muted">{formatRupees(i.refund_amount)}</div></>}</td>
                      <td className="small">{i.delivery_destination || (i.collection_mode ? "By hand" : "–")}
                        {i.postal_status_label && <div className="muted">{i.postal_status_label}</div>}</td>
                      <td className="nowrap"><button className="btn btn-secondary btn-sm" onClick={() => onOpen(i.id)} aria-label={`Open application ${i.id}`}>Open</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="pager">
              <span className="muted small" aria-live="polite">{pageSummary({ page: d.page, pageSize: d.page_size, total: d.total })}</span>
              <span className="pager-buttons">
                <label htmlFor="pg-size" className="sr-only">Rows per page</label>
                <select id="pg-size" value={state.pageSize} onChange={(e) => setState((s) => ({ ...s, pageSize: Number(e.target.value), page: 1 }))}>
                  {PAGE_SIZES.map((n) => <option key={n} value={n}>{n} per page</option>)}
                </select>
                <button className="btn btn-secondary btn-sm" disabled={d.page <= 1} onClick={() => setState((s) => ({ ...s, page: d.page - 1 }))}>Previous</button>
                <span className="small">Page {d.page} of {d.pages}</span>
                <button className="btn btn-secondary btn-sm" disabled={d.page >= d.pages} onClick={() => setState((s) => ({ ...s, page: d.page + 1 }))}>Next</button>
              </span>
            </div>
          </>
        )}
      </section>

      <ReportsPanel scope={state} />
    </>
  );
}
