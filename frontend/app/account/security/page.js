"use client";

import { useEffect, useState } from "react";
import { apiDeleteAuth, apiGet, apiPostJson } from "../../../lib/api";
import { useRequireAuth } from "../../../lib/useRequireAuth";
import { Alert, PageLoading } from "../../components/ui";

export default function AccountSecurityPage() {
  const { ready } = useRequireAuth("student");
  const [me, setMe] = useState(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [challenge, setChallenge] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (ready) apiGet("/api/auth/me", { auth: true }).then(setMe).catch((e) => setError(e.message));
  }, [ready]);

  async function addEmail(e) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      const res = await apiPostJson("/api/auth/alternate-email", { email, current_password: password });
      setChallenge(res);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  async function verify(e) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await apiPostJson("/api/auth/alternate-email/verify", { challenge_id: challenge.challenge_id, code });
      setChallenge(null);
      setEmail("");
      setCode("");
      setMe(await apiGet("/api/auth/me", { auth: true }));
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  async function remove() {
    setBusy(true); setError("");
    try {
      await apiDeleteAuth("/api/auth/alternate-email", { current_password: password });
      setMe(await apiGet("/api/auth/me", { auth: true }));
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  if (!ready || !me) return <PageLoading label="Loading account security…" />;
  return (
    <main className="container">
      <section className="card">
        <h1>Account security</h1>
        {error && <Alert title="Could not update">{error}</Alert>}
        {me.alternate_email_verified ? (
          <>
            <p>Verified alternate email: <strong>{me.alternate_email}</strong></p>
            <label htmlFor="remove-password">Current password</label>
            <input id="remove-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            <button className="btn btn-danger" disabled={busy || !password} onClick={remove}>Remove alternate email</button>
          </>
        ) : !challenge ? (
          <form onSubmit={addEmail}>
            <label htmlFor="alt-email">Alternate email</label>
            <input id="alt-email" type="email" autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
            <label htmlFor="alt-password">Current password</label>
            <input id="alt-password" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />
            <button className="btn btn-primary" disabled={busy}>Send verification code</button>
          </form>
        ) : (
          <form onSubmit={verify}>
            <p>Code sent to {challenge.masked_destination}</p>
            <label htmlFor="alt-code">6-digit code</label>
            <input id="alt-code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" value={code}
              onChange={(e) => setCode(e.target.value.replace(/[^0-9]/g, "").slice(0, 6))} required />
            <button className="btn btn-primary" disabled={busy || code.length !== 6}>Verify</button>
          </form>
        )}
      </section>
    </main>
  );
}
