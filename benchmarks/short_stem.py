"""Short-stem false-positive measurement (v0.2 short-stem guard).

The dominant CJK noise source is the boilerplate stem: dozens of
unrelated questions share a stem like "which of the following
statements is correct?" while the actual content lives in the options.
Stem-only Jaccard scores them 1.0 and floods near-duplicate review.
The guard raises the bar for short stems and requires option-set
agreement (combined similarity), so boilerplate stems with unrelated
options are filtered while true copies (same options) still pass.

Run: PYTHONPATH=src python3 benchmarks/short_stem.py
All questions are synthetic; no real exam content.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from qbankguard import Question, ScanConfig, scan_questions

# 40 unrelated questions on two boilerplate stems; content lives in the
# options, which are all distinct. Any near_duplicate among them is a
# false positive.
TOPICS = ["電壓", "電流", "電阻", "功率", "頻率", "電容", "電感", "磁通",
          "轉速", "扭力", "壓力", "流量", "溫度", "濕度", "照度", "音量",
          "重量", "長度", "面積", "體積"]


def make_bank():
    qs, unrelated_ids, planted_pairs = [], set(), []
    for i, topic in enumerate(TOPICS):
        for prefix, stem in (("u", "下列敘述何者正確？"),
                             ("v", "下列何者敘述正確？")):
            qid = f"{prefix}{i}"
            unrelated_ids.add(qid)
            qs.append(Question(
                id=qid, stem=stem,
                options=(f"{topic}的定義敘述{i}", f"{topic}的量測方法{i}",
                         f"{topic}的應用範圍{i}", f"{topic}的注意事項{i}"),
                answer="A"))
    # Planted true near-duplicates: longer stems, one character changed,
    # identical options and answer.
    bases = [
        "在串聯電路中總電阻等於各電阻之和下列敘述何者正確",
        "三相感應電動機啟動時轉子電流最大下列敘述何者正確",
        "變壓器鐵心使用矽鋼片疊製的主要目的是減少何種損失",
        "接地電阻測量時輔助電極應與待測電極保持適當距離",
        "漏電斷路器動作電流設定值通常為多少毫安培較為適當",
    ]
    for i, stem in enumerate(bases):
        a, b = f"t{i}a", f"t{i}b"
        opts = (f"正確敘述{i}", f"錯誤敘述甲{i}", f"錯誤敘述乙{i}",
                f"錯誤敘述丙{i}")
        qs.append(Question(id=a, stem=stem + "？", options=opts, answer="A"))
        typo = stem[:6] + ("的" if stem[6] != "的" else "之") + stem[7:]
        qs.append(Question(id=b, stem=typo + "？", options=opts, answer="A"))
        planted_pairs.append(frozenset((a, b)))
    return qs, unrelated_ids, planted_pairs


def measure(guard: bool) -> dict:
    qs, unrelated_ids, planted = make_bank()
    report = scan_questions(qs, ScanConfig(short_stem_guard=guard))
    fp = tp = 0
    for f in report.findings:
        if f.type != "near_duplicate":
            continue
        pair = frozenset(f.question_ids)
        if pair in planted:
            tp += 1
        elif set(f.question_ids) <= unrelated_ids:
            fp += 1
    n_unrelated = len(unrelated_ids)
    return {"guard": guard, "questions": len(qs),
            "unrelated_questions": n_unrelated,
            "false_positive_pairs": fp,
            "fp_per_unrelated_question": round(fp / n_unrelated, 3),
            "planted_true_pairs": len(planted), "true_pairs_found": tp}


if __name__ == "__main__":
    for guard in (False, True):
        print(measure(guard))
