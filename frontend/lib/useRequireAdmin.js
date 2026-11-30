"use client";

import { useEffect, useState } from "react";
import { apiGet } from "./api";
import { getToken } from "./auth";

// Gate for admin-only pages. Unlike getRole() (which only reads the token's claim), this ASKS THE SERVER who the
// signed-in user is (/api/auth/me) and only reports ready=true for a real administrator. Everyone else is redirected
// before any admin content is rendered or any admin data is requested:
//   no token -> /login      student -> /dashboard      expired/invalid token -> /login (handled by apiGet)
export function useRequireAdmin() {
  const [ready, setReady] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!getToken()) {
      window.location.href = "/login";
      return;
    }
    let cancelled = false;
    apiGet("/api/auth/me", { auth: true })
      .then((me) => {
        if (cancelled) return;
        if (me.role === "admin") setReady(true);
        else window.location.href = "/dashboard";
      })
      .catch((err) => { if (!cancelled) setError(err.message); });
    return () => { cancelled = true; };
  }, []);
  return { ready, error };
}
