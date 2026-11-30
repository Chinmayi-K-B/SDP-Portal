"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { apiGet, apiPostAuth, apiPostFormWithProgress } from "../../lib/api";
import { useRequireAuth } from "../../lib/useRequireAuth";
import PriceBreakdown from "../components/PriceBreakdown";
import { MONTHS, YEAR_MIN, cleanValues, isRequired, validateAll, validateFile } from "../../lib/requestForm";
import { formatBytes } from "../../lib/status";
import { Alert, PageHeader, PageLoading } from "../components/ui";

// The form is rendered from GET /api/request-types, so the fields, the required documents and the upload
// limits shown here are exactly what the backend validates. Nothing about them is hard-coded in this file.

const YEARS = Array.from({ length: new Date().getFullYear() - YEAR_MIN + 1 }, (_, i) => String(new Date().getFullYear() - i));

// One input for a scalar type; `id`/`value`/`onChange(value)` are supplied by the caller (fields and table cells share it).
function Control({ f, id, value, disabled, invalid, describedBy, onChange }) {
  const common = {
    id, disabled, "aria-invalid": invalid || undefined, "aria-describedby": describedBy,
    className: invalid ? "invalid" : undefined,
  };
  switch (f.type) {
    case "select":
      return (
        <select {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
          <option value="">Select…</option>
          {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
      );
    case "year":
      return (
        <select {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)}>
          <option value="">Year…</option>
          {YEARS.map((y) => <option key={y} value={y}>{y}</option>)}
        </select>
      );
    case "month_year": {
      const mv = value || {};
      return (
        <span className="month-year" id={id} role="group" aria-label={f.label}>
          <select {...common} aria-label={`${f.label} month`} value={mv.month ?? ""} onChange={(e) => onChange({ ...mv, month: e.target.value })}>
            <option value="">Month…</option>
            {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
          </select>
          <select {...common} id={undefined} aria-label={`${f.label} year`} value={mv.year ?? ""} onChange={(e) => onChange({ ...mv, year: e.target.value })}>
            <option value="">Year…</option>
            {YEARS.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </span>
      );
    }
    case "date":
      return <input type="date" {...common} min="1900-01-01" max={f.allow_future ? undefined : new Date().toISOString().slice(0, 10)} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
    case "textarea":
      return <textarea {...common} maxLength={f.max_length} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
    case "number":
      return <input type="number" inputMode="numeric" step="1" min={f.min} max={f.max} {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
    case "decimal":
    case "amount_input":
      return <input type="text" inputMode="decimal" {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
    case "tel":
      return <input type="tel" autoComplete="tel" {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
    case "email":
      return <input type="email" autoComplete="email" {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
    default:
      return <input type="text" maxLength={f.max_length} {...common} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  }
}

function TableField({ field, rows, error, disabled, onChange }) {
  const select = field.row_select;
  const setCell = (i, name, v) => onChange(rows.map((r, j) => (j === i ? { ...r, [name]: v } : r)));
  return (
    <div className="field full">
      <label>{field.label}<span className="req" aria-hidden="true"> *</span></label>
      {field.help && <p className="hint">{field.help}</p>}
      <div className="table-scroll">
        <table className="entry-table">
          <thead>
            <tr>
              {select && <th scope="col">Select</th>}
              {field.columns.map((c) => <th key={c.name} scope="col">{c.label}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, i) => (
              <tr key={i} className={select && row.selected ? "row-selected" : ""}>
                {select && (
                  <td>
                    <input type="checkbox" checked={Boolean(row.selected)} disabled={disabled}
                      aria-label={`Select row ${i + 1}`} onChange={(e) => setCell(i, "selected", e.target.checked)} />
                  </td>
                )}
                {field.columns.map((c) => (
                  <td key={c.name}>
                    <Control f={{ ...c, label: `${field.label} row ${i + 1} ${c.label}` }} id={`t-${field.name}-${i}-${c.name}`} value={row[c.name]}
                      disabled={disabled} invalid={Boolean(error)} onChange={(v) => setCell(i, c.name, v)} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length < (field.max_rows || 20) && (
        <button type="button" className="link-btn" disabled={disabled}
          onClick={() => onChange([...rows, { selected: false }])}>+ Add a row</button>
      )}
      {error && <p className="field-error" role="alert">{error}</p>}
    </div>
  );
}

const rupees = (a) => `₹${Number(a).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const ADDRESS_ROWS = [
  ["recipient_name", "Recipient name", true], ["line1", "Address line 1", true], ["line2", "Address line 2 (optional)", false],
  ["city", "City", true], ["state", "State / province", false], ["postal_code", "Postal / ZIP code", false],
  ["country", "Country", true], ["contact_number", "Contact number", true],
];

function AddressField({ field, values, error, disabled, onChange }) {
  const cond = field.required_if;
  if (cond && values[cond.field] !== cond.equals) return null; // only for delivery by post
  const a = values[field.name] || {};
  const set = (k, v) => onChange(field.name, { ...a, [k]: v });
  return (
    <fieldset className="field full address-fieldset">
      <legend>{field.label} <span className="req" aria-hidden="true">*</span></legend>
      <p className="hint">{field.help} Your address is used only to post this document and is visible only to you and the administrators handling it.</p>
      <div className="form-grid">
        {ADDRESS_ROWS.map(([k, label, req]) => (
          <div className="field" key={k}>
            <label htmlFor={`addr-${k}`}>{label}{req && <span className="req" aria-hidden="true"> *</span>}</label>
            <input id={`addr-${k}`} type={k === "contact_number" ? "tel" : "text"} disabled={disabled} value={a[k] ?? ""}
              autoComplete={{ recipient_name: "name", line1: "address-line1", line2: "address-line2", city: "address-level2", state: "address-level1", postal_code: "postal-code", country: "country-name", contact_number: "tel" }[k]}
              placeholder={k === "country" && values.delivery_destination === "India" ? "India" : undefined}
              onChange={(e) => set(k, e.target.value)} />
          </div>
        ))}
      </div>
      {error && <p className="field-error" role="alert">{error}</p>}
    </fieldset>
  );
}

function Field({ field, values, student, error, disabled, onChange, fee, pricing, feeVerified }) {
  if (field.type === "address") return <AddressField field={field} values={values} error={error} disabled={disabled} onChange={onChange} />;
  const id = `f-${field.name}`;
  if (field.type === "table") {
    return <TableField field={field} rows={values[field.name] || []} error={error} disabled={disabled} onChange={(rows) => onChange(field.name, rows)} />;
  }
  if (field.type === "info") {
    return <div className="field full"><p className="info-note"><strong>{field.label}.</strong> {field.text}</p></div>;
  }
  if (field.type === "readonly") {
    const v = student?.[field.prefill];
    return (
      <div className="field">
        <label htmlFor={id}>{field.label}</label>
        <input id={id} type="text" readOnly value={v ?? ""} aria-readonly="true" className="readonly" />
        {!v && <p className="field-error">Your student record has no {field.prefill_label}; contact the Examination Section.</p>}
      </div>
    );
  }
  if (field.type === "amount") {
    return (
      <div className="field">
        <label htmlFor={id}>{field.label}</label>
        <input id={id} type="text" readOnly className="readonly amount-box" aria-live="polite"
          value={fee === undefined || fee === null ? "—" : rupees(fee)} />
        {pricing && <PriceBreakdown pricing={pricing} total={fee} />}
        {(fee === undefined || fee === null) && <p className="hint">The total appears once everything the price depends on is filled in (for postal delivery, choose the destination).</p>}
        <p className="hint">{feeVerified ? "Calculated from the fee rule." : "Provisional fee (sandbox) — not yet confirmed against the university's fee schedule."}</p>
      </div>
    );
  }
  const required = isRequired(field, values);
  return (
    <div className={`field ${field.type === "textarea" ? "full" : ""}`}>
      <label htmlFor={id}>
        {field.label}
        {required ? <span className="req" aria-hidden="true"> *</span> : <span className="muted small"> (optional)</span>}
      </label>
      <Control f={field} id={id} value={values[field.name]} disabled={disabled} invalid={Boolean(error)}
        describedBy={error ? `${id}-err` : undefined} onChange={(v) => onChange(field.name, v)} />
      {field.help && !error && <p className="hint">{field.help}</p>}
      {error && <p className="field-error" id={`${id}-err`}>{error}</p>}
    </div>
  );
}

function initialValues(rt) {
  const v = {};
  rt.fields.filter((f) => f.type === "table").forEach((f) => {
    v[f.name] = Array.from({ length: f.initial_rows || 5 }, () => (f.row_select ? { selected: false } : {}));
  });
  return v;
}

export default function ApplyPage() {
  const router = useRouter();
  const ready = useRequireAuth();
  const [config, setConfig] = useState(null); // { upload_limits, request_types }
  const [me, setMe] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [typeId, setTypeId] = useState("");
  const [values, setValues] = useState({});
  const [fieldErrors, setFieldErrors] = useState({});
  const [slotFiles, setSlotFiles] = useState({}); // document code -> File
  const [slotErrors, setSlotErrors] = useState({});
  const [submitError, setSubmitError] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const submitting = useRef(false);
  const [fee, setFee] = useState(null);
  const [pricing, setPricing] = useState(null);

  useEffect(() => {
    if (!ready) return;
    Promise.all([apiGet("/api/request-types"), apiGet("/api/auth/me", { auth: true })])
      .then(([cfg, meData]) => {
        setConfig(cfg);
        setMe(meData);
        if (cfg.request_types.length) { setTypeId(String(cfg.request_types[0].id)); setValues(initialValues(cfg.request_types[0])); }
      })
      .catch((err) => setLoadError(err.message));
  }, [ready]);

  // Live "Total Amount to Pay": the backend's own fee function (POST /api/fee-preview), debounced. Never computed here.
  useEffect(() => {
    const rt = config?.request_types.find((t) => String(t.id) === typeId);
    if (!rt) return undefined;
    const timer = setTimeout(() => {
      apiPostAuth("/api/fee-preview", { code: rt.code, form_data: cleanValues(rt.fields, values) })
        .then((r) => { setFee(r.amount); setPricing(r.pricing); }).catch(() => { setFee(null); setPricing(null); });
    }, 300);
    return () => clearTimeout(timer);
  }, [config, typeId, values]);

  function chooseType(id) {
    if (id === typeId) return;
    setTypeId(id);
    setValues(initialValues(config.request_types.find((t) => String(t.id) === id)));
    setFee(null);
    setPricing(null);
    setFieldErrors({});
    setSlotFiles({});
    setSlotErrors({});
    setSubmitError("");
  }

  function setValue(name, value) {
    setValues((v) => ({ ...v, [name]: value }));
    setFieldErrors((e) => ({ ...e, [name]: "" }));
  }

  async function pickFile(doc, file) {
    if (!file) return;
    const message = await validateFile(file, config.upload_limits, doc.accept);
    if (message) {
      setSlotErrors((e) => ({ ...e, [doc.code]: message }));
      return;
    }
    setSlotFiles((f) => ({ ...f, [doc.code]: file }));
    setSlotErrors((e) => ({ ...e, [doc.code]: "" }));
  }

  function removeFile(code) {
    setSlotFiles((f) => {
      const next = { ...f };
      delete next[code];
      return next;
    });
    setSlotErrors((e) => ({ ...e, [code]: "" }));
  }

  async function onSubmit(e) {
    e.preventDefault();
    if (submitting.current) return; // guards against double clicks / double Enter
    const rt = config.request_types.find((t) => String(t.id) === typeId);
    if (!rt) return;

    const fe = validateAll(rt, values);
    const se = {};
    rt.documents.forEach((d) => {
      if (d.required && !slotFiles[d.code]) se[d.code] = `${d.label} is required.`;
    });
    const attached = rt.documents.filter((d) => slotFiles[d.code]);
    setFieldErrors(fe);
    setSlotErrors((prev) => ({ ...Object.fromEntries(Object.keys(prev).map((k) => [k, ""])), ...se }));
    if (Object.keys(fe).length || Object.keys(se).length) {
      setSubmitError("Please correct the highlighted items and try again.");
      return;
    }
    if (attached.length > config.upload_limits.max_files) {
      setSubmitError(`At most ${config.upload_limits.max_files} files can be uploaded per application.`);
      return;
    }

    submitting.current = true;
    setSubmitError("");
    setBusy(true);
    setProgress(0);
    try {
      const form = new FormData();
      form.append("document_type_id", String(rt.id));
      form.append("form_data", JSON.stringify(cleanValues(rt.fields, values)));
      if (fee) form.append("displayed_total", String(fee)); // compared with the server's own total; never trusted
      attached.forEach((d) => {
        form.append("files", slotFiles[d.code]);
        form.append("file_categories", d.code);
      });
      const application = await apiPostFormWithProgress("/api/applications", form, setProgress);
      // Keep the form locked while navigating so the application cannot be submitted twice.
      router.push(`/applications/${application.id}?submitted=1`);
    } catch (err) {
      setSubmitError(err.message);
      submitting.current = false;
      setBusy(false);
    }
  }

  if (!ready || (!config && !loadError)) return <PageLoading label="Loading the application form…" />;
  if (loadError) {
    return (
      <main className="container narrow">
        <Alert title="The application form could not be loaded">{loadError}</Alert>
        <Link href="/dashboard" className="btn btn-secondary">Back to dashboard</Link>
      </main>
    );
  }

  const limits = config.upload_limits;
  const rt = config.request_types.find((t) => String(t.id) === typeId);
  const student = me?.student;
  const uploadDone = busy && progress >= 1;
  const attachedCount = rt ? rt.documents.filter((d) => slotFiles[d.code]).length : 0;

  return (
    <main className="container narrow">
      <Link href="/dashboard" className="back-link">← Back to dashboard</Link>
      <PageHeader title="New application" />

      <form onSubmit={onSubmit} noValidate>
        {submitError && <Alert title="Your application was not submitted">{submitError}</Alert>}

        <section className="card">
          <h2>Document type</h2>
          <div className="field">
            <label htmlFor="request-type">Request type</label>
            <select id="request-type" value={typeId} disabled={busy} onChange={(e) => chooseType(e.target.value)}>
              {config.request_types.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
            {rt && <p className="hint">{rt.summary}</p>}
          </div>
        </section>

        {rt && (
          <>
            {rt.instructions?.length > 0 && (
              <section className="card">
                <h2>Instructions</h2>
                <ol className="instructions">{rt.instructions.map((t) => <li key={t}>{t}</li>)}</ol>
                <p className="hint">{config.download_note}</p>
              </section>
            )}
            {!rt.fields_verified && (
              <Alert tone="warning" title="Form not yet confirmed">
                This form has not been confirmed against the university&apos;s official page.
              </Alert>
            )}
            {!rt.fee_verified && (
              <Alert tone="warning" title="Provisional fee (sandbox)">
                The fee for this request is a placeholder for this prototype and has not been confirmed against the
                university&apos;s fee schedule. No real money is charged.
              </Alert>
            )}

            <section className="card">
              <h2>Your details</h2>
              <div className="form-grid">
                {rt.fields.map((f) => (
                  <Field key={`${rt.code}-${f.name}`} field={f} values={values} student={student} error={fieldErrors[f.name]}
                    disabled={busy} onChange={setValue} fee={fee} pricing={pricing} feeVerified={rt.fee_verified} />
                ))}
              </div>
              <p className="hint" style={{ marginTop: 14 }}><span className="req">*</span> Required. Fields shown greyed out come from your student record and cannot be changed here.</p>
            </section>

            <section className="card">
              <h2>Supporting documents</h2>
              <p className="muted small">
                Accepted: {limits.allowed_description}, up to {limits.max_file_mb} MB each ({limits.max_zip_mb} MB for a ZIP), at most {limits.max_files} files.
                Files are read automatically after you submit, so use clear scans or photos.
              </p>
              {rt.documents.map((d) => {
                const file = slotFiles[d.code];
                const err = slotErrors[d.code];
                return (
                  <div key={`${rt.code}-${d.code}`} className={`slot ${err ? "has-error" : file ? "has-file" : ""}`}>
                    <div className="slot-head">
                      <div>
                        <div className="slot-title">{d.label}</div>
                        {d.help && <div className="muted small">{d.help}</div>}
                      </div>
                      <span className={`badge ${d.required ? "badge-required" : "badge-optional"}`}>
                        {d.required ? "Required" : "Optional"}
                      </span>
                    </div>
                    <div className="slot-file">
                      {file ? (
                        <>
                          <div>
                            <div className="fname">{file.name}</div>
                            <div className="fmeta muted small">{formatBytes(file.size)}</div>
                          </div>
                          <button type="button" className="link-btn" disabled={busy}
                            onClick={() => removeFile(d.code)} aria-label={`Remove ${file.name}`}>
                            Remove
                          </button>
                        </>
                      ) : (
                        <span className="btn btn-secondary btn-sm file-btn">
                          Choose file
                          <input type="file" accept={(d.accept || limits.allowed_extensions).map((x) => `.${x}`).join(",")}
                            aria-label={`Choose file for ${d.label}`} disabled={busy}
                            onChange={(e) => { pickFile(d, e.target.files?.[0]); e.target.value = ""; }} />
                        </span>
                      )}
                    </div>
                    {err && <p className="field-error">{err}</p>}
                  </div>
                );
              })}
              {rt.documents.length === 0 && <p className="muted">No documents need to be uploaded for this request.</p>}
              <p className="hint">{attachedCount} of {limits.max_files} files attached.</p>
            </section>

            <section className="submit-bar">
              {busy && (
                <div style={{ marginBottom: 14 }} aria-live="polite">
                  <div className="small">
                    {uploadDone ? "Upload complete — saving your application…" : `Uploading… ${Math.round(progress * 100)}%`}
                  </div>
                  <div className="progress" role="progressbar" aria-valuemin={0} aria-valuemax={100}
                    aria-valuenow={Math.round(progress * 100)}>
                    <div style={{ width: `${Math.round(progress * 100)}%` }} />
                  </div>
                </div>
              )}
              <div className="btn-row">
                <button type="submit" className="btn btn-lg" disabled={busy}>
                  {busy ? "Submitting…" : "Submit application"}
                </button>
                {!busy && <Link href="/dashboard" className="btn btn-secondary btn-lg">Cancel</Link>}
              </div>
              <p className="hint" style={{ marginTop: 12 }}>
                After you submit, your documents are read and your eligibility is checked automatically.
              </p>
            </section>
          </>
        )}
      </form>
    </main>
  );
}
