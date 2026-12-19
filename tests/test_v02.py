import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

from qbankguard import (Question, ScanConfig, diff_banks, load_questions,
                        negation_markers, render_html, scan_questions)
from qbankguard.cli import main as cli_main
from qbankguard.formats import parse_anki_tsv, parse_csv, parse_moodle_xml

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def q(id, stem, options, answer, **kw):
    return Question(id=id, stem=stem, options=tuple(options),
                    answer=answer, **kw)


def types(report):
    return [f.type for f in report.findings]


class DiffTests(unittest.TestCase):
    def setUp(self):
        self.old = [
            q("1", "Which unit measures resistance?",
              ["Volt", "Ohm", "Ampere"], "B"),
            q("2", "Which gas do plants absorb?",
              ["Oxygen", "Carbon dioxide"], "B"),
            q("3", "Capital of France?", ["London", "Paris"], "B"),
        ]

    def test_shuffle_only_is_not_a_change(self):
        new = [q("1", "Which unit measures resistance?",
                 ["Ohm", "Ampere", "Volt"], "A"),
               self.old[1], self.old[2]]
        self.assertEqual(diff_banks(self.old, new).findings, [])

    def test_answer_content_change_critical(self):
        new = [self.old[0],
               q("2", "Which gas do plants absorb?",
                 ["Oxygen", "Carbon dioxide"], "A"),
               self.old[2]]
        report = diff_banks(self.old, new)
        self.assertEqual(types(report), ["answer_changed"])
        f = report.findings[0]
        self.assertEqual(f.severity, "critical")
        self.assertEqual(f.evidence["old_answer_content"], "carbon dioxide")
        self.assertEqual(f.evidence["new_answer_content"], "oxygen")

    def test_answer_flip_under_new_id_caught_by_canonical_match(self):
        new = [q("99", "Which unit measures resistance?",
                 ["Volt", "Ohm", "Ampere"], "A"),
               self.old[1], self.old[2]]
        self.assertIn("answer_changed", types(diff_banks(self.old, new)))

    def test_added_removed(self):
        new = [self.old[0], self.old[1],
               q("4", "Red Planet?", ["Venus", "Mars"], "B")]
        found = types(diff_banks(self.old, new))
        self.assertIn("question_removed", found)
        self.assertIn("question_added", found)

    def test_options_changed_and_correct_content_lost(self):
        new = [q("1", "Which unit measures resistance?",
                 ["Volt", "Siemens", "Ampere"], "B"),
               self.old[1], self.old[2]]
        report = diff_banks(self.old, new)
        f = [x for x in report.findings if x.type == "options_changed"][0]
        self.assertEqual(f.severity, "high")  # "ohm" vanished from options
        self.assertIn("ohm", f.evidence["options_removed"])

    def test_stem_changed_same_id(self):
        new = [q("1", "Which unit measures electrical resistance?",
                 ["Volt", "Ohm", "Ampere"], "B"),
               self.old[1], self.old[2]]
        self.assertIn("stem_changed", types(diff_banks(self.old, new)))

    def test_cli_diff_gate_exit_2(self):
        code = cli_main(["diff", str(EXAMPLES / "bank-v1.json"),
                         str(EXAMPLES / "bank-v2.json"),
                         "--fail-on", "critical"])
        self.assertEqual(code, 2)


class ClusterTests(unittest.TestCase):
    def test_cluster_keeper_is_most_complete(self):
        stem = "Which unit measures electrical resistance in a circuit?"
        plain = q("a", stem, ["Volt", "Ohm"], "B")
        rich = q("b", stem, ["Ohm", "Volt"], "A",
                 explanation="Resistance is measured in ohms.",
                 image_hash="sha256:fig1", category="electrical")
        near = q("c", "Which unit measures electrical resistance in a "
                      "circuit network?", ["Volt", "Ohm"], "B")
        report = scan_questions([plain, rich, near])
        clusters = report.clusters()
        self.assertEqual(len(clusters), 1)
        c = clusters[0]
        self.assertEqual(set(c.question_ids), {"a", "b", "c"})
        self.assertEqual(c.keep_id, "b")
        self.assertIn("has explanation", c.keep_reasons)
        self.assertEqual(set(c.merge_candidates), {"a", "c"})
        self.assertEqual(c.recommendation, "merge")

    def test_conflict_cluster_is_review_not_merge(self):
        a = q("1", "Which gas do plants absorb?",
              ["Oxygen", "Carbon dioxide"], "B")
        b = q("2", "Which gas do plants absorb?",
              ["Oxygen", "Carbon dioxide"], "A")
        clusters = scan_questions([a, b]).clusters()
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0].recommendation, "review")

    def test_numeric_variant_and_negation_not_clustered(self):
        a = q("1", "A circuit at 110 volts drives a 10 ohm load. Current?",
              ["11", "1"], "A")
        b = q("2", "A circuit at 220 volts drives a 10 ohm load. Current?",
              ["22", "2"], "A")
        self.assertEqual(scan_questions([a, b]).clusters(), [])


class FormatTests(unittest.TestCase):
    def test_moodle_xml_example(self):
        qs = load_questions(str(EXAMPLES / "moodle.xml"))
        self.assertEqual(len(qs), 3)  # essay skipped
        self.assertEqual(qs[0].id, "resistance-unit")
        self.assertEqual(qs[0].answer, 1)
        self.assertTrue(qs[0].explanation)
        self.assertIn("Electrical", qs[0].category)
        self.assertIn("shuffle_duplicate", types(scan_questions(qs)))

    def test_moodle_truefalse_and_category(self):
        qs = parse_moodle_xml(
            "<quiz><question type='category'><category>"
            "<text>Cat</text></category></question>"
            "<question type='truefalse'><name><text>t1</text></name>"
            "<questiontext><text>Sky is blue.</text></questiontext>"
            "<answer fraction='100'><text>True</text></answer>"
            "<answer fraction='0'><text>False</text></answer>"
            "</question></quiz>")
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0].category, "Cat")
        self.assertEqual(qs[0].answer, 0)

    def test_anki_tsv_header(self):
        qs = load_questions(str(EXAMPLES / "anki.tsv"))
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0].options, ("Volt", "Ohm", "Ampere", "Watt"))
        self.assertEqual(qs[0].answer, "B")
        self.assertTrue(qs[0].explanation)

    def test_anki_headerless_and_basic(self):
        qs = parse_anki_tsv(
            "Capital of France?\tLondon\tParis\tRome\tB\n"
            "Chemical symbol for water?\tH2O\n")
        self.assertEqual(qs[0].options, ("London", "Paris", "Rome"))
        self.assertEqual(qs[0].answer, "B")
        self.assertEqual(qs[1].options, ())
        self.assertEqual(qs[1].answer, "H2O")

    def test_anki_html_stripped(self):
        qs = parse_anki_tsv("Question\tA\tB\tAnswer\n"
                            "<b>Bold</b> stem?<br>line2\tYes\tNo\tA\n")
        self.assertEqual(qs[0].stem, "Bold stem? line2")

    def test_csv_alias_presets(self):
        qs = load_questions(str(EXAMPLES / "bank.csv"))
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0].options, ("Volt", "Ohm", "Ampere", "Watt"))
        self.assertEqual(qs[0].answer, "B")
        self.assertEqual(qs[0].category, "electrical")
        self.assertIn("shuffle_duplicate", types(scan_questions(qs)))

    def test_csv_chinese_headers_and_letter_columns(self):
        qs = parse_csv("題目,A,B,C,答案,解析\n水的化學式？,H2O,CO2,O2,A,水是H2O\n")
        self.assertEqual(qs[0].options, ("H2O", "CO2", "O2"))
        self.assertEqual(qs[0].answer, "A")
        self.assertTrue(qs[0].explanation)

    def test_csv_unknown_header_raises(self):
        with self.assertRaises(ValueError):
            parse_csv("foo,bar\n1,2\n")


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.report = scan_questions(load_questions(
            str(EXAMPLES / "synthetic-bank.json")))

    def test_json_report_has_clusters(self):
        data = json.loads(json.dumps(self.report.to_dict()))
        self.assertIn("clusters", data)
        self.assertEqual(data["summary"]["duplicate_clusters"],
                         len(data["clusters"]))
        self.assertGreater(len(data["clusters"]), 0)

    def test_html_report_self_contained_and_grouped(self):
        page = render_html(self.report)
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertIn("answer_conflict", page)
        self.assertIn("critical", page)
        self.assertIn("Duplicate clusters", page)
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)
        self.assertNotIn("<script", page)

    def test_html_escapes_question_text(self):
        evil = q("x", "<script>alert(1)</script> stem?",
                 ["<b>A</b>", "B"], "A")
        dupe = q("y", "<script>alert(1)</script> stem?",
                 ["<b>A</b>", "B"], "A")
        page = render_html(scan_questions([evil, dupe]))
        self.assertNotIn("<script>alert", page)

    def test_cli_scan_html_out_and_gate(self):
        with tempfile.TemporaryDirectory() as td:
            out = str(Path(td) / "report.html")
            code = cli_main(["scan", str(EXAMPLES / "synthetic-bank.json"),
                             "--format", "html", "--out", out,
                             "--fail-on", "critical"])
            self.assertEqual(code, 2)
            self.assertIn("qbankguard scan report",
                          Path(out).read_text(encoding="utf-8"))


class ShortStemGuardTests(unittest.TestCase):
    def test_boilerplate_stem_unrelated_options_filtered(self):
        from short_stem import measure
        off, on = measure(False), measure(True)
        self.assertGreater(off["false_positive_pairs"], 100)
        self.assertEqual(on["false_positive_pairs"], 0)
        self.assertEqual(on["true_pairs_found"], on["planted_true_pairs"])
        self.assertEqual(off["true_pairs_found"], on["true_pairs_found"])

    def test_short_negation_flip_still_caught(self):
        a = q("1", "下列敘述何者正確？", ["甲敘述", "乙敘述"], "A")
        b = q("2", "下列敘述何者錯誤？", ["甲敘述", "乙敘述"], "B")
        self.assertIn("negation_flip", types(scan_questions([a, b])))


class NegationAndNumericV02Tests(unittest.TestCase):
    def test_expanded_negation_markers(self):
        for stem in ["Which of the following is not an example of a metal?",
                     "All of the following are conductors except:",
                     "下列何者不適當？", "哪一個不是絕緣材料？",
                     "下列敘述何者不符合規定？"]:
            self.assertTrue(negation_markers(stem), stem)
        self.assertFalse(negation_markers("下列敘述何者正確？"))

    def test_numeric_variant_in_options_only(self):
        a = q("1", "What current flows through the resistor?",
              ["11 amperes", "1 ampere", "110 amperes"], "A")
        b = q("2", "What current flows through the resistor?",
              ["22 amperes", "2 amperes", "220 amperes"], "A")
        report = scan_questions([a, b])
        self.assertEqual(types(report), ["numeric_variant"])
        self.assertEqual(report.findings[0].recommendation, "keep")

    def test_boilerplate_stem_different_options_not_numeric_variant(self):
        a = q("1", "下列敘述何者正確？",
              ["電壓定義敘述1", "電壓量測方法1"], "A")
        b = q("2", "下列敘述何者正確？",
              ["電流定義敘述2", "電流量測方法2"], "A")
        self.assertNotIn("numeric_variant", types(scan_questions([a, b])))


if __name__ == "__main__":
    unittest.main()
