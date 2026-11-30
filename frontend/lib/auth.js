// Minimal client-side auth: the JWT lives in localStorage (a demo/portfolio choice — a
// production app would use an httpOnly cookie set by the server instead).
const KEY = "sdp_token";

export function getToken() {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(KEY);
}

export function setToken(token) {
  window.localStorage.setItem(KEY, token);
}

export function clearToken() {
  window.localStorage.removeItem(KEY);
}

// The role claim inside the JWT, used ONLY to decide which screens to show (nav links, where to land after login).
// It is not a security check: the signature is not verified here, and every admin API call is re-checked by the
// server. Pages that must be admin-only use useRequireAdmin(), which asks the server who the user is.
export function getRole() {
  const token = getToken();
  if (!token) return null;
  try {
    const b64 = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(window.atob(b64)).role || null;
  } catch {
    return null;
  }
}
