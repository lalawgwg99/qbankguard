"""Version diff: old bank vs new bank.

The maintainer's question is never "is my bank clean?" in the abstract;
it is "what did this edit just change?"  diff_banks answers that:

* answer_changed    -- same question, correct-option *content* changed
                       (critical: this silently re-keys an exam)
* options_changed   -- option set changed (high if the old correct
                       content vanished from the options)
* stem_changed      -- same id, stem text changed
* question_removed  -- in old, not in new (medium: accidental deletion?)
* question_added    -- in new, not in old (info)

Matching is by id first, then by shuffle-invariant canonical key (so a
re-imported question with a new id but identical content is matched, and
an answer flip under a new id is still caught), then by normalized stem
(so option edits are matched). Answer comparison is always by correct
option content, never by letter: reordering options is not a change.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence

from .core import (Finding, Question, answer_content, canonical_key,
                   normalize_option, normalize_text)

__all__ = ["DiffReport", "diff_banks"]


@dataclass
class DiffReport:
    old_total: int
    new_total: int
    findings: list[Finding] = field(default_factory=list)

    def summary(self) -> dict:
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.type] = counts.get(f.type, 0) + 1
        return {"old_total": self.old_total, "new_total": self.new_total,
                "total_changes": len(self.findings), "by_type": counts}

    def to_dict(self) -> dict:
        return {"summary": self.summary(),
                "findings": [f.to_dict() for f in self.findings]}


def _match(old: list[Question], new: list[Question]):
    """Return (pairs, removed_old_idx, added_new_idx)."""
    pairs: list[tuple[int, int]] = []
    old_left = set(range(len(old)))
    new_left = set(range(len(new)))

    def match_by(key_fn):
        new_by_key: dict[str, list[int]] = {}
        for j in sorted(new_left):
            new_by_key.setdefault(key_fn(new[j]), []).append(j)
        for i in sorted(old_left):
            bucket = new_by_key.get(key_fn(old[i]))
            if bucket:
                j = bucket.pop(0)
                pairs.append((i, j))
                old_left.discard(i)
                new_left.discard(j)

    # 1. Stable ids (only when the id is unique on both sides).
    from collections import Counter
    old_ids = Counter(q.id for q in old)
    new_ids = Counter(q.id for q in new)
    match_by(lambda q: q.id if old_ids[q.id] == 1 and new_ids[q.id] == 1
             else f"\x00dup\x00{id(q)}")
    # 2. Canonical key: same stem + same option set, any id/order.
    match_by(canonical_key)
    # 3. Normalized stem: option-set edits.
    match_by(lambda q: normalize_text(q.stem))
    return pairs, sorted(old_left), sorted(new_left)


def diff_banks(old: Sequence[Question],
               new: Sequence[Question]) -> DiffReport:
    old, new = list(old), list(new)
    pairs, removed, added = _match(old, new)
    findings: list[Finding] = []

    for i, j in pairs:
        o, nw = old[i], new[j]
        ids = [o.id] if o.id == nw.id else [o.id, nw.id]
        old_ans, new_ans = answer_content(o), answer_content(nw)
        old_opts = sorted(normalize_option(x) for x in o.options)
        new_opts = sorted(normalize_option(x) for x in nw.options)
        stem_same = normalize_text(o.stem) == normalize_text(nw.stem)

        if old_ans is not None and new_ans is not None and old_ans != new_ans:
            findings.append(Finding(
                type="answer_changed", question_ids=ids, similarity=1.0,
                severity="critical", recommendation="review",
                evidence={
                    "diff": "correct option content changed between versions",
                    "old_answer_content": old_ans,
                    "new_answer_content": new_ans,
                    "old_answer_letter": str(o.answer),
                    "new_answer_letter": str(nw.answer),
                }))
        if old_opts != new_opts:
            lost = old_ans is not None and old_ans not in new_opts
            findings.append(Finding(
                type="options_changed", question_ids=ids, similarity=1.0,
                severity="high" if lost else "medium",
                recommendation="review",
                evidence={
                    "diff": "option set changed between versions"
                            + ("; old correct content no longer among options"
                               if lost else ""),
                    "options_removed": sorted(set(old_opts) - set(new_opts)),
                    "options_added": sorted(set(new_opts) - set(old_opts)),
                    "old_answer_content": old_ans,
                    "new_answer_content": new_ans,
                }))
        if not stem_same:
            findings.append(Finding(
                type="stem_changed", question_ids=ids, similarity=1.0,
                severity="medium", recommendation="review",
                evidence={"diff": "stem text changed between versions",
                          "old_stem": o.stem, "new_stem": nw.stem}))

    for i in removed:
        findings.append(Finding(
            type="question_removed", question_ids=[old[i].id],
            similarity=0.0, severity="medium", recommendation="review",
            evidence={"diff": "present in old bank, absent in new bank",
                      "stem": old[i].stem}))
    for j in added:
        findings.append(Finding(
            type="question_added", question_ids=[new[j].id],
            similarity=0.0, severity="info", recommendation="keep",
            evidence={"diff": "absent in old bank, present in new bank",
                      "stem": new[j].stem}))

    order = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
    findings.sort(key=lambda f: (order[f.severity], f.type, f.question_ids))
    return DiffReport(old_total=len(old), new_total=len(new),
                      findings=findings)
