// USN format: 01FE + YY + BRANCH + NNN  (example: 01FE23BCS064).
// This mirrors backend/app/core/usn.py - the backend is authoritative and re-checks every USN.
//
// IMPORTANT: this only checks the SHAPE of the number. Whether a student record exists for it (and
// whether that student may apply for anything) is decided by the backend and the eligibility rules.

export const USN_PREFIX = "01FE";
export const USN_BRANCHES = ["BCS", "BEE", "BEC", "BEV", "BCI", "BME"];
export const USN_EXAMPLE = "01FE23BCS064";
export const USN_LENGTH = 12;

const USN_PATTERN = new RegExp(`^${USN_PREFIX}[0-9]{2}(?:${USN_BRANCHES.join("|")})[0-9]{3}$`);
const ASCII_ONLY = /^[\x00-\x7F]*$/;
// Exactly the characters trimmed by backend normalize_usn(): ASCII whitespace plus NBSP and BOM, which
// commonly arrive when a USN is pasted. (String.trim() is not used: its whitespace set differs from Python's.)
const PADDING = /^[ \t\n\r\f\v\u00a0\ufeff]+|[ \t\n\r\f\v\u00a0\ufeff]+$/g;

// Trims and upper-cases. Non-ASCII input is NOT upper-cased: toUpperCase() would otherwise fold
// look-alike letters (such as "ı" or "ſ") into I / S and let them pass as a valid USN.
export function normalizeUsn(value) {
  const trimmed = String(value ?? "").replace(PADDING, "");
  return ASCII_ONLY.test(trimmed) ? trimmed.toUpperCase() : trimmed;
}

export function isValidUsn(value) {
  return USN_PATTERN.test(normalizeUsn(value));
}

// "" when the USN is well formed, otherwise a message saying what to fix. Always agrees with isValidUsn.
export function usnProblem(value) {
  const usn = normalizeUsn(value);
  if (!usn) return "Enter your USN.";
  if (isValidUsn(usn)) return "";
  if (!ASCII_ONLY.test(usn)) return "Use only letters and digits, for example " + USN_EXAMPLE + ".";
  if (!usn.startsWith(USN_PREFIX)) return `A USN starts with ${USN_PREFIX}, for example ${USN_EXAMPLE}.`;
  if (usn.length < USN_LENGTH) return `This USN is too short. It has ${USN_LENGTH} characters, for example ${USN_EXAMPLE}.`;
  if (usn.length > USN_LENGTH) return `This USN is too long. It has ${USN_LENGTH} characters, for example ${USN_EXAMPLE}.`;
  if (!/^[0-9]{2}$/.test(usn.slice(4, 6))) return "Characters 5 and 6 must be the two-digit year, for example 23.";
  if (!USN_BRANCHES.includes(usn.slice(6, 9))) {
    return `“${usn.slice(6, 9)}” is not a supported branch code. Use ${USN_BRANCHES.join(", ")}.`;
  }
  return "The last three characters must be digits, for example 064.";
}
