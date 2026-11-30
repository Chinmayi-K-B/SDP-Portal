"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { apiPostJson } from "../../lib/api";
import { getRole, setToken } from "../../lib/auth";
import { Alert } from "../components/ui";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (typeof window !== "undefined" && new URLSearchParams(window.location.search).get("registered")) {
      setNotice("Your account was created. Sign in to continue.");
    }
  }, []);

  async function onSubmit(e) {
    e.preventDefault();
    if (busy) return;
    setError("");
    setNotice("");
    setBusy(true);
    try {
      const res = await apiPostJson("/api/auth/login", { email, password });
      setToken(res.access_token);
      router.push(getRole() === "admin" ? "/admin" : "/dashboard");
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  }

  return (
    <main className="container auth">
      <form className="card auth-card" onSubmit={onSubmit}>
        <h1>Sign in</h1>
        <p className="subtitle">Use the email address and password you registered with.</p>

        {notice && <Alert tone="info" title="Account created">{notice}</Alert>}
        {error && <Alert title="Could not sign in">{error}</Alert>}

        <label htmlFor="email">Email address</label>
        <input id="email" type="email" autoComplete="email" value={email}
          onChange={(e) => setEmail(e.target.value)} required />

        <label htmlFor="password">Password</label>
        <input id="password" type="password" autoComplete="current-password" value={password}
          onChange={(e) => setPassword(e.target.value)} required />

        <div className="form-actions">
          <button type="submit" className="btn btn-lg" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </div>
        <p className="auth-foot">
          New here? <Link href="/register">Create an account</Link>
        </p>
      </form>
    </main>
  );
}
