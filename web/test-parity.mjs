// Parity test: web engine must find the same 6 planted problems in the
// synthetic example as the Python CLI. Run: node web/test-parity.mjs
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { scanQuestions, parseBank } = require("./engine.js");

const bank = JSON.parse(readFileSync(new URL("../examples/synthetic-bank.json", import.meta.url), "utf8"));
const report = scanQuestions(bank.questions);
const types = report.findings.map((f) => f.type).sort();
const expected = ["answer_conflict", "exact_duplicate", "image_duplicate",
  "negation_flip", "numeric_variant", "shuffle_duplicate"].sort();

let fail = 0;
if (JSON.stringify(types) !== JSON.stringify(expected)) {
  console.error("FAIL types:", types, "expected:", expected); fail++;
} else console.log("ok 6 finding types match CLI:", types.join(", "));

const byType = Object.fromEntries(report.findings.map((f) => [f.type, f]));
const checks = [
  ["answer_conflict ids", byType.answer_conflict?.question_ids.join(), "q3,q4"],
  ["answer_conflict severity", byType.answer_conflict?.severity, "critical"],
  ["shuffle ids", byType.shuffle_duplicate?.question_ids.join(), "q1,q2"],
  ["numeric recommendation", byType.numeric_variant?.recommendation, "keep"],
  ["negation ids", byType.negation_flip?.question_ids.join(), "q7,q8"],
  ["exact ids", byType.exact_duplicate?.question_ids.join(), "q9,q10"],
  ["image ids", byType.image_duplicate?.question_ids.join(), "q11,q12"],
];
for (const [name, got, want] of checks) {
  if (got !== want) { console.error(`FAIL ${name}: got ${got} want ${want}`); fail++; }
  else console.log("ok", name);
}

// CSV path
const csv = 'id,stem,option_a,option_b,answer\n1,"What is 2+2?",Three,Four,B\n2,"What is 2+2?",Four,Three,A\n';
const csvReport = scanQuestions(parseBank(csv));
if (csvReport.findings[0]?.type !== "shuffle_duplicate") {
  console.error("FAIL csv shuffle:", JSON.stringify(csvReport.findings)); fail++;
} else console.log("ok csv parse + shuffle_duplicate");

if (fail) { console.error(fail + " parity checks FAILED"); process.exit(1); }
console.log("PARITY OK — web engine matches CLI on synthetic bank");
