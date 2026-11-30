"use client";

import { useEffect, useState } from "react";
import { getRole, getToken } from "./auth";

// Redirects to /login when there is no token (and admins to /admin). Returns true once a student token is present.
export function useRequireAuth() {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    if (!getToken()) {
      window.location.href = "/login";
      return;
    }
    if (getRole() === "admin") {  // student screens are not for administrators
      window.location.href = "/admin";
      return;
    }
    setReady(true);
  }, []);
  return ready;
}
