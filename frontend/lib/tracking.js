// Display/validation helpers for postal tracking and the postal address. The backend (services/tracking.py, request_forms.py) is the
// authority; these only give fast feedback and mirror its rules.
export const TRACKING_STATUSES = [
  ["NOT_DISPATCHED", "Not dispatched yet"], ["READY_FOR_DISPATCH", "Ready for dispatch"], ["DISPATCHED", "Dispatched"],
  ["IN_TRANSIT", "In transit"], ["OUT_FOR_DELIVERY", "Out for delivery"], ["DELIVERED", "Delivered"],
  ["DELIVERY_FAILED", "Delivery failed"], ["RETURNED", "Returned to sender"],
];
export const trackingLabel = (s) => (TRACKING_STATUSES.find(([k]) => k === s) || [s, s])[1];

const NEXT = {
  NOT_DISPATCHED: ["READY_FOR_DISPATCH", "DISPATCHED"],
  READY_FOR_DISPATCH: ["NOT_DISPATCHED", "DISPATCHED"],
  DISPATCHED: ["IN_TRANSIT", "OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"],
  IN_TRANSIT: ["OUT_FOR_DELIVERY", "DELIVERED", "DELIVERY_FAILED", "RETURNED"],
  OUT_FOR_DELIVERY: ["IN_TRANSIT", "DELIVERED", "DELIVERY_FAILED"],
  DELIVERY_FAILED: ["IN_TRANSIT", "OUT_FOR_DELIVERY", "DISPATCHED", "DELIVERED", "RETURNED"],
  DELIVERED: [], RETURNED: [],
};
// The statuses an administrator may choose next (the current one stays selectable so details can be edited).
export const nextStatuses = (current) => [current || "NOT_DISPATCHED", ...(NEXT[current || "NOT_DISPATCHED"] || [])];
export const needsConsignment = (s) => !["NOT_DISPATCHED", "READY_FOR_DISPATCH"].includes(s);

// Only a public https link to a named host is ever shown as a link.
export function isSafeTrackingUrl(url) {
  if (!url || url.length > 500 || /[\s<>"'\u0000-\u001f]/.test(url)) return false;
  let u;
  try { u = new URL(url); } catch { return false; }
  const h = u.hostname;
  if (u.protocol !== "https:" || u.username || u.password || !h.includes(".") || h.endsWith(".")) return false;
  if (/^[0-9.]+$/.test(h) || h.includes(":") || h === "localhost" || /\.(local|internal|localhost)$/.test(h)) return false;
  return true;
}

const isIndia = (c) => ["india", "in", "bharat", "republic of india"].includes(String(c || "").trim().toLowerCase());
export { isIndia };

// Postal address rules (India strict; elsewhere permissive). Returns an error text or "".
export function validateAddress(a, label = "Postal address") {
  const v = a || {};
  const t = (k) => String(v[k] ?? "").trim().replace(/\s+/g, " ");
  const errs = [];
  if (t("recipient_name").length < 2) errs.push("Recipient name is required.");
  if (t("line1").length < 3) errs.push("Address line 1 is required.");
  if (t("city").length < 2) errs.push("City is required.");
  if (!/^[A-Za-z][A-Za-z .,'()-]{1,59}$/.test(t("country"))) errs.push("Country must be a country name.");
  if (isIndia(t("country"))) {
    if (t("state").length < 2) errs.push("State is required.");
    if (!/^[1-9][0-9]{5}$/.test(t("postal_code").replace(/ /g, ""))) errs.push("PIN code must be 6 digits (not starting with 0).");
    const digits = t("contact_number").replace(/[ \-()]/g, "");
    const core = digits.replace(/\D/g, "").length > 10 ? digits.replace(/^(\+91|0091|91|0)/, "") : digits;
    if (!/^[6-9][0-9]{9}$/.test(core)) errs.push("Contact number must be a 10-digit Indian mobile number.");
  } else {
    if (t("postal_code") && !/^[A-Za-z0-9][A-Za-z0-9 -]{0,10}[A-Za-z0-9]$/.test(t("postal_code"))) errs.push("Postal code may contain letters, digits, spaces and hyphens.");
    const ph = t("contact_number");
    if (!/^\+?[0-9][0-9 ()-]{5,18}[0-9]$/.test(ph) || ph.replace(/\D/g, "").length < 7) errs.push("Contact number must be a valid phone number with country code.");
  }
  return errs.length ? `${label}: ${errs.join(" ")}` : "";
}

export function addressMatchesDestination(address, destination) {
  if (!address?.country || !destination) return "";
  const india = isIndia(address.country);
  if (destination === "India" && !india) return "The address country must be India for the delivery destination you chose.";
  if (destination === "Abroad" && india) return "The address is in India, but the delivery destination chosen is Abroad.";
  return "";
}
