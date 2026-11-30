// Display helpers for uploaded documents. A ZIP upload is stored as a "container" row plus one row per file inside it; only the
// files get OCR, so progress/failure logic must look at the files, not at the container. (The backend is the authority; this only
// mirrors app/services/ocr.processable_documents for display.)
export function processableDocuments(documents = []) {
  const parents = new Set(documents.filter((d) => d.parent_document_id).map((d) => d.parent_document_id));
  return documents.filter((d) => !(d.content_type === "application/zip" && parents.has(d.id)));
}

export const isContainer = (doc, documents = []) => doc.content_type === "application/zip" && documents.some((d) => d.parent_document_id === doc.id);

export const membersOf = (doc, documents = []) => documents.filter((d) => d.parent_document_id === doc.id);

// Top-level rows to list (the files of a ZIP are listed beneath their ZIP).
export const topLevelDocuments = (documents = []) => documents.filter((d) => !d.parent_document_id);

export const PROCESSING_LABELS = {
  EXTRACTED: "Unpacked",
  OCR_PENDING: "Waiting to be read",
  OCR_COMPLETE: "Read",
  OCR_FAILED: "Could not be read",
};

export const processingTone = (status) =>
  ({ EXTRACTED: "neutral", OCR_PENDING: "neutral", OCR_COMPLETE: "success", OCR_FAILED: "danger" })[status] || "neutral";

export function describeMethod(result) {
  if (!result?.method) return "";
  const how = { ocr: "OCR", embedded_text: "text layer of the PDF", mixed: "text layer + OCR" }[result.method] || result.method;
  return result.confidence != null ? `${how}, confidence ${Math.round(result.confidence)}%` : how;
}
