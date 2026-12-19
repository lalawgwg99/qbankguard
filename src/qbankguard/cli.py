"""Command line interface.

  qbankguard scan bank.json|bank.csv|bank.tsv|bank.xml
             [--format text|json|html] [--out FILE]
             [--threshold 0.70] [--fail-on critical]
  qbankguard diff old.json new.json
             [--format text|json|html] [--out FILE] [--fail-on critical]

Exit codes: 0 clean / below gate, 1 load error, 2 CI gate tripped.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core import ScanConfig, scan_questions
from .diff import diff_banks
from .formats import load_questions
from .report import (render_diff_html, render_diff_text, render_html,
                     render_json, render_text)

_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def _emit(output: str, out_path) -> None:
    if out_path:
        Path(out_path).write_text(output + "\n", encoding="utf-8")
    else:
        print(output)


def _gate(findings, fail_on) -> int:
    if fail_on and any(_ORDER[f.severity] <= _ORDER[fail_on]
                       for f in findings):
        return 2
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="qbankguard",
        description="Audit a question bank for duplicates, shuffle copies, "
                    "answer conflicts, numeric variants and negation flips; "
                    "or diff two bank versions for silent answer changes.")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser(
        "scan", help="scan a JSON/CSV/Anki-TSV/Moodle-XML question bank")
    scan.add_argument("input", help="path to question bank file")
    scan.add_argument("--format", choices=["text", "json", "html"],
                      default="text")
    scan.add_argument("--out", help="write report to this file instead of stdout")
    scan.add_argument("--threshold", type=float, default=0.70,
                      help="near-duplicate Jaccard threshold (default 0.70)")
    scan.add_argument("--fail-on", choices=["critical", "high", "medium"],
                      help="exit 2 if a finding at or above this severity exists (CI gate)")

    diff = sub.add_parser(
        "diff", help="diff old vs new bank: answer/option/stem changes, "
                     "added and removed questions")
    diff.add_argument("old", help="path to old bank file")
    diff.add_argument("new", help="path to new bank file")
    diff.add_argument("--format", choices=["text", "json", "html"],
                      default="text")
    diff.add_argument("--out", help="write report to this file instead of stdout")
    diff.add_argument("--fail-on", choices=["critical", "high", "medium"],
                      help="exit 2 if a change at or above this severity exists (CI gate)")

    args = parser.parse_args(argv)

    try:
        if args.command == "scan":
            questions = load_questions(args.input)
            report = scan_questions(
                questions, ScanConfig(near_threshold=args.threshold))
            output = {"text": render_text, "json": render_json,
                      "html": render_html}[args.format](report)
        else:
            report = diff_banks(load_questions(args.old),
                                load_questions(args.new))
            output = {"text": render_diff_text, "json": render_json,
                      "html": render_diff_html}[args.format](report)
    except Exception as exc:  # load/parse errors: plain message, exit 1
        print(f"error: {exc}", file=sys.stderr)
        return 1

    _emit(output, args.out)
    return _gate(report.findings, args.fail_on)


if __name__ == "__main__":
    raise SystemExit(main())
