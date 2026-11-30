import test from "node:test";
import assert from "node:assert/strict";
import { cleanValues, describeFormData, formatDate, parseDate, validateAll, validateField, validateTable } from "../lib/requestForm.js";

const TODAY = new Date(2026, 10, 9); // 9 Nov 2026
const gradeTable = {
  name: "grade_cards", label: "Grade Cards", type: "table", row_select: true, min_rows: 1,
  columns: [
    { name: "semester", label: "Semester", type: "select", options: ["1", "2", "3"] },
    { name: "exam_date", label: "Exam", type: "date" },
    { name: "sgpa", label: "SGPA", type: "decimal" },
  ],
};
const row = (o = {}) => ({ selected: true, semester: "1", exam_date: "2024-05-30", sgpa: "8.50", ...o });

test("dates: DD/MM/YYYY and ISO accepted, impossible dates and the future rejected", () => {
  assert.deepEqual(parseDate("30/05/2024"), { y: 2024, m: 5, d: 30 });
  assert.equal(parseDate("31/02/2024"), null);
  assert.equal(formatDate("2024-05-30"), "30/05/2024");
  const f = { name: "d", label: "Date", type: "date", required: true };
  assert.match(validateField(f, "2026-11-10", {}, TODAY), /future/);
  assert.equal(validateField(f, "2026-11-09", {}, TODAY), "");
});

test("year, month/year, decimal and amount bounds mirror the server", () => {
  const year = { name: "y", label: "Year", type: "year", required: true };
  assert.match(validateField(year, "1989", {}, TODAY), /1990 and 2026/);
  assert.equal(validateField(year, "2026", {}, TODAY), "");
  const my = { name: "m", label: "M", type: "month_year", required: true };
  assert.match(validateField(my, { month: 12, year: 2026 }, {}, TODAY), /between/);
  assert.equal(validateField(my, { month: 5, year: 2026 }, {}, TODAY), "");
  const dec = { name: "c", label: "CGPA", type: "decimal", required: true };
  for (const bad of ["10.01", "-1", "8.555", "x"]) assert.notEqual(validateField(dec, bad, {}, TODAY), "");
  const amt = { name: "a", label: "Amount", type: "amount_input", required: true, max: 100000 };
  for (const bad of ["0", "100000.01", "1.234"]) assert.notEqual(validateField(amt, bad, {}, TODAY), "");
  assert.equal(validateField(amt, "100000", {}, TODAY), "");
});

test("confirm must equal its target, case-insensitively", () => {
  const f = { name: "confirm_srn", label: "Confirm USN", type: "confirm", required: true, must_equal: "srn" };
  assert.match(validateField(f, "X", { srn: "01FE23BCS001" }), /does not match/);
  assert.equal(validateField(f, "01fe23bcs001", { srn: "01FE23BCS001" }), "");
});

test("tables: need a selected row, drop unselected rows, reject half-filled and duplicate semesters", () => {
  assert.match(validateTable(gradeTable, [{ selected: false }], TODAY), /select and fill in at least one row/);
  assert.equal(validateTable(gradeTable, [row(), { selected: false, semester: "x" }], TODAY), "");
  assert.match(validateTable(gradeTable, [{ selected: true, semester: "1" }], TODAY), /Exam is required/);
  assert.match(validateTable(gradeTable, [row(), row()], TODAY), /more than once/);
  assert.match(validateTable(gradeTable, [{ selected: true }], TODAY), /selected but empty/);
});

test("name-correction rule: at least one change is required", () => {
  const rt = { fields: [{ name: "n", label: "N", type: "text" }], rules: [{ kind: "at_least_one_change", pairs: [["n", "x"]] }] };
  assert.match(validateAll(rt, {}, TODAY).n, /at least one correction/);
  assert.deepEqual(validateAll(rt, { n: "New" }, TODAY), {});
});

test("cleanValues sends only entered fields: no prefilled/computed values, only selected rows", () => {
  const fields = [
    { name: "student_name", type: "readonly" }, { name: "total_amount", type: "amount" }, { name: "note", type: "info" },
    { name: "copies", type: "number", label: "c" }, gradeTable,
  ];
  const out = cleanValues(fields, { student_name: "Hacker", total_amount: "1", copies: "2",
    grade_cards: [row(), { selected: false, semester: "2" }, { selected: true }] });
  assert.deepEqual(out, { copies: 2, grade_cards: [{ selected: true, semester: "1", exam_date: "2024-05-30", sgpa: "8.50" }] });
});

test("describeFormData prints tables and formats dates; shows prefilled values", () => {
  const rt = { fields: [
    { name: "student_name", label: "Student's Name", type: "readonly" }, { name: "dt", label: "Date", type: "date" },
    { name: "fee", label: "Fee", type: "amount" }, gradeTable] };
  const out = describeFormData(rt, { student_name: "A", dt: "2024-05-30", grade_cards: [row()] });
  assert.deepEqual(out[0], { label: "Student's Name", text: "A" });
  assert.deepEqual(out[1], { label: "Date", text: "30/05/2024" });
  assert.deepEqual(out[2].table.rows, [["1", "30/05/2024", "8.50"]]);
});
