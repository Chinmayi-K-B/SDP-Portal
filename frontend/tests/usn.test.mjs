// Run with:  npm test   (Node's built-in test runner; no extra dependencies)
// The vectors are the same as backend/tests/test_usn.py so the two implementations cannot drift apart.
import assert from "node:assert/strict";
import { test } from "node:test";
import { isValidUsn, normalizeUsn, usnProblem } from "../lib/usn.js";

const VALID = [
  "01FE23BCS064", "01FE23BEE001", "01FE23BEC002", "01FE23BEV003", "01FE23BCI004", "01FE23BME005",
  "01FE00BCS000", "01FE99BME999",
];
const NORMALISED = [
  ["01fe23bcs064", "01FE23BCS064"], ["01Fe23Bcs064", "01FE23BCS064"],
  ["  01FE23BCS064  ", "01FE23BCS064"], ["\t01fe23bme005\n", "01FE23BME005"],
];
const INVALID = [
  "", " ", "01FE23BCS06", "01FE23BCS0645", "01FE23BCS", "01FE2BCS064", "01FE233BCS64",
  "01FE23CSE064", "01FE23TST064", "01FE23BAA064", "01FE23BC064", "01FE23BCSS64", "01FE23BCS06A",
  "02FE23BCS064", "01FF23BCS064", "1FE23BCS064", "SIM23CSE001", "01FEXXBCS064",
  "01FE23BCS064 X", "01FE 23BCS064", "01FE-23BCS064", "01FE23BCS064\n01FE23BCS065",
  "01FE２３BCS064", "01FE23BCſ064", "01FE23BCı064",
];

test("valid USNs are accepted unchanged", () => {
  for (const usn of VALID) {
    assert.equal(isValidUsn(usn), true, usn);
    assert.equal(normalizeUsn(usn), usn);
    assert.equal(usnProblem(usn), "", usn);
  }
});

test("lowercase and padded input is normalised to upper case", () => {
  for (const [raw, expected] of NORMALISED) {
    assert.equal(isValidUsn(raw), true, raw);
    assert.equal(normalizeUsn(raw), expected);
  }
});

test("malformed or unsupported USNs are rejected, each with a message", () => {
  for (const usn of INVALID) {
    assert.equal(isValidUsn(usn), false, JSON.stringify(usn));
    assert.notEqual(usnProblem(usn), "", JSON.stringify(usn));
  }
});

test("messages name the actual problem", () => {
  assert.match(usnProblem(""), /Enter your USN/);
  assert.match(usnProblem("02FE23BCS064"), /starts with 01FE/);
  assert.match(usnProblem("01FE23BCS06"), /too short/);
  assert.match(usnProblem("01FE23BCS0645"), /too long/);
  assert.match(usnProblem("01FEXXBCS064"), /two-digit year/);
  assert.match(usnProblem("01FE23CSE064"), /“CSE” is not a supported branch code/);
  assert.match(usnProblem("01FE23BCS06A"), /must be digits/);
});
