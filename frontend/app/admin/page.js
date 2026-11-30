"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet } from "../../lib/api";
import { useRequireAdmin } from "../../lib/useRequireAdmin";
import { formatDate, formatDateTime, formatRupees } from "../../lib/status";
import { Alert, EmptyState, PageHeader, PageLoading, Spinner, StatusPill } from "../components/ui";
import ReviewPanel from "./ReviewPanel";
import ApplicationsExplorer from "./ApplicationsExplorer";

// ---------- small helpers ----------
const codeLabel = (code) => code.toLowerCase().split("_").map((w) => w[0].toUpperCase() + w.slice(1)).join(" ");
const pct = (p) => `${Math.round(p * 100)}%`;
function formatWait(hours) {
  if (hours < 1) return "under 1 h";
  if (hours < 48) return `${hours.toFixed(1)} h`;
  return `${(hours / 24).toFixed(1)} days`;
}

// One independent data section: it loads, fails and reloads on its own, so a slow or failing model call never blanks the page.
function useSection(path, enabled) {
  const [state, setState] = useState({ data: null, error: "", loading: true });
  const load = useCallback(() => {
    setState((s) => ({ ...s, loading: true, error: "" }));
    apiGet(path, { auth: true })
      .then((data) => setState({ data, error: "", loading: false }))
      .catch((err) => setState({ data: null, error: err.message, loading: false }));
  }, [path]);
  useEffect(() => { if (enabled) load(); }, [enabled, load]);
  return { ...state, reload: load };
}

function Section({ title, note, state, actions, children }) {
  return (
    <section className="card admin-section" aria-busy={state.loading}>
      <div className="card-head">
        <h2>{title}</h2>
        {actions}
      </div>
      {note && <p className="section-note">{note}</p>}
      {state.error ? (
        <Alert title="This section could not be loaded"
          action={<button className="btn btn-secondary btn-sm" onClick={state.reload}>Try again</button>}>
          {state.error}
        </Alert>
      ) : !state.data ? (
        <Spinner label="Loading…" />
      ) : (
        children(state.data)
      )}
    </section>
  );
}

function RiskCell({ item }) {
  if (!item.risk) {
    return <span className="muted small" title={item.risk_note}>Not scored</span>;
  }
  const r = item.risk;
  return (
    <div className="risk-cell">
      <strong>{pct(r.manual_review_probability)}</strong>
      <span className="risk-track" aria-hidden="true">
        <span className={`risk-fill ${r.flagged_for_review ? "flagged" : ""}`} style={{ width: `${Math.min(100, r.manual_review_probability * 100)}%` }} />
        <span className="risk-threshold" style={{ left: `${r.flag_threshold * 100}%` }} />
      </span>
      {r.flagged_for_review && <span className="pill pill-warning">Flagged</span>}
    </div>
  );
}

function StudentCell({ s }) {
  return (
    <>
      <div className="strong">{s.name}</div>
      <div className="muted small">{s.usn}</div>
    </>
  );
}

function Bars({ rows, label, value }) {
  const max = Math.max(1, ...rows.map(value));
  return (
    <ul className="bars">
      {rows.map((r) => (
        <li key={label(r)} className="bar-row">
          <span className="bar-label">{label(r)}</span>
          <span className="bar-track"><span className="bar-fill" style={{ width: `${(value(r) / max) * 100}%` }} /></span>
          <span className="bar-value">{value(r)}</span>
        </li>
      ))}
    </ul>
  );
}

// ---------- page ----------
export default function AdminPage() {
  const { ready, error: guardError } = useRequireAdmin();
  const [sort, setSort] = useState("oldest");
  const [openId, setOpenId] = useState(null); // the application shown in the review panel
  const [config, setConfig] = useState(null); // request-type definitions: labels for the request details
  const overview = useSection("/api/admin/overview", ready);
  const pending = useSection(`/api/admin/applications/pending?sort=${sort}`, ready);
  const flagged = useSection("/api/admin/applications/flagged", ready);
  const anomalies = useSection("/api/admin/transactions/anomalies", ready);
  const forecast = useSection("/api/admin/forecast", ready);

  useEffect(() => {
    if (ready) apiGet("/api/request-types").then(setConfig).catch(() => {}); // labels fall back to raw field names
  }, [ready]);

  const [refreshKey, setRefreshKey] = useState(0); // bumps to reload the searchable list after a review action
  const refreshAll = () => { [overview, pending, flagged, anomalies, forecast].forEach((s) => s.reload()); setRefreshKey((k) => k + 1); };

  if (guardError) {
    return (
      <main className="container narrow">
        <Alert title="We couldn't check your account">{guardError}</Alert>
      </main>
    );
  }
  if (!ready) return <PageLoading label="Checking your account…" />;

  const totals = overview.data?.totals;
  return (
    <main className="container">
      <PageHeader
        title="Admin dashboard"
        subtitle="What needs attention, with model-based decision support. You make the final call."
        actions={<button className="btn btn-secondary" onClick={refreshAll}>Refresh</button>}
      />

      <div className="summary-bar cols-4" aria-label="Headline numbers">
        <div><div className="num">{totals ? totals.pending : "–"}</div><div className="lbl">In the admin queue</div></div>
        <div><div className="num">{totals ? totals.flagged_by_risk : "–"}</div><div className="lbl">Flagged by risk score</div></div>
        <div><div className="num">{totals ? totals.anomalous_transactions : "–"}</div><div className="lbl">Anomalous payments</div></div>
        <div><div className="num">{totals ? totals.applications : "–"}</div><div className="lbl">All applications</div></div>
      </div>

      {openId && <ReviewPanel key={openId} id={openId} config={config} onChanged={refreshAll} onClose={() => setOpenId(null)} />}

      <Section
        title="Admin queue"
        state={pending}
        note="Paid applications waiting for review, and applications whose eligibility needs a person to verify the documents."
        actions={
          <div className="seg" role="group" aria-label="Sort the queue">
            <button className={sort === "oldest" ? "on" : ""} aria-pressed={sort === "oldest"} onClick={() => setSort("oldest")}>Oldest first</button>
            <button className={sort === "risk" ? "on" : ""} aria-pressed={sort === "risk"} onClick={() => setSort("risk")}>Highest risk first</button>
          </div>
        }
      >
        {(d) => {
          if (d.items.length === 0) return <EmptyState title="The queue is empty">Nothing is waiting for review.</EmptyState>;
          const defaulted = [...new Set(d.items.flatMap((i) => i.inputs_defaulted))];
          return (
            <>
              <div className="table-scroll">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Application</th><th>Student</th><th>Why it is here</th><th>Waiting</th>
                      <th>Review risk</th><th>Payment</th><th><span className="sr-only">Action</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {d.items.map((i) => (
                      <tr key={i.id}>
                        <td><div className="strong">#{i.id}</div><div className="muted small">{i.document_type.name}</div></td>
                        <td className="nowrap"><StudentCell s={i.student} /></td>
                        <td>
                          <StatusPill status={i.status} label={i.queue_reason} />
                          {i.status === "MANUAL_REVIEW" && i.eligibility.reasons.length > 0 && (
                            <ul className="reason-list small">{i.eligibility.reasons.map((r, k) => <li key={k}>{typeof r === "string" ? r : r.message}</li>)}</ul>
                          )}
                        </td>
                        <td className="nowrap">{formatWait(i.waiting_hours)}</td>
                        <td><RiskCell item={i} /></td>
                        <td>{i.payment_anomaly ? <span className="pill pill-danger">Anomalous</span> : <span className="muted small">Normal</span>}</td>
                        <td className="nowrap">
                          <button className="btn btn-secondary btn-sm" onClick={() => setOpenId(i.id)} aria-label={`Review application ${i.id}`}>Review</button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="hint">
                Review risk is the model&apos;s probability that an application will need manual review. It is not an eligibility decision.
                {defaulted.length > 0 && <> Inputs the portal does not record were set to the model&apos;s default: {defaulted.join(", ")}.</>}
              </p>
            </>
          );
        }}
      </Section>

      <ApplicationsExplorer onOpen={setOpenId} refreshKey={refreshKey} />

      <Section title="Flagged by risk score" state={flagged}
        note={flagged.data ? `Queued applications at or above the ${pct(flagged.data.flag_threshold)} review-probability threshold (${flagged.data.scored_count} scored).` : undefined}>
        {(d) =>
          d.items.length === 0 ? (
            <EmptyState title="Nothing is flagged">No scored application is at or above the threshold.</EmptyState>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead><tr><th>Application</th><th>Student</th><th>Review risk</th><th>Student record</th></tr></thead>
                <tbody>
                  {d.items.map((i) => (
                    <tr key={i.id}>
                      <td><div className="strong">#{i.id}</div><div className="muted small">{i.document_type.name}</div></td>
                      <td className="nowrap"><StudentCell s={i.student} /></td>
                      <td><RiskCell item={i} /></td>
                      <td className="small">CGPA {Number(i.student.cgpa).toFixed(2)} · {i.student.backlog_count} backlog{i.student.backlog_count === 1 ? "" : "s"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        }
      </Section>

      <Section title="Anomalous payments" state={anomalies}
        note="Payment attempts the anomaly model or the fee-amount check flags. Nothing is blocked automatically.">
        {(d) => (
          <>
            {d.items.length === 0 ? (
              <EmptyState title="No anomalous payments">{d.total_scored} payment attempt{d.total_scored === 1 ? "" : "s"} checked.</EmptyState>
            ) : (
              <div className="table-scroll">
                <table className="data-table">
                  <thead><tr><th>When</th><th>Application</th><th>Student</th><th>Attempt</th><th>Amount</th><th>Why flagged</th></tr></thead>
                  <tbody>
                    {d.items.map((t) => (
                      <tr key={t.transaction_id}>
                        <td className="small">{formatDateTime(t.transacted_at)}</td>
                        <td><div className="strong">#{t.application_id}</div><div className="muted small">{t.document_type.name}</div></td>
                        <td className="nowrap"><StudentCell s={t.student} /></td>
                        <td className="small">
                          #{t.attempt_index} · {t.payment_status.toLowerCase()}
                          {t.failed_attempts_before > 0 && <div className="muted">{t.failed_attempts_before} failed before</div>}
                        </td>
                        <td>{formatRupees(t.amount)}</td>
                        <td className="small">
                          {t.model_flagged && <div>Unusual pattern <span className="muted">(score {t.anomaly_score.toFixed(2)} ≥ {t.threshold.toFixed(2)})</span></div>}
                          {t.rule_flags.includes("AMOUNT_MISMATCH") && <div>Amount differs from the fee schedule</div>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {d.items.length > 0 && <p className="hint">{d.anomalous_count} of {d.total_scored} payment attempts flagged.</p>}
          </>
        )}
      </Section>

      <Section title="Demand and turnaround forecast" state={forecast}
        note={forecast.data ? `Expected new applications on ${formatDate(forecast.data.demand.forecast_for)}, the day after the model's simulated history ends (${formatDate(forecast.data.demand.history_ends)}). It does not read the live database.` : undefined}>
        {(d) => (
          <>
            <div className="table-scroll">
              <table className="data-table">
                <thead><tr><th>Document</th><th>Expected applications</th><th>Recent daily average</th></tr></thead>
                <tbody>
                  {d.demand.per_document_type.map((r) => (
                    <tr key={r.document_type}>
                      <td>{codeLabel(r.document_type)}</td>
                      <td className="strong">{r.expected_applications.toFixed(1)}</td>
                      <td className="muted">{r.recent_daily_mean_7d.toFixed(1)}</td>
                    </tr>
                  ))}
                  <tr className="total-row"><td>All documents</td><td className="strong">{d.demand.total_expected.toFixed(1)}</td><td /></tr>
                </tbody>
              </table>
            </div>
            <p className="hint">
              Model error on held-out simulated days: {d.demand.model_test_mae.toFixed(2)} applications per day, against {d.demand.baseline_test_mae.toFixed(2)} for simply repeating the same day last week.
            </p>
          </>
        )}
      </Section>

      <Section title="Analytics" state={overview} note="Counts of the rows currently in the database.">
        {(d) => (
          <div className="analytics-grid">
            <div>
              <h3 className="subhead">Applications by status</h3>
              {d.by_status.length ? <Bars rows={d.by_status} label={(r) => r.label} value={(r) => r.count} /> : <p className="muted">No applications yet.</p>}
            </div>
            <div>
              <h3 className="subhead">Applications by document</h3>
              {d.by_document_type.length ? <Bars rows={d.by_document_type} label={(r) => codeLabel(r.code)} value={(r) => r.count} /> : <p className="muted">No applications yet.</p>}
            </div>
            <div>
              <h3 className="subhead">Submissions, last 14 days</h3>
              <DayBars days={d.submissions_last_14_days} />
            </div>
            <div>
              <h3 className="subhead">Payments (sandbox)</h3>
              <dl className="summary-list">
                <dt>Attempts</dt><dd>{d.payments.attempts}</dd>
                <dt>Successful</dt><dd>{d.payments.successful}</dd>
                <dt>Failed</dt><dd>{d.payments.failed}</dd>
                <dt>Pending</dt><dd>{d.payments.pending}</dd>
                <dt>Collected</dt><dd>{formatRupees(d.payments.sandbox_amount_collected)}</dd>
              </dl>
            </div>
          </div>
        )}
      </Section>

      <p className="hint admin-foot">
        The three models were trained on simulated data; no real KLE Tech records were used. Everything here is decision support: approving or rejecting
        applications is not part of this dashboard yet.
      </p>
    </main>
  );
}

function DayBars({ days }) {
  const max = Math.max(1, ...days.map((d) => d.count));
  const total = days.reduce((n, d) => n + d.count, 0);
  return (
    <div role="img" aria-label={`${total} submissions over the last 14 days`}>
      <div className="day-bars">
        {days.map((d) => (
          <div key={d.date} className="day-col" title={`${formatDate(d.date)}: ${d.count}`}>
            <span className="day-count">{d.count || ""}</span>
            <span className="day-bar" style={{ height: `${(d.count / max) * 100}%` }} />
            <span className="day-label">{d.date.slice(8)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
