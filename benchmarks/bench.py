"""Synthetic benchmark: scale, planted-issue recall, brute-force check.

Run:  PYTHONPATH=src python3 benchmarks/bench.py [--quick]
All questions are synthetic word-salad templates; no real exam content.
Base stems are lexically diverse (random word sequences) so unrelated
questions are genuinely dissimilar, like a real multi-topic bank.
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qbankguard import Question, jaccard, scan_questions, shingles

VOCAB = (
    "circuit valve motor sensor pump relay bearing transformer compressor "
    "turbine actuator inverter voltage pressure flow temperature torque "
    "current speed humidity resistance capacitance inductance frequency "
    "phase load torque friction viscosity density altitude latitude "
    "harbor meadow granite velvet copper silver timber marble orchard "
    "lantern compass anchor saddle basket candle dagger ember fjord "
    "glacier harvest island jungle kettle lagoon magnet needle ocean "
    "prairie quartz ridge summit tundra umbrella valley walnut xenon "
    "yonder zephyr almond beacon cedar delta eclipse falcon garnet "
    "heron ivory jasper koala lemon mosaic nectar onyx pepper quiver "
    "raven saffron topaz urchin violet willow yellow zinc apricot "
    "breeze canyon dolphin elm fig grove hazel iris juniper kelp "
    "lilac maple nutmeg olive pebble quince rowan sorrel thistle"
).split()
# Expand with synthetic compound words so a 100k bank stays lexically
# diverse like a real multi-topic bank (a 150-word vocab saturates).
VOCAB += [a + b for a in VOCAB[:60] for b in VOCAB[60:100]]


def salad(rng: random.Random, words: int = 16) -> str:
    return " ".join(rng.choice(VOCAB) for _ in range(words))


def make_bank(n: int, seed: int = 42):
    """n base questions + planted issues. Returns (questions, planted)."""
    rng = random.Random(seed)
    qs: list[Question] = []
    for i in range(n):
        stem = f"Which statement about {salad(rng)} is true in context {i}?"
        opts = [f"Option alpha {i}", f"Option beta {i}",
                f"Option gamma {i}", f"Option delta {i}"]
        qs.append(Question(id=f"b{i}", stem=stem, options=tuple(opts),
                           answer="A"))
    planted = {"shuffle_duplicate": 0, "answer_conflict": 0,
               "exact_duplicate": 0, "numeric_variant": 0,
               "negation_flip": 0, "near_duplicate": 0}
    k = max(10, n // 100)  # 1% per type
    for t in range(k):
        base = qs[t * 10]
        qs.append(Question(id=f"p-shuffle-{t}", stem=base.stem,
                           options=tuple(reversed(base.options)), answer="D"))
        planted["shuffle_duplicate"] += 1
        base2 = qs[t * 10 + 1]
        qs.append(Question(id=f"p-conflict-{t}", stem=base2.stem,
                           options=base2.options, answer="C"))
        planted["answer_conflict"] += 1
        base3 = qs[t * 10 + 2]
        qs.append(Question(id=f"p-exact-{t}", stem=base3.stem,
                           options=base3.options, answer=base3.answer))
        planted["exact_duplicate"] += 1
        uniq = salad(rng, 10)
        stem = (f"A heater in the {uniq} workshop rated at {{v}} volts "
                f"draws current through a fixed element during inspection?")
        qs.append(Question(id=f"p-num-a-{t}", stem=stem.format(v=110),
                           options=("11", "1", "110", "0"), answer="A"))
        qs.append(Question(id=f"p-num-b-{t}", stem=stem.format(v=220),
                           options=("22", "2", "220", "0"), answer="A"))
        planted["numeric_variant"] += 1
        uniq2 = salad(rng, 10)
        stem_n = (f"Which statement about the {uniq2} safety manual "
                  f"section is {{pol}} regarding inspection intervals?")
        qs.append(Question(id=f"p-neg-a-{t}",
                           stem=stem_n.format(pol="correct"),
                           options=("Inspect yearly", "Never inspect"),
                           answer="A"))
        qs.append(Question(id=f"p-neg-b-{t}",
                           stem=stem_n.format(pol="incorrect"),
                           options=("Inspect yearly", "Never inspect"),
                           answer="B"))
        planted["negation_flip"] += 1
        base4 = qs[t * 10 + 3]
        words = base4.stem.split()
        words[5] = "zebra" if words[5] != "zebra" else "yonder"
        qs.append(Question(id=f"p-near-{t}", stem=" ".join(words),
                           options=base4.options, answer=base4.answer))
        planted["near_duplicate"] += 1
    return qs, planted


def brute_force_check(n: int = 1000) -> dict:
    """Compare engine reported pairs vs O(n^2) exact Jaccard truth."""
    qs, _ = make_bank(n, seed=7)
    sets = [shingles(q.stem) for q in qs]
    truth = set()
    for i in range(len(qs)):
        for j in range(i + 1, len(qs)):
            if jaccard(sets[i], sets[j]) >= 0.70:
                truth.add(frozenset((qs[i].id, qs[j].id)))
    report = scan_questions(qs)
    found = set()
    for f in report.findings:
        ids = f.question_ids
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                found.add(frozenset((ids[x], ids[y])))
    tp = len(truth & found)
    return {
        "questions": len(qs),
        "brute_force_pairs_jaccard>=0.70": len(truth),
        "engine_pairs_reported": len(found),
        "recall": round(tp / len(truth), 4) if truth else 1.0,
        "precision": round(tp / len(found), 4) if found else 1.0,
        "note": "precision <1 only from image/numeric group pair expansion; "
                "near-duplicate similarities are exact Jaccard",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true",
                    help="only 10k scale + brute-force check")
    args = ap.parse_args()
    scales = [10_000] if args.quick else [10_000, 100_000]
    for n in scales:
        qs, planted = make_bank(n)
        start = time.perf_counter()
        report = scan_questions(qs)
        elapsed = time.perf_counter() - start
        by_type = report.summary()["by_type"]
        print(f"\n== scale {n} base + planted = {len(qs)} questions ==")
        print(f"scan time: {elapsed:.2f}s")
        for kind, expected in planted.items():
            got = by_type.get(kind, 0)
            print(f"  {kind}: planted {expected}, found {got} "
                  f"({got / expected:.1%})")
        extra = {k: v for k, v in by_type.items() if k not in planted}
        if extra:
            print(f"  other findings: {extra}")
    print("\n== brute-force comparison (1,000 base) ==")
    for k, v in brute_force_check().items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
