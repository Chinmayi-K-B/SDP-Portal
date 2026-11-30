import test from "node:test";
import assert from "node:assert/strict";
import { describeMethod, membersOf, processableDocuments, processingTone, topLevelDocuments } from "../lib/documents.js";

const docs = [
  { id: 1, content_type: "application/zip" },
  { id: 2, content_type: "application/pdf", parent_document_id: 1 },
  { id: 3, content_type: "image/png", parent_document_id: 1 },
  { id: 4, content_type: "application/pdf" },
  { id: 5, content_type: "application/zip" }, // an older ZIP stored before its files were tracked: still a document to read
];

test("a ZIP with extracted files is only a container; an old ZIP without them still counts", () => {
  assert.deepEqual(processableDocuments(docs).map((d) => d.id), [2, 3, 4, 5]);
});

test("files are listed under their ZIP, not at the top level", () => {
  assert.deepEqual(topLevelDocuments(docs).map((d) => d.id), [1, 4, 5]);
  assert.deepEqual(membersOf(docs[0], docs).map((d) => d.id), [2, 3]);
});

test("labels and tones", () => {
  assert.equal(processingTone("OCR_FAILED"), "danger");
  assert.equal(processingTone("OCR_COMPLETE"), "success");
  assert.equal(describeMethod({ method: "ocr", confidence: 87.2 }), "OCR, confidence 87%");
  assert.equal(describeMethod({ method: "embedded_text", confidence: null }), "text layer of the PDF");
  assert.equal(describeMethod(null), "");
});
