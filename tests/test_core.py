import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qbankguard import (Question, ScanConfig, answer_content, canonical_key,
                        jaccard, scan_questions, shingles)
from qbankguard.core import average_hash_ppm, negation_markers


def q(id, stem, options, answer, **kw):
    return Question(id=id, stem=stem, options=tuple(options), answer=answer, **kw)


def types(report):
    return [f.type for f in report.findings]


class CanonicalTests(unittest.TestCase):
    def test_shuffle_same_canonical_and_answer_content(self):
        a = q("1", "Which unit measures resistance?",
              ["Volt", "Ohm", "Ampere", "Watt"], "B")
        b = q("2", "Which unit measures resistance?",
              ["Ohm", "Watt", "Volt", "Ampere"], "A")
        self.assertEqual(canonical_key(a), canonical_key(b))
        self.assertEqual(answer_content(a), "ohm")
        self.assertEqual(answer_content(a), answer_content(b))
        report = scan_questions([a, b])
        self.assertEqual(types(report), ["shuffle_duplicate"])
        self.assertEqual(report.findings[0].recommendation, "merge")

    def test_answer_conflict_by_content_not_letter(self):
        a = q("1", "Which gas do plants absorb?",
              ["Oxygen", "Carbon dioxide"], "B")
        b = q("2", "Which gas do plants absorb?",
              ["Carbon dioxide", "Oxygen"], "B")  # same letter, diff content
        report = scan_questions([a, b])
        self.assertEqual(types(report), ["answer_conflict"])
        f = report.findings[0]
        self.assertEqual(f.severity, "critical")
        self.assertEqual(set(f.evidence["answer_contents"]),
                         {"oxygen", "carbon dioxide"})

    def test_exact_duplicate(self):
        a = q("1", "Capital of France?", ["London", "Paris"], "B")
        b = q("2", "Capital of France?", ["London", "Paris"], "B")
        self.assertEqual(types(scan_questions([a, b])), ["exact_duplicate"])

    def test_option_prefixes_and_answer_forms(self):
        a = q("1", "Pick a color", ["A. Red", "B. Blue"], 1)
        b = q("2", "Pick a color", ["Blue", "Red"], "Blue")
        self.assertEqual(canonical_key(a), canonical_key(b))
        self.assertEqual(answer_content(a), answer_content(b))

    def test_cjk_shuffle(self):
        a = q("1", "下列何者是水的化學式？", ["H2O", "CO2", "O2", "NaCl"], "A")
        b = q("2", "下列何者是水的化學式？", ["CO2", "O2", "H2O", "NaCl"], "C")
        self.assertEqual(types(scan_questions([a, b])), ["shuffle_duplicate"])


class VariantAndNegationTests(unittest.TestCase):
    def test_numeric_variant_kept_not_duplicate(self):
        a = q("1", "A circuit at 110 volts drives a 10 ohm load. Current?",
              ["11", "1"], "A")
        b = q("2", "A circuit at 220 volts drives a 10 ohm load. Current?",
              ["22", "2"], "A")
        report = scan_questions([a, b])
        self.assertEqual(types(report), ["numeric_variant"])
        self.assertEqual(report.findings[0].recommendation, "keep")

    def test_negation_flip_high_risk(self):
        a = q("1", "Which statement about water is correct?",
              ["It boils at 100C", "It is helium"], "A")
        b = q("2", "Which statement about water is incorrect?",
              ["It boils at 100C", "It is helium"], "B")
        report = scan_questions([a, b])
        self.assertIn("negation_flip", types(report))
        f = [x for x in report.findings if x.type == "negation_flip"][0]
        self.assertEqual(f.severity, "high")
        self.assertEqual(f.recommendation, "review")

    def test_negation_markers_cjk(self):
        self.assertTrue(negation_markers("下列何者錯誤？"))
        self.assertFalse(negation_markers("下列何者正確？"))


class NearDuplicateTests(unittest.TestCase):
    def test_near_duplicate_detected(self):
        a = q("1", "What is the main function of a transformer in a power "
                   "distribution system?", ["Step voltage", "Store energy"], "A")
        b = q("2", "What is the main function of a transformer in a power "
                   "distribution network?", ["Step voltage", "Store energy"], "A")
        report = scan_questions([a, b])
        self.assertIn("near_duplicate", types(report))

    def test_unrelated_not_flagged(self):
        a = q("1", "What is the capital of France?", ["Paris", "Rome"], "A")
        b = q("2", "How does photosynthesis work in leaves?",
              ["Sunlight", "Gravity"], "A")
        self.assertEqual(scan_questions([a, b]).findings, [])

    def test_jaccard_and_shingles(self):
        s1 = shingles("the quick brown fox jumps")
        s2 = shingles("the quick brown fox leaps")
        self.assertGreater(jaccard(s1, s2), 0.4)
        self.assertEqual(jaccard(s1, s1), 1.0)


class ImageAndValidationTests(unittest.TestCase):
    def test_image_duplicate(self):
        a = q("1", "Which valve is shown?", ["A", "B"], "A",
              image_hash="sha256:abc")
        b = q("2", "Name the gauge in the figure", ["A", "B"], "A",
              image_hash="sha256:abc")
        self.assertIn("image_duplicate", types(scan_questions([a, b])))

    def test_average_hash_ppm(self):
        # 8x8 PGM, left half black, right half white
        raster = bytes([0] * 4 + [255] * 4) * 8
        data = b"P5\n8 8\n255\n" + raster
        h1 = average_hash_ppm(data)
        self.assertTrue(h1.startswith("ahash:"))
        self.assertEqual(h1, average_hash_ppm(data))
        inverted = b"P5\n8 8\n255\n" + bytes([255] * 4 + [0] * 4) * 8
        self.assertNotEqual(h1, average_hash_ppm(inverted))

    def test_from_dict_validation(self):
        with self.assertRaises(ValueError):
            Question.from_dict({"options": []}, 0)
        qq = Question.from_dict(
            {"stem": "S?", "options": {"B": "two", "A": "one"},
             "answer": "A"}, 0)
        self.assertEqual(qq.options, ("one", "two"))

    def test_empty_bank(self):
        report = scan_questions([])
        self.assertEqual(report.summary()["total_questions"], 0)
        self.assertEqual(report.findings, [])


if __name__ == "__main__":
    unittest.main()
