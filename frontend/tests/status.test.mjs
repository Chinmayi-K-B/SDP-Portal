import test from "node:test";
import assert from "node:assert/strict";
import { REFUND_LABELS, refundTone, statusTone } from "../lib/status.js";

test("every backend refund status has a label and a tone; REFUNDED is the only success", () => {
  for (const s of ["NOT_APPLICABLE", "REFUND_PENDING", "REFUND_INITIATED", "REFUNDED", "REFUND_FAILED"]) assert.ok(REFUND_LABELS[s], s);
  assert.equal(refundTone("REFUNDED"), "success");
  for (const s of ["REFUND_PENDING", "REFUND_INITIATED", "REFUND_FAILED", "NOT_APPLICABLE"]) assert.notEqual(refundTone(s), "success");
});

test("the additional-documents status is a warning (action needed), not a success", () => {
  assert.equal(statusTone("ADDITIONAL_DOCUMENTS_REQUIRED"), "warning");
});
