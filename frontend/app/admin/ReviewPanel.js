"use client";

import { useEffect, useRef, useState } from "react";
import { API_BASE_URL, apiGet, apiOpenFile, apiPostAuth, apiPostFormWithProgress } from "../../lib/api";
import { getToken } from "../../lib/auth";
import { REFUND_LABELS, formatBytes, formatDateTime, formatRupees, refundTone } from "../../lib/status";
import { describeFormData } from "../../lib/requestForm";
import { TRACKING_STATUSES, needsConsignment, nextStatuses, trackingLabel } from "../../lib/tracking";
import { PROCESSING_LABELS, describeMethod, membersOf, processingTone, topLevelDocuments } from "../../lib/documents";
import { Alert, Spinner, StatusPill } from "../components/ui";

const MIN_REASON = 5; // mirrors the server's rule; the server is what enforces it

// Everything an administrator needs to decide one application, and the decision buttons. The server decides which
// actions are allowed for the current status (detail.actions); this component only shows them.
function RequestDocumentsBox({ id, onDone }) {
  const [items, setItems] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  async function send() {
    const documents = items.split("\n").map((x) => x.trim()).filter(Boolean);
    if (!documents.length) return setErr("List at least one document, one per line.");
    if (reason.trim().length < 5) return setErr("Add instructions for the student (at least 5 characters).");
    setBusy(true); setErr("");
    try { onDone(await apiPostAuth(`/api/admin/applications/${id}/request-documents`, { documents, reason: reason.trim() })); }
    catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <div className="decision-box">
      <h3>Request additional documents</h3>
      <p className="meta">The student uploads them on this same application; the original payment stays and no new payment is asked.</p>
      <label htmlFor={`req-items-${id}`}>Documents needed (one per line)</label>
      <textarea id={`req-items-${id}`} value={items} onChange={(e) => setItems(e.target.value)} />
      <label htmlFor={`req-reason-${id}`}>Instructions for the student</label>
      <textarea id={`req-reason-${id}`} value={reason} maxLength={1000} onChange={(e) => setReason(e.target.value)} />
      {err && <p className="field-error" role="alert">{err}</p>}
      <button className="btn" disabled={busy} onClick={send}>{busy ? "Sending…" : "Request documents"}</button>
    </div>
  );
}

function UploadDocumentBox({ id, onDone }) {
  const [file, setFile] = useState(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [err, setErr] = useState("");

  async function upload() {
    if (!file) {
      setErr("Choose a PDF document to upload.");
      return;
    }
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setErr("Only PDF documents can be uploaded here.");
      return;
    }
    const form = new FormData();
    form.append("file", file);
    setBusy(true);
    setErr("");
    try {
      onDone(await apiPostFormWithProgress(`/api/admin/applications/${id}/upload-document`, form, setProgress));
    } catch (e) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="decision-box">
      <h3>Upload issued document</h3>
      <p className="meta">Upload the PDF that the student should receive. The student can download it once it is uploaded.</p>
      <label htmlFor={`issued-document-${id}`}>PDF document</label>
      <input id={`issued-document-${id}`} type="file" accept=".pdf,application/pdf" onChange={(e) => setFile(e.target.files?.[0] || null)} />
      {err && <p className="field-error" role="alert">{err}</p>}
      {busy && <p className="meta" role="status">Uploading… {Math.round(progress * 100)}%</p>}
      <button className="btn" disabled={busy || !file} onClick={upload}>{busy ? "Uploading…" : "Upload document"}</button>
    </div>
  );
}

function RefundBox({ id, refund, actions, onDone }) {
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState("");
  async function run(kind) {
    setBusy(kind); setErr("");
    const path = kind === "initiate" ? "refund/initiate" : `refund/confirm?outcome=${kind === "confirm_success" ? "success" : "failure"}`;
    try { onDone(await apiPostAuth(`/api/admin/applications/${id}/${path}`, {})); }
    catch (e) { setErr(e.message); } finally { setBusy(""); }
  }
  const labels = { initiate: "Initiate sandbox refund", confirm_success: "Record provider confirmation: refunded", confirm_failure: "Record provider result: failed" };
  return (
    <div className="decision-box">
      <h3>Refund {refund.is_sandbox && <span className="sandbox-tag">Sandbox</span>}</h3>
      <p><span className={`pill pill-${refundTone(refund.status)}`}>{REFUND_LABELS[refund.status] || refund.status}</span> <strong>{formatRupees(refund.amount)}</strong>{refund.gateway_reference && <span className="meta"> · ref {refund.gateway_reference}</span>}</p>
      <p className="meta">No payment gateway is configured: this is a simulation and no money moves. “Refunded” can only be set by recording the provider’s confirmation.</p>
      <ul className="refund-events">{refund.events.map((e, i) => <li key={i}>{formatDateTime(e.at)} — {REFUND_LABELS[e.status] || e.status} ({e.actor}){e.note ? `: ${e.note}` : ""}</li>)}</ul>
      {err && <p className="field-error" role="alert">{err}</p>}
      <div className="btn-row">{actions.map((a) => <button key={a} className="btn" disabled={Boolean(busy)} onClick={() => run(a)}>{busy === a ? "Working…" : labels[a]}</button>)}</div>
    </div>
  );
}

function DeliveryBox({ id, d, onDone }) {
  const a = d.delivery_address;
  const t = d.tracking;
  const [f, setF] = useState({ status: t?.status || "NOT_DISPATCHED", provider: t?.provider || "", tracking_id: t?.tracking_id || "",
    dispatch_date: t?.dispatch_date || "", remarks: t?.remarks || "", tracking_url: t?.tracking_url || "" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const set = (k, v) => setF((x) => ({ ...x, [k]: v }));
  async function save() {
    setBusy(true); setErr("");
    try {
      const res = await fetch(`${API_BASE_URL}/api/admin/applications/${id}/tracking`, {
        method: "PUT", headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` },
        body: JSON.stringify({ ...f, provider: f.provider || null, tracking_id: f.tracking_id || null, dispatch_date: f.dispatch_date || null, tracking_url: f.tracking_url || null }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Could not save the tracking details.");
      onDone(body);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <div className="decision-box">
      <h3>Delivery by post</h3>
      <p className="meta">Personal data: visible to administrators handling this application and to the student.</p>
      <div className="addr-block">{[a.recipient_name, a.line1, a.line2, [a.city, a.state, a.postal_code].filter(Boolean).join(", "), a.country, a.contact_number && `Phone: ${a.contact_number}`].filter(Boolean).join("\n")}</div>
      {!d.can_track ? (
        <p className="meta">Tracking can be recorded once the document is ready (verified or uploaded).</p>
      ) : (
        <>
          <p className="meta">Entered by you: there is no automatic courier feed.</p>
          <label htmlFor={`tr-status-${id}`}>Delivery status</label>
          <select id={`tr-status-${id}`} value={f.status} onChange={(e) => set("status", e.target.value)}>
            {nextStatuses(t?.status).map((s) => <option key={s} value={s}>{trackingLabel(s)}</option>)}
          </select>
          <label htmlFor={`tr-prov-${id}`}>Courier / postal provider{needsConsignment(f.status) && " *"}</label>
          <input id={`tr-prov-${id}`} value={f.provider} maxLength={80} onChange={(e) => set("provider", e.target.value)} />
          <label htmlFor={`tr-id-${id}`}>Tracking ID{needsConsignment(f.status) && " *"}</label>
          <input id={`tr-id-${id}`} value={f.tracking_id} maxLength={80} onChange={(e) => set("tracking_id", e.target.value)} />
          <label htmlFor={`tr-date-${id}`}>Dispatch date{needsConsignment(f.status) && " *"}</label>
          <input id={`tr-date-${id}`} type="date" value={f.dispatch_date} onChange={(e) => set("dispatch_date", e.target.value)} />
          <label htmlFor={`tr-url-${id}`}>Provider tracking link (optional, https only)</label>
          <input id={`tr-url-${id}`} type="url" value={f.tracking_url} maxLength={500} onChange={(e) => set("tracking_url", e.target.value)} />
          <label htmlFor={`tr-rem-${id}`}>Remarks (internal: not shown to the student)</label>
          <textarea id={`tr-rem-${id}`} value={f.remarks} maxLength={1000} onChange={(e) => set("remarks", e.target.value)} />
          {err && <p className="field-error" role="alert">{err}</p>}
          <button className="btn" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save tracking"}</button>
        </>
      )}
      {t?.events?.length > 0 && (
        <ul className="refund-events">{t.events.map((e, i) => <li key={i}>{formatDateTime(e.at)} — {trackingLabel(e.status)} ({e.actor}){e.note ? `: ${e.note}` : ""}</li>)}</ul>
      )}
    </div>
  );
}

function ZipEntries({ appId, doc, onOpen }) {
  const [entries, setEntries] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let off = false;
    apiGet(`/api/admin/applications/${appId}/documents/${doc.id}/entries`, { auth: true })
      .then((r) => { if (!off) setEntries(r.entries); })
      .catch((e) => { if (!off) setErr(e.message); });
    return () => { off = true; };
  }, [appId, doc.id]);
  if (err) return <p className="meta">The ZIP's files could not be listed.</p>;
  if (!entries) return <p className="meta">Listing the ZIP…</p>;
  return (
    <ul className="zip-entries">
      {entries.map((e) => (
        <li key={e.n}>
          {e.name} <span className="meta">({formatBytes(e.size_bytes)})</span>{" "}
          <button className="btn btn-secondary btn-sm" onClick={() => onOpen(`/api/admin/applications/${appId}/documents/${doc.id}/entries/${e.n}`)}>
            View<span className="sr-only"> {e.name}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

// One uploaded file for the reviewer: status, how it was read, what was found, and the file itself. A ZIP lists the files taken
// out of it (each with its own status, confidence, extracted fields and error), so a single unreadable file is visible.
function AdminFile({ doc, all, id, docLabel, onOpen, nested = false }) {
  const kids = membersOf(doc, all);
  const r = doc.ocr_result;
  const f = r?.extracted_fields;
  const legacyZip = doc.content_type === "application/zip" && kids.length === 0;
  const found = f ? [
    f.student_name && `name ${f.student_name}`, f.semester != null && `semester ${f.semester}`, f.academic_year && `year ${f.academic_year}`,
    f.cgpa != null && `CGPA ${f.cgpa}`, f.backlog_count != null && `backlogs ${f.backlog_count}`, f.document_type && `type ${f.document_type}`,
  ].filter(Boolean) : [];
  return (
    <div style={nested ? { marginLeft: 18 } : undefined}>
      <div className="file-line">
        <div>
          <div className="strong">{doc.original_filename}</div>
          <div className="meta">
            {!nested && docLabel(doc.document_category)}{!nested && " · "}{formatBytes(doc.size_bytes)}
            {" · "}<span className={`pill pill-${processingTone(doc.processing_status)}`}>{PROCESSING_LABELS[doc.processing_status] || doc.processing_status}</span>
            {doc.malware_scan === "CLEAN" ? " · scanned: clean" : " · not virus-scanned"}
            {kids.length > 0 && ` · ${kids.length} file${kids.length === 1 ? "" : "s"} inside`}
          </div>
          {r && <div className="meta">{r.status === "SUCCESS" ? describeMethod(r) : r.error_message}</div>}
          {f && (
            <div className="meta">
              USN on file: <b>{f.detected_usns?.length ? f.detected_usns.join(", ") : "not detected"}</b>
              {" · "}CGPA-like values: <b>{f.detected_cgpa_like_numbers?.length ? f.detected_cgpa_like_numbers.join(", ") : "none"}</b>
              {found.length > 0 && <> · read from the text: <b>{found.join(", ")}</b></>}
            </div>
          )}
        </div>
        <div>
          <button className="btn btn-secondary btn-sm" onClick={() => onOpen(`/api/admin/applications/${id}/documents/${doc.id}/file`)}>
            {doc.content_type === "application/zip" ? "Download ZIP" : "View file"}<span className="sr-only"> {doc.original_filename}</span>
          </button>
          {legacyZip && <ZipEntries appId={id} doc={doc} onOpen={onOpen} />}
        </div>
      </div>
      {kids.map((k) => <AdminFile key={k.id} doc={k} all={all} id={id} docLabel={docLabel} onOpen={onOpen} nested />)}
    </div>
  );
}

export default function ReviewPanel({ id, config, onChanged, onClose }) {
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [noteError, setNoteError] = useState("");
  const [busy, setBusy] = useState("");
  const top = useRef(null);

  useEffect(() => {
    let cancelled = false;
    apiGet(`/api/admin/applications/${id}`, { auth: true })
      .then((x) => { if (!cancelled) setD(x); })
      .catch((e) => { if (!cancelled) setError(e.message); });
    top.current?.scrollIntoView({ block: "start", behavior: "smooth" });
    return () => { cancelled = true; };
  }, [id]);

  const type = config?.request_types.find((t) => t.code === d?.document_type.code);
  const fieldLabel = (name) => type?.fields.find((f) => f.name === name)?.label || name;
  const docLabel = (code) => type?.documents.find((x) => x.code === code)?.label || code || "Document";

  async function act(action) {
    if (busy) return;
    if (action.note_required && note.trim().length < MIN_REASON) {
      setNoteError(`Write a reason of at least ${MIN_REASON} characters. The student will see it.`);
      return;
    }
    setBusy(action.code);
    setError("");
    setNoteError("");
    try {
      const updated = await apiPostAuth(`/api/admin/applications/${id}/${action.code.replace(/_/g, "-")}`, { note: note.trim() || null });
      setD(updated);
      setNote("");
      onChanged();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }

  async function openFile(path) {
    setError("");
    try {
      await apiOpenFile(path);
    } catch (e) {
      setError(e.message);
    }
  }

  const uploadActionAvailable = d?.actions.some((a) => a.code === "generate_document");
  const regularActions = d?.actions.filter((a) => a.code !== "generate_document") || [];
  const needsNote = regularActions.some((a) => a.note_required);
  return (
    <section className="card review-panel" ref={top} aria-label={`Review application ${id}`}>
      <div className="card-head">
        <h2>Application #{id}{d && <span className="muted"> · {d.document_type.name}</span>}</h2>
        <div className="btn-row">
          {d && <StatusPill status={d.status} label={d.status_label} />}
          <button className="btn btn-secondary btn-sm" onClick={onClose}>Close</button>
        </div>
      </div>
      {error && <Alert title="That didn't work">{error}</Alert>}
      {!d && !error && <Spinner label="Loading application…" />}
      {d && (
        <div className="review-grid">
          <div>
            <h3>Student record</h3>
            <dl className="kv">
              <dt>Name</dt><dd>{d.student.name}</dd>
              <dt>USN</dt><dd>{d.student.usn}</dd>
              <dt>Department</dt><dd>{d.student.department}</dd>
              <dt>Semester</dt><dd>{d.student.semester}</dd>
              <dt>CGPA</dt><dd>{d.student.cgpa.toFixed(2)}</dd>
              <dt>Backlogs</dt><dd>{d.student.backlog_count}</dd>
              <dt>Fee status</dt><dd>{d.student.fee_status}</dd>
            </dl>

            {d.form_data && Object.keys(d.form_data).length > 0 && (
              <>
                <h3>Request details</h3>
                <dl className="kv">
                  {describeFormData(type, d.form_data).filter((e) => !e.table).map((e) => (<KeyValue key={e.label} label={e.label} value={e.text} />))}
                </dl>
                {describeFormData(type, d.form_data).filter((e) => e.table).map((e) => (
                  <div key={e.label} className="table-scroll">
                    <h4 className="small">{e.label}</h4>
                    <table className="entry-table">
                      <thead><tr>{e.table.columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
                      <tbody>{e.table.rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
                    </table>
                  </div>
                ))}
              </>
            )}

            <h3>Uploaded documents</h3>
            {d.documents.length === 0 && <p className="muted small">No files.</p>}
            {topLevelDocuments(d.documents).map((doc) => (
              <AdminFile key={doc.id} doc={doc} all={d.documents} id={id} docLabel={docLabel} onOpen={openFile} />
            ))}

            <h3>Eligibility</h3>
            <p className="small" style={{ margin: "0 0 6px" }}>
              Automatic result: <b>{d.eligibility_result?.automatic_outcome || d.eligibility_result?.outcome || "none recorded"}</b>
              {d.eligibility_result?.admin_confirmation && <> · confirmed by an administrator</>}
            </p>
            {d.eligibility_result?.reasons?.length > 0 && (
              <ul className="reason-list small">{d.eligibility_result.reasons.map((r, i) => <li key={i}>{r.message}</li>)}</ul>
            )}
            {d.transactions.length > 0 && (
              <p className="small muted">Payment: {d.transactions.map((t) => `${formatRupees(t.amount)} ${t.payment_status.toLowerCase()}`).join(", ")}</p>
            )}
          </div>

          <div>
            <h3>Decision</h3>
            <div className="decision-box">
              {regularActions.length === 0 && !uploadActionAvailable ? (
                <p style={{ margin: 0 }}>{d.status === "DOCUMENT_GENERATED" ? "The document is ready for the student." : "No action is available for this application."}</p>
              ) : (
                <>
                  {regularActions.length > 0 && (
                    <>
                      <label htmlFor={`note-${id}`}>Note for the student{needsNote ? " (required to reject)" : " (optional)"}</label>
                      <textarea id={`note-${id}`} value={note} maxLength={1000} onChange={(e) => { setNote(e.target.value); setNoteError(""); }}
                        className={noteError ? "invalid" : ""} aria-invalid={Boolean(noteError)}
                        placeholder="The student sees this on their application page." />
                      {noteError && <p className="field-error">{noteError}</p>}
                      <div className="btn-row">
                        {regularActions.map((a) => (
                          <button key={a.code} className={`btn ${a.code === "reject" ? "btn-danger-outline" : ""}`} disabled={Boolean(busy)} onClick={() => act(a)}>
                            {busy === a.code ? "Working…" : a.label}
                          </button>
                        ))}
                      </div>
                    </>
                  )}
                  {uploadActionAvailable && <UploadDocumentBox id={id} onDone={(updated) => { setD(updated); onChanged(); }} />}
                </>
              )}
            </div>

            {d.delivery_address && <DeliveryBox id={id} d={d} onDone={setD} onOpen={openFile} />}
            {d.payment_acknowledgement_available && (
              <p><button className="btn btn-secondary btn-sm" onClick={() => openFile(`/api/admin/applications/${id}/payment-acknowledgement`)}>Payment acknowledgement (PDF)</button></p>
            )}
            {d.can_request_documents && <RequestDocumentsBox id={id} onDone={setD} />}
            {d.additional_requests?.length > 0 && (
              <>
                <h3>Additional document requests</h3>
                {d.additional_requests.map((r) => (
                  <p key={r.id} className="meta">
                    {formatDateTime(r.requested_at)} by {r.requested_by || "an administrator"} — {r.status.toLowerCase()}:{" "}
                    {r.required_documents.map((x) => x.label).join("; ")}. “{r.reason}” {r.documents.length > 0 && `(${r.documents.length} file${r.documents.length === 1 ? "" : "s"} received)`}
                  </p>
                ))}
              </>
            )}
            {d.refunds?.length > 0 && <RefundBox id={id} refund={d.refunds[0]} actions={d.refund_actions || []} onDone={setD} />}

            {d.generated_document && (
              <>
                <h3>Issued document</h3>
                <div className="file-line">
                  <div>
                    <div className="strong">{d.generated_document.filename}</div>
                    <div className="meta">{d.generated_document.reference_number && `Reference ${d.generated_document.reference_number} · `}{formatBytes(d.generated_document.size_bytes)}</div>
                  </div>
                  <button className="btn btn-secondary btn-sm" onClick={() => openFile(`/api/admin/applications/${id}/document`)}>Preview PDF</button>
                </div>
              </>
            )}

            <h3>History</h3>
            <ol className="history-list">
              {d.history.map((h, i) => (
                <li key={i}>
                  <div><b>{h.status_label}</b> <span className="muted">· {h.actor}</span></div>
                  {h.note && <div className="small">{h.note}</div>}
                  <div className="when">{formatDateTime(h.changed_at)}</div>
                </li>
              ))}
            </ol>
          </div>
        </div>
      )}
    </section>
  );
}

function KeyValue({ label, value }) {
  return (<><dt>{label}</dt><dd>{value}</dd></>);
}
