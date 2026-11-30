"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { apiPostJson } from "../../lib/api";
import { USN_BRANCHES, USN_EXAMPLE, isValidUsn, normalizeUsn, usnProblem } from "../../lib/usn";
import { Alert } from "../components/ui";

// The USN check on this page is about FORMAT only (01FE + year + branch + 3 digits). Whether a student
// record exists for the number is decided by the server when the account is created.
function errorTitle(status) {
  if (status === 404) return "That USN is not in the student records";
  if (status === 409) return "This account already exists";
  return "Could not create the account";
}

export default function RegisterPage() {
  const router = useRouter();
  const [usn, setUsn] = useState("");
  const [usnError, setUsnError] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState(null); // { status, message } from the server
  const [busy, setBusy] = useState(false);

  const formatOk = usn !== "" && isValidUsn(usn);

  async function onSubmit(e) {
    e.preventDefault();
    if (busy) return;
    const normalizedUsn = normalizeUsn(usn);
    setUsn(normalizedUsn);
    const problem = usnProblem(normalizedUsn);
    if (problem) {
      setUsnError(problem);
      document.getElementById("usn")?.focus();
      return;
    }
    setUsnError("");
    setError(null);
    setBusy(true);
    try {
      await apiPostJson("/api/auth/register", { usn: normalizedUsn, email, password });
      router.push("/login?registered=1"); // registering does not sign you in: sign in, then enter the emailed code
    } catch (err) {
      setError({ status: err.status, message: err.message });
      setBusy(false);
    }
  }

  return (
    <main className="container auth">
      <form className="card auth-card" onSubmit={onSubmit}>
        <h1>Create your account</h1>
        <p className="subtitle">Link a login to your student record.</p>

        {error && (
          <Alert title={errorTitle(error.status)}>
            {error.status === 404
              ? "The format is valid, but this USN is not in the demo records. Use a seeded USN, or enable local demo profiles."
              : error.message}
          </Alert>
        )}

        <label htmlFor="usn">University Seat Number (USN)</label>
        <input id="usn" type="text" className={`usn-input ${usnError ? "invalid" : formatOk ? "is-valid" : ""}`}
          autoComplete="off" autoCapitalize="characters" autoCorrect="off" spellCheck={false}
          value={usn} placeholder={USN_EXAMPLE}
          onChange={(e) => { setUsn(normalizeUsn(e.target.value)); setUsnError(""); }}
          onBlur={() => setUsnError(usn ? usnProblem(usn) : "")}
          aria-invalid={Boolean(usnError)} aria-describedby={usnError ? "usn-error" : "usn-hint"} required />
        {usnError ? (
          <p className="field-error" id="usn-error">{usnError}</p>
        ) : formatOk ? (
          <p className="hint hint-ok" id="usn-hint">
            The format is valid. We look for your student record when you create the account.
          </p>
        ) : (
          <p className="hint" id="usn-hint">
            01FE, the two-digit year, the branch ({USN_BRANCHES.join(", ")}) and three digits. For example {USN_EXAMPLE}.
          </p>
        )}

        <label htmlFor="email">Email address</label>
        <input id="email" type="email" autoComplete="email" value={email}
          onChange={(e) => setEmail(e.target.value)} required />

        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="new-password" value={password}
          onChange={(e) => setPassword(e.target.value)} minLength={8} required />
        <p className="hint">At least 8 characters.</p>

        <div className="form-actions">
          <button type="submit" className="btn btn-lg" disabled={busy}>
            {busy ? "Creating account…" : "Create account"}
          </button>
        </div>
        <p className="auth-foot">
          Already registered? <Link href="/login">Sign in</Link>
        </p>
      </form>
    </main>
  );
}
