"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { apiDownload, apiGet, apiPostAuth, apiPostFormWithProgress } from "../../../lib/api";
import { useRequireAuth } from "../../../lib/useRequireAuth";
import { describeFormData } from "../../../lib/requestForm";
import { REFUND_LABELS, formatBytes, formatDate, formatDateTime, formatRupees, refundTone } from "../../../lib/status";
import PriceBreakdown from "../../components/PriceBreakdown";
import { isSafeTrackingUrl } from "../../../lib/tracking";
import { PROCESSING_LABELS, membersOf, processableDocuments, processingTone, topLevelDocuments } from "../../../lib/documents";
import { Alert, PageLoading, Spinner, StatusPill } from "../../components/ui";

const POLL_MS = 1500;
const MAX_POLLS = 80; // ~2 minutes: polling only runs while a processing request is in flight, and is capped

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const WATCH_MS = 8000; // how often the page re-checks while the application is waiting on an administrator
const WATCHED = ["MANUAL_REVIEW", "PAYMENT_COMPLETED", "UNDER_REVIEW", "VERIFIED"];

// The reason an administrator gave when rejecting (stored on the history row as "Rejected: <reason>").
function rejectionReason(app) {
  for (let i = app.history.length - 1; i >= 0; i--) {
    if (app.history[i].status === "REJECTED") return (app.history[i].note || "").replace(/^Rejected:\s*/, "");
  }
  return "";
}

const PAID_OR_LATER = ["ADDITIONAL_DOCUMENTS_REQUIRED", "PAYMENT_COMPLETED", "UNDER_REVIEW", "VERIFIED", "REJECTED", "DOCUMENT_GENERATED"];

// ---- derived view state (display only: every outcome below comes from the backend's data) ----

// Only the files that get read count: a ZIP's container row is not read, the files inside it are.
const ocrSucceededForAll = (app) =>
  processableDocuments(app.documents).every((d) => d.ocr_result && d.ocr_result.status === "SUCCESS");

const ocrHasFailure = (app) => processableDocuments(app.documents).some((d) => d.ocr_result?.status === "FAILED");

// Should this page start automatic processing on load? Only from the two states the backend's
// /process endpoint can advance: SUBMITTED, or OCR_COMPLETED where every file was read fine.
function needsAutoProcessing(app) {
  if (app.status === "SUBMITTED") return true;
  if (app.status !== "OCR_COMPLETED") return false;
  // A ZIP bundle is judged even when some of its files could not be read (the backend then names them and sends it to a person).
  const files = processableDocuments(app.documents);
  const hasZipFiles = app.documents.some((d) => d.parent_document_id);
  return ocrSucceededForAll(app) || (hasZipFiles && files.every((d) => d.ocr_result));
}

function latestEligibilityEntry(app) {
  for (let i = app.history.length - 1; i >= 0; i--) {
    if (["ELIGIBLE", "NOT_ELIGIBLE"].includes(app.history[i].status)) return app.history[i];
  }
  return null;
}

function hasPendingTransaction(app) {
  return app.transactions.some((t) => t.payment_status === "PENDING");
}

function buildSteps(app, processing, processError) {
  const s = app.status;
  const ocrBad = s === "OCR_COMPLETED" && ocrHasFailure(app);
  const steps = [];

  steps.push({ title: "Application submitted", state: "done", detail: formatDateTime(app.submitted_at) });

  if (s === "SUBMITTED") {
    steps.push({
      title: "Extracting document information",
      state: processError ? "error" : "active",
      detail: processError ? "Processing could not be completed" : "Reading your uploaded documents…",
    });
  } else if (ocrBad) {
    steps.push({ title: "Extracting document information", state: "error", detail: "Some documents could not be read" });
  } else {
    steps.push({ title: "Extracting document information", state: "done", detail: "Documents processed" });
  }

  if (s === "SUBMITTED" || ocrBad) {
    steps.push({ title: "Checking eligibility", state: "pending", detail: "Waits for document processing" });
  } else if (s === "OCR_COMPLETED") {
    steps.push({
      title: "Checking eligibility",
      state: processError ? "error" : "active",
      detail: processError ? "Processing could not be completed" : "Checking against the eligibility rules…",
    });
  } else if (s === "NOT_ELIGIBLE") {
    steps.push({ title: "Checking eligibility", state: "error", detail: "Not eligible" });
  } else if (s === "MANUAL_REVIEW") {
    steps.push({ title: "Checking eligibility", state: "action", detail: "Needs verification by a person" });
  } else {
    steps.push({ title: "Checking eligibility", state: "done", detail: "Eligible" });
  }

  if (s === "ELIGIBLE") steps.push({ title: "Payment", state: "action", detail: "Action needed: pay the fee" });
  else if (s === "PAYMENT_PENDING") steps.push({ title: "Payment", state: "action", detail: "Payment not completed yet" });
  else if (PAID_OR_LATER.includes(s)) steps.push({ title: "Payment", state: "done", detail: "Payment received (sandbox)" });
  else if (s === "NOT_ELIGIBLE") steps.push({ title: "Payment", state: "pending", detail: "Not available for this application" });
  else if (s === "MANUAL_REVIEW") steps.push({ title: "Payment", state: "pending", detail: "On hold until the application is verified" });
  else steps.push({ title: "Payment", state: "pending", detail: "Available once you are eligible" });

  if (s === "PAYMENT_COMPLETED") steps.push({ title: "Review and issue", state: "active", detail: "Waiting for an administrator to review your application" });
  else if (s === "UNDER_REVIEW") steps.push({ title: "Review and issue", state: "active", detail: "An administrator is reviewing your application" });
  else if (s === "VERIFIED") steps.push({ title: "Review and issue", state: "active", detail: "Verified. Your document will be uploaded here when ready" });
  else if (s === "DOCUMENT_GENERATED") steps.push({ title: "Review and issue", state: "done", detail: "Your document is ready to download" });
  else if (s === "ADDITIONAL_DOCUMENTS_REQUIRED") steps.push({ title: "Review and issue", state: "action", detail: "Action needed: upload the additional documents requested" });
  else if (s === "REJECTED") steps.push({ title: "Review and issue", state: "error", detail: "Rejected" });
  else steps.push({ title: "Review and issue", state: "pending", detail: "Starts after payment" });

  return steps;
}

function StepDot({ state, index }) {
  if (state === "done") return <span className="step-dot" aria-hidden="true">✓</span>;
  if (state === "error") return <span className="step-dot" aria-hidden="true">✕</span>;
  if (state === "action") return <span className="step-dot" aria-hidden="true">!</span>;
  if (state === "active") return <span className="step-dot" aria-hidden="true"><span className="spinner" style={{ width: 14, height: 14, borderWidth: 2 }} /></span>;
  return <span className="step-dot" aria-hidden="true">{index + 1}</span>;
}

const STATE_TEXT = { done: "completed", active: "in progress", action: "action needed", error: "problem", pending: "not started" };

// ---- page ----

function AdditionalDocumentsPanel({ app, onDone }) {
  const open = app.additional_requests.find((r) => r.status === "OPEN");
  const [files, setFiles] = useState({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sending = useRef(false);
  if (!open) return null;
  const complete = open.required_documents.every((d) => files[d.index]);

  async function send() {
    if (sending.current || !complete) return;
    sending.current = true;
    setBusy(true);
    setError("");
    const fd = new FormData();
    open.required_documents.forEach((d) => { fd.append("files", files[d.index]); fd.append("item_indexes", String(d.index)); });
    try {
      onDone(await apiPostFormWithProgress(`/api/applications/${app.id}/additional-documents`, fd));
    } catch (e) {
      setError(e.message);
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="addl-h">
      <h2 id="addl-h">Additional documents required</h2>
      <Alert tone="warning" title="The administrator needs more documents">
        {open.reason} <strong>No new payment is needed</strong> — your original payment stays on this application.
      </Alert>
      {error && <Alert title="Could not upload">{error}</Alert>}
      {open.required_documents.map((d) => (
        <div className="field" key={d.index}>
          <label htmlFor={`addl-${d.index}`}>{d.label} <span className="req" aria-hidden="true">*</span></label>
          <input id={`addl-${d.index}`} type="file" accept=".pdf,.jpg,.jpeg,.png,.zip" disabled={busy}
            onChange={(e) => setFiles((f) => ({ ...f, [d.index]: e.target.files[0] }))} />
          {files[d.index] && <p className="hint">{files[d.index].name} ({formatBytes(files[d.index].size)})</p>}
        </div>
      ))}
      <button type="button" className="btn btn-primary" disabled={!complete || busy} onClick={send}>
        {busy ? "Uploading…" : "Submit additional documents"}
      </button>
    </section>
  );
}

function RequestHistory({ requests }) {
  return (
    <section className="card" aria-labelledby="reqhist-h">
      <h2 id="reqhist-h">Additional document requests</h2>
      {requests.map((r) => (
        <div key={r.id} style={{ marginBottom: 12 }}>
          <p><strong>{formatDateTime(r.requested_at)}</strong> — {r.status === "OPEN" ? "waiting for you" : r.status === "FULFILLED" ? `answered ${formatDateTime(r.fulfilled_at)}` : "closed"}</p>
          <p className="muted small">{r.reason}</p>
          <ul className="request-list">
            {r.required_documents.map((d) => (
              <li key={d.index}>{d.label}{r.documents.filter((x) => x.additional_item_index === d.index).map((x) => ` — ${x.original_filename}`)}</li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function RefundPanel({ refund }) {
  return (
    <section className="card" aria-labelledby="refund-h">
      <div className="card-head">
        <h2 id="refund-h">Refund</h2>
        {refund.is_sandbox && <span className="sandbox-tag">Sandbox refund</span>}
      </div>
      <p><span className={`pill pill-${refundTone(refund.status)}`}>{REFUND_LABELS[refund.status] || refund.status}</span> <strong>{formatRupees(refund.amount)}</strong></p>
      {refund.is_sandbox && <p className="hint">This is a sandbox: no real money was taken, and none is returned. A real refund needs a configured payment gateway.</p>}
      {refund.status !== "REFUNDED" && <p className="hint">It is shown as “Refunded” only after the payment provider confirms it.</p>}
      {refund.failure_reason && refund.status === "REFUND_FAILED" && <p className="muted small">Reason: {refund.failure_reason}</p>}
      <ul className="refund-events">
        {refund.events.map((e, i) => <li key={i}>{formatDateTime(e.at)} — {REFUND_LABELS[e.status] || e.status}{e.note ? `: ${e.note}` : ""}</li>)}
      </ul>
    </section>
  );
}

// One uploaded file with its processing status. A ZIP is shown as "unpacked" with each of its files listed beneath it, each with
// its own status, so one unreadable file is visible without hiding the others.
function DocumentItem({ d, all, processing, docLabel, nested = false }) {
  const r = d.ocr_result;
  const f = r?.extracted_fields;
  const kids = membersOf(d, all);
  return (
    <div className="doc-item" style={nested ? { marginLeft: 18 } : undefined}>
      <div className="doc-top">
        <div>
          {!nested && d.document_category && <div className="small muted">{docLabel(d.document_category) || d.document_category}</div>}
          <div className="doc-name">{d.original_filename}</div>
          <div className="doc-meta">{formatBytes(d.size_bytes)}{!nested && <> · uploaded {formatDateTime(d.uploaded_at)}</>}{kids.length > 0 && <> · {kids.length} file{kids.length === 1 ? "" : "s"} inside</>}</div>
        </div>
        {kids.length > 0 ? (
          <span className="pill pill-neutral">{PROCESSING_LABELS.EXTRACTED}</span>
        ) : !r ? (
          <span className="pill pill-neutral">{processing ? "Reading…" : "Waiting"}</span>
        ) : (
          <span className={`pill pill-${processingTone(d.processing_status)}`}>{r.status === "SUCCESS" ? "Information extracted" : PROCESSING_LABELS.OCR_FAILED}</span>
        )}
      </div>
      {r?.status === "FAILED" && (
        <p className="small muted" style={{ margin: "8px 0 0" }}>{r.error_message || "This file could not be processed."}</p>
      )}
      {r?.status === "SUCCESS" && (
        <>
          <div className="fields">
            <span>Words found: <b>{f?.word_count ?? 0}</b></span>
            <span>USN: <b>{f?.detected_usns?.length ? f.detected_usns.join(", ") : "not detected"}</b></span>
            <span>CGPA-like values: <b>{f?.detected_cgpa_like_numbers?.length ? f.detected_cgpa_like_numbers.join(", ") : "none"}</b></span>
            <span>Dates: <b>{f?.detected_dates?.length ? f.detected_dates.join(", ") : "none"}</b></span>
          </div>
          {r.raw_text ? (
            <details className="ocr-text">
              <summary>View extracted text</summary>
              <pre>{r.raw_text}</pre>
            </details>
          ) : (
            <p className="small muted" style={{ margin: "8px 0 0" }}>No text was detected in this file.</p>
          )}
        </>
      )}
      {kids.map((k) => <DocumentItem key={k.id} d={k} all={all} processing={processing} docLabel={docLabel} nested />)}
    </div>
  );
}

function AddressLines({ a }) {
  return (
    <div className="addr-block">
      {[a.recipient_name, a.line1, a.line2, [a.city, a.state, a.postal_code].filter(Boolean).join(", "), a.country, a.contact_number && `Phone: ${a.contact_number}`]
        .filter(Boolean).join("\n")}
    </div>
  );
}

// Where the document is being posted and how far it has got. Everything here was entered by an administrator: there is no
// automatic courier feed, so "not dispatched yet" simply means nothing has been recorded.
function DeliveryPanel({ app }) {
  const t = app.tracking;
  const dispatched = t && !["NOT_DISPATCHED", "READY_FOR_DISPATCH"].includes(t.status);
  return (
    <section className="card" aria-labelledby="delivery-h">
      <h2 id="delivery-h">Delivery by post</h2>
      {app.delivery_address && (<><h3 className="small">Posting to</h3><AddressLines a={app.delivery_address} /></>)}
      {!t || t.status === "NOT_DISPATCHED" ? (
        <p><span className="pill pill-neutral">Not dispatched yet</span> <span className="muted small">Tracking details appear here once the Examination Section posts the document.</span></p>
      ) : (
        <>
          <p><span className="pill pill-info">{t.status_label}</span></p>
          {dispatched && (
            <dl className="summary-list">
              <dt>Courier / postal service</dt><dd>{t.provider}</dd>
              <dt>Tracking ID</dt><dd><strong>{t.tracking_id}</strong></dd>
              <dt>Dispatch date</dt><dd>{formatDate(t.dispatch_date)}</dd>
            </dl>
          )}
          {isSafeTrackingUrl(t.tracking_url) && (
            <p><a href={t.tracking_url} target="_blank" rel="noopener noreferrer nofollow">Track on the courier&apos;s website</a></p>
          )}
          <h3 className="small">Updates</h3>
          <ul className="tracking-steps">{t.events.map((e, i) => <li key={i}>{formatDateTime(e.at)} — {e.status_label}</li>)}</ul>
        </>
      )}
    </section>
  );
}

function AcknowledgementPanel({ app }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  async function download() {
    setBusy(true);
    setErr("");
    try { await apiDownload(`/api/applications/${app.id}/payment-acknowledgement`, `Payment_Acknowledgement_${app.id}.pdf`); }
    catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <section className="card" aria-labelledby="ack-h">
      <h2 id="ack-h">Payment acknowledgement</h2>
      <p className="muted small">A PDF confirming the payment recorded for this application{app.transactions.some((t) => t.is_sandbox && t.payment_status === "SUCCESS") ? " (marked as a sandbox/test payment)" : ""}. It is not a tax invoice or an official university receipt.</p>
      {err && <Alert title="Could not download">{err}</Alert>}
      <button type="button" className="btn btn-secondary" onClick={download} disabled={busy}>{busy ? "Preparing…" : "Download acknowledgement (PDF)"}</button>
    </section>
  );
}

export default function ApplicationDetailPage() {
  const { id } = useParams();
  const ready = useRequireAuth();

  const [app, setApp] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [processing, setProcessing] = useState(false);
  const [processError, setProcessError] = useState("");
  const [payBusy, setPayBusy] = useState(false);
  const [payError, setPayError] = useState("");
  const [payNotice, setPayNotice] = useState(null);
  const [justSubmitted, setJustSubmitted] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState("");
  const [config, setConfig] = useState(null); // request-type definitions: used only for field/document labels

  const mounted = useRef(true);
  const autoStarted = useRef(false); // automatic processing starts at most once per page visit
  const processInFlight = useRef(false);
  const payInFlight = useRef(false);

  // OCR -> eligibility via the backend's /process endpoint (idempotent, serialised per application).
  // While the request is in flight we poll the real application record so the student sees each
  // genuine status change; polling stops as soon as the request returns (and is capped).
  const runProcessing = useCallback(
    async ({ retry = false } = {}) => {
      if (processInFlight.current) return;
      processInFlight.current = true;
      setProcessing(true);
      setProcessError("");
      let stopped = false;
      (async () => {
        for (let i = 0; i < MAX_POLLS && !stopped; i++) {
          await sleep(POLL_MS);
          if (stopped) break;
          try {
            const fresh = await apiGet(`/api/applications/${id}`, { auth: true });
            if (!stopped && mounted.current) setApp(fresh);
          } catch {
            /* a missed poll is harmless: the main request below reports real failures */
          }
        }
      })();
      try {
        const updated = await apiPostAuth(`/api/applications/${id}/process${retry ? "?retry_ocr=true" : ""}`);
        if (mounted.current) setApp(updated);
      } catch (err) {
        if (mounted.current) setProcessError(err.message);
      } finally {
        stopped = true;
        processInFlight.current = false;
        if (mounted.current) setProcessing(false);
      }
    },
    [id],
  );

  useEffect(() => {
    if (ready) apiGet("/api/request-types").then(setConfig).catch(() => {}); // labels fall back to raw names
  }, [ready]);

  useEffect(() => {
    if (!ready) return;
    mounted.current = true;
    setJustSubmitted(new URLSearchParams(window.location.search).get("submitted") === "1");
    apiGet(`/api/applications/${id}`, { auth: true })
      .then((a) => {
        if (!mounted.current) return;
        setApp(a);
        if (!autoStarted.current && needsAutoProcessing(a)) {
          autoStarted.current = true;
          runProcessing();
        }
      })
      .catch((err) => mounted.current && setLoadError(err.message));
    return () => {
      mounted.current = false;
    };
  }, [ready, id, runProcessing]);

  async function refresh() {
    if (refreshing || processInFlight.current) return;
    setRefreshing(true);
    try {
      setApp(await apiGet(`/api/applications/${id}`, { auth: true }));
    } catch (err) {
      setLoadError(err.message);
    } finally {
      setRefreshing(false);
    }
  }

  // Live tracking: while the application waits on an administrator, quietly re-check so the outcome appears without the
  // student having to press Refresh. Stops by itself once the status is final (or the tab is hidden).
  useEffect(() => {
    if (!ready || !app || !WATCHED.includes(app.status)) return undefined;
    const timer = setInterval(async () => {
      if (document.hidden || processInFlight.current || payInFlight.current) return;
      try {
        const fresh = await apiGet(`/api/applications/${id}`, { auth: true });
        if (mounted.current) setApp(fresh);
      } catch {
        /* a missed check is harmless: the next one tries again */
      }
    }, WATCH_MS);
    return () => clearInterval(timer);
  }, [ready, app, id]);

  async function downloadDocument() {
    if (downloading) return;
    setDownloading(true);
    setDownloadError("");
    try {
      await apiDownload(`/api/applications/${id}/document`, app.generated_document.filename);
    } catch (err) {
      setDownloadError(err.message);
    } finally {
      setDownloading(false);
    }
  }

  // Explicit, student-initiated payment actions only. Never called automatically.
  async function payAction(path, body, notice) {
    if (payInFlight.current) return;
    payInFlight.current = true;
    setPayBusy(true);
    setPayError("");
    setPayNotice(null);
    try {
      const updated = await apiPostAuth(`/api/applications/${id}${path}`, body);
      setApp(updated);
      if (notice) setPayNotice(notice(updated));
    } catch (err) {
      setPayError(err.message);
    } finally {
      payInFlight.current = false;
      setPayBusy(false);
    }
  }

  if (loadError && !app) {
    return (
      <main className="container narrow">
        <Alert title="We couldn't open this application">{loadError}</Alert>
        <Link href="/dashboard" className="btn btn-secondary">Back to dashboard</Link>
      </main>
    );
  }
  if (!ready || !app) return <PageLoading label="Loading application…" />;

  const s = app.status;
  const steps = buildSteps(app, processing, processError);
  // The decision comes from the backend (eligibility_result); older rows fall back to the history entry.
  const result = app.eligibility_result;
  const legacyEntry = result ? null : latestEligibilityEntry(app);
  const outcome = result?.outcome || (legacyEntry ? (legacyEntry.status === "ELIGIBLE" ? "ELIGIBLE" : "INELIGIBLE") : null);
  const reasonList = result
    ? result.reasons.map((r) => r.message)
    : legacyEntry?.status === "NOT_ELIGIBLE" && legacyEntry.note ? legacyEntry.note.split("; ") : [];
  const payAllowed = outcome === "ELIGIBLE";
  const requestType = config?.request_types.find((t) => t.code === app.document_type.code);
  const docLabel = (code) => requestType?.documents.find((d) => d.code === code)?.label;
  const ocrBad = s === "OCR_COMPLETED" && ocrHasFailure(app);
  const pending = hasPendingTransaction(app);
  const lastTxn = app.transactions[app.transactions.length - 1];
  const lastFailed = lastTxn && lastTxn.payment_status === "FAILED";
  const successTxn = app.transactions.find((t) => t.payment_status === "SUCCESS");
  const payable = s === "ELIGIBLE" || s === "PAYMENT_PENDING";
  const stuck = !processing && processError; // processing failed unexpectedly (not a per-file OCR failure)

  return (
    <main className="container">
      <Link href="/dashboard" className="back-link">← Back to dashboard</Link>
      <header className="page-header">
        <div>
          <h1>{app.document_type.name}</h1>
          <p className="subtitle">Application #{app.id} · submitted {formatDateTime(app.submitted_at)}</p>
        </div>
        <StatusPill status={s} label={app.status_label} />
      </header>

      {justSubmitted && ["SUBMITTED", "OCR_COMPLETED"].includes(s) && (
        <Alert tone="success" title="Application submitted">
          Your application and {app.documents.length} document{app.documents.length === 1 ? "" : "s"} were saved.
          We&apos;re now processing them automatically — you don&apos;t need to do anything.
        </Alert>
      )}

      <div className="detail-layout">
        {/* ---------- main column ---------- */}
        <div>
          <section className="card" aria-live="polite">
            <div className="card-head">
              <h2>Progress</h2>
              {processing && <Spinner label="Processing…" />}
            </div>
            <ol className="stepper">
              {steps.map((st, i) => (
                <li key={st.title} className={st.state}>
                  <StepDot state={st.state} index={i} />
                  <div>
                    <div className="step-title">
                      {st.title} <span className="sr-only">({STATE_TEXT[st.state]})</span>
                    </div>
                    <div className="step-detail">{st.detail}</div>
                  </div>
                </li>
              ))}
            </ol>
            {app.turnaround?.available && app.turnaround.expected_hours != null && (
              <p className="hint">
                Estimated turnaround: about {app.turnaround.expected_hours >= 24
                  ? `${Math.max(1, Math.round(app.turnaround.expected_hours / 24))} day${Math.round(app.turnaround.expected_hours / 24) === 1 ? "" : "s"}`
                  : `${Math.max(1, Math.round(app.turnaround.expected_hours))} hours`} (estimate, not a guarantee)
              </p>
            )}
            {app.turnaround?.available && app.turnaround.actual_hours != null && (
              <p className="hint">
                Completed in {app.turnaround.actual_hours >= 24
                  ? `${Math.max(1, Math.round(app.turnaround.actual_hours / 24))} day${Math.round(app.turnaround.actual_hours / 24) === 1 ? "" : "s"}`
                  : `${Math.max(1, Math.round(app.turnaround.actual_hours))} hours`}
              </p>
            )}
            {!app.turnaround?.available && app.turnaround?.note && (
              <p className="hint">{app.turnaround.note}</p>
            )}
          </section>

          {s === "REJECTED" && (
            <Alert title="Your application was rejected">
              {rejectionReason(app) || "No reason was recorded."} You can start a new application from your dashboard.
            </Alert>
          )}
          {s === "VERIFIED" && (
            <Alert tone="info" title="Your application was verified">
              The administrator will upload your document here when it is ready. This page updates by itself, so you don&apos;t need to do anything.
            </Alert>
          )}
          {s === "DOCUMENT_GENERATED" && app.generated_document && (
            <section className="card">
              <div className="card-head">
                <h2>Your document</h2>
                <StatusPill status="DOCUMENT_GENERATED" label="Ready" />
              </div>
              <div className="doc-ready">
                <div>
                  <div className="strong">{app.generated_document.filename}</div>
                  <div className="muted small">
                    {app.generated_document.reference_number && <>Reference {app.generated_document.reference_number} · </>}issued {formatDate(app.generated_document.generated_at)} · PDF, {formatBytes(app.generated_document.size_bytes)}
                  </div>
                </div>
                <button className="btn" onClick={downloadDocument} disabled={downloading}>
                  {downloading ? "Downloading…" : "Download PDF"}
                </button>
              </div>
              {downloadError && <Alert title="The download failed">{downloadError}</Alert>}
              <p className="hint">This is a project prototype document: it is not signed and is not an official document of the university.</p>
            </section>
          )}

          {/* processing problems */}
          {stuck && (
            <Alert title="Processing could not be completed" action={
              <button className="btn btn-sm" onClick={() => runProcessing()} disabled={processing}>Try again</button>
            }>
              {processError} Your application and uploaded documents are safe.
            </Alert>
          )}
          {ocrBad && !processing && (
            <Alert title="Some of your documents could not be read" action={
              <button className="btn btn-sm" onClick={() => runProcessing({ retry: true })} disabled={processing}>
                Retry document processing
              </button>
            }>
              Your application and files are saved. The eligibility check waits until every document has been read.
              You can retry now; if it keeps failing, submit a new application with clearer PDF, JPG or PNG files.
            </Alert>
          )}

          {/* eligibility outcome (the backend's decision and explanation) */}
          {outcome && (
            <section className="card">
              <div className="card-head">
                <h2>Eligibility</h2>
                <StatusPill
                  status={outcome === "ELIGIBLE" ? "ELIGIBLE" : outcome === "MANUAL_REVIEW" ? "MANUAL_REVIEW" : "NOT_ELIGIBLE"}
                  label={outcome === "ELIGIBLE" ? "Eligible" : outcome === "MANUAL_REVIEW" ? "Needs verification" : "Not eligible"}
                />
              </div>
              {outcome === "INELIGIBLE" && (
                <>
                  <p>This application is not eligible, so payment is not available. Reason{reasonList.length === 1 ? "" : "s"}:</p>
                  <ul className="reason-list">{reasonList.map((r) => <li key={r}>{r}</li>)}</ul>
                </>
              )}
              {outcome === "MANUAL_REVIEW" && (
                <>
                  <p>
                    Your eligibility could not be confirmed automatically, so a person needs to verify this application.
                    <strong> This is not a rejection.</strong> Payment is on hold until it has been verified.
                  </p>
                  <ul className="reason-list">{reasonList.map((r) => <li key={r}>{r}</li>)}</ul>
                  <p className="hint" style={{ marginTop: 12 }}>
                    An administrator will check this application. This page updates by itself when there is an outcome.
                  </p>
                </>
              )}
              {outcome === "ELIGIBLE" && result?.admin_confirmation && (
                <p style={{ marginBottom: 0 }}>
                  An administrator checked your documents and confirmed your eligibility.
                  {result.admin_confirmation.note && <> Note: {result.admin_confirmation.note}</>}
                </p>
              )}
              {outcome === "ELIGIBLE" && !result?.admin_confirmation && <p style={{ marginBottom: 0 }}>All automatic checks passed for this request.</p>}
              <p className="hint">
                These checks use the details and documents you provided.
                {result && result.eligibility_verified === false &&
                  " The requirements applied have not yet been confirmed against the university's official notice."}
              </p>
            </section>
          )}

          {app.status === "ADDITIONAL_DOCUMENTS_REQUIRED" && <AdditionalDocumentsPanel app={app} onDone={setApp} />}
          {app.additional_requests?.length > 0 && <RequestHistory requests={app.additional_requests} />}
          {app.refunds?.length > 0 && <RefundPanel refund={app.refunds[0]} />}
          {app.requires_postal && <DeliveryPanel app={app} />}
          {app.payment_acknowledgement_available && <AcknowledgementPanel app={app} />}

          {/* fee + payment */}
          {(payable || successTxn || app.transactions.length > 0) && s !== "NOT_ELIGIBLE" && (
            <section className="card">
              <div className="card-head">
                <h2>Fee and payment</h2>
                <span className="sandbox-tag">Sandbox payment</span>
              </div>

              <PriceBreakdown pricing={successTxn?.pricing_snapshot ?? lastTxn?.pricing_snapshot ?? app.pricing_snapshot}
                total={successTxn?.amount ?? lastTxn?.amount ?? app.fee_amount} label={`Fee for ${app.document_type.name}`} />
              <p className="hint">The total is calculated by the server. {app.fee_verified === false && "This fee is provisional (sandbox) and not yet confirmed against the university's schedule."}</p>
              {(successTxn || lastTxn) && (
                <p className="hint">Transaction ID: <strong>{(successTxn ?? lastTxn).transaction_ref}</strong></p>
              )}

              {payError && <Alert title="Payment action failed">{payError}</Alert>}
              {payNotice && <Alert tone={payNotice.tone} title={payNotice.title}>{payNotice.text}</Alert>}

              {s === "ELIGIBLE" && !payAllowed && (
                <Alert tone="warning" title="Eligibility needs to be re-checked">
                  This application has no confirmed eligibility decision, so payment is not available yet.
                </Alert>
              )}

              {s === "ELIGIBLE" && payAllowed && (
                <>
                  <p className="muted">
                    You are eligible. This is a sandbox: no real payment gateway is used and no money moves.
                  </p>
                  <button className="btn" disabled={payBusy}
                    onClick={() => payAction("/payment/initiate", { expected_amount: String(app.fee_amount) })}>
                    {payBusy ? "Starting…" : "Proceed to sandbox payment"}
                  </button>
                </>
              )}

              {s === "PAYMENT_PENDING" && pending && (
                <>
                  <p className="muted">
                    Sandbox gateway: choose the result to simulate. Nothing is charged and no real bank is contacted.
                  </p>
                  <div className="btn-row">
                    <button className="btn" disabled={payBusy}
                      onClick={() => payAction("/payment/complete", { outcome: "success", amount: String(lastTxn.amount) }, () => ({
                        tone: "success", title: "Payment successful", text: "The sandbox payment was recorded.",
                      }))}>
                      {payBusy ? "Processing…" : "Simulate successful payment"}
                    </button>
                    <button className="btn btn-danger-outline" disabled={payBusy}
                      onClick={() => payAction("/payment/complete", { outcome: "failure", amount: String(lastTxn.amount) }, () => ({
                        tone: "danger", title: "Payment failed", text: "The simulated payment failed. You can try again.",
                      }))}>
                      Simulate failed payment
                    </button>
                  </div>
                </>
              )}

              {s === "PAYMENT_PENDING" && !pending && (
                <>
                  <p className="muted">
                    {lastFailed ? "Your last payment attempt failed. Nothing was charged. You can start a new attempt." : "Start a new payment attempt."}
                  </p>
                  <button className="btn" disabled={payBusy}
                    onClick={() => payAction("/payment/initiate", { expected_amount: String(app.fee_amount) })}>
                    {payBusy ? "Starting…" : "Retry payment"}
                  </button>
                </>
              )}

              {PAID_OR_LATER.includes(s) && (
                <Alert tone="success" title="Payment received (sandbox)">
                  The sandbox payment succeeded.
                  {s === "REJECTED" && " See the refund status below."}
                </Alert>
              )}

              {app.transactions.length > 0 && (
                <div style={{ overflowX: "auto" }}>
                  <table className="txn-table">
                    <thead><tr><th>Attempt</th><th>When</th><th>Amount</th><th>Result</th></tr></thead>
                    <tbody>
                      {app.transactions.map((t, i) => (
                        <tr key={t.id}>
                          <td>#{i + 1}</td>
                          <td>{formatDateTime(t.transacted_at)}</td>
                          <td>{formatRupees(t.amount)}</td>
                          <td>
                            <span className={`pill pill-${t.payment_status === "SUCCESS" ? "success" : t.payment_status === "FAILED" ? "danger" : "warning"}`}>
                              {t.payment_status === "SUCCESS" ? "Successful" : t.payment_status === "FAILED" ? "Failed" : "Awaiting result"}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}

          {/* the request-specific details the student entered */}
          {app.form_data && (
            <section className="card">
              <h2 style={{ marginBottom: 14 }}>Request details</h2>
              <dl className="summary-list">
                {describeFormData(requestType, app.form_data).filter((e) => !e.table).map((e) => (
                  <Fragment key={e.label}><dt>{e.label}</dt><dd>{e.text}</dd></Fragment>
                ))}
              </dl>
              {describeFormData(requestType, app.form_data).filter((e) => e.table).map((e) => (
                <div key={e.label} className="table-scroll" style={{ marginTop: 14 }}>
                  <h3 className="small">{e.label}</h3>
                  <table className="entry-table">
                    <thead><tr>{e.table.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
                    <tbody>{e.table.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
                  </table>
                </div>
              ))}
            </section>
          )}

          {/* documents + OCR results */}
          <section className="card">
            <h2 style={{ marginBottom: 14 }}>Submitted documents</h2>
            {app.documents.length === 0 ? (
              <p className="muted">No files were uploaded with this application.</p>
            ) : (
              topLevelDocuments(app.documents).map((d) => (
                <DocumentItem key={d.id} d={d} all={app.documents} processing={processing} docLabel={docLabel} />
              ))
            )}
          </section>
        </div>

        {/* ---------- side column ---------- */}
        <aside>
          <section className="card">
            <h2 style={{ marginBottom: 14 }}>Application summary</h2>
            <dl className="summary-list">
              <dt>Application</dt><dd>#{app.id}</dd>
              <dt>Document</dt><dd>{app.document_type.name}</dd>
              <dt>Submitted</dt><dd>{formatDate(app.submitted_at)}</dd>
              <dt>Status</dt><dd><StatusPill status={s} label={app.status_label} /></dd>
              <dt>Documents</dt><dd>{topLevelDocuments(app.documents).length} upload{topLevelDocuments(app.documents).length === 1 ? "" : "s"} ({processableDocuments(app.documents).length} file{processableDocuments(app.documents).length === 1 ? "" : "s"})</dd>
              <dt>Fee (sandbox)</dt><dd>{formatRupees(app.fee_amount)}{app.fee_verified === false && <span className="muted small"> · provisional</span>}</dd>
            </dl>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>Status timeline</h2>
              <button className="btn btn-secondary btn-sm" onClick={refresh} disabled={refreshing || processing}>
                {refreshing ? "Refreshing…" : "Refresh"}
              </button>
            </div>
            <ol className="timeline">
              {app.history.map((h, i) => (
                <li key={i}>
                  <div className="t-title">{h.status_label}</div>
                  {h.note && <div className="t-note">{h.note}</div>}
                  <div className="t-when">{formatDateTime(h.changed_at)}</div>
                </li>
              ))}
            </ol>
          </section>
        </aside>
      </div>
    </main>
  );
}
