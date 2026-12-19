"""Importers: JSON, CSV (field-alias presets), Anki TSV, Moodle XML.

Maintainers do not keep banks in our JSON shape; they keep them in
Moodle, Anki, or a spreadsheet. Each importer maps those shapes onto
Question with the same semantics (answer by letter/index/text), and
unknown columns are ignored rather than fatal.
"""
from __future__ import annotations

import csv
import html
import io
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .core import Question

__all__ = ["load_questions", "parse_moodle_xml", "parse_anki_tsv",
           "parse_csv", "parse_json"]

# ---------------------------------------------------------------------------
# Field-alias presets (CSV / TSV headers, case-insensitive)
# ---------------------------------------------------------------------------

_ALIASES = {
    "id": {"id", "qid", "question_id", "question id", "no", "number", "編號"},
    "stem": {"stem", "question", "text", "prompt", "front", "題目", "問題",
             "題幹"},
    "answer": {"answer", "correct", "correct_answer", "correct answer",
               "key", "answer_key", "答案", "正確答案"},
    "explanation": {"explanation", "rationale", "feedback", "解析", "詳解",
                    "說明"},
    "category": {"category", "topic", "subject", "tags", "tag", "分類",
                 "科目"},
    "image_hash": {"image_hash", "image", "figure", "圖片"},
}
_OPTION_RE = re.compile(
    r"^(?:option|choice|opt|選項)\s*[_ ]?([a-h1-8])$|^([a-h])$",
    re.IGNORECASE)


def _field_map(headers: list[str]) -> dict:
    """Map canonical field -> column name; options -> ordered columns."""
    mapping: dict = {"options": []}
    option_cols: list[tuple[int, str]] = []
    for h in headers:
        if h is None:
            continue
        key = h.strip().lower()
        matched = False
        for canonical, aliases in _ALIASES.items():
            if key in aliases and canonical not in mapping:
                mapping[canonical] = h
                matched = True
                break
        if matched:
            continue
        m = _OPTION_RE.match(key)
        if m:
            token = (m.group(1) or m.group(2)).lower()
            pos = int(token) if token.isdigit() else ord(token) - ord("a") + 1
            option_cols.append((pos, h))
    mapping["options"] = [h for _, h in sorted(option_cols)]
    return mapping


def _row_to_question(row: dict, mapping: dict, index: int) -> Question:
    def get(field):
        col = mapping.get(field)
        val = row.get(col) if col else None
        return val.strip() if isinstance(val, str) else val

    options = []
    for col in mapping["options"]:
        val = row.get(col)
        if val is not None and str(val).strip() != "":
            options.append(str(val).strip())
    # Options may also live in one column: "A. x | B. y | C. z"
    if not options:
        for col in ("options", "choices", "選項"):
            raw = row.get(col) or row.get(col.capitalize())
            if raw:
                options = [p.strip() for p in re.split(r"[|;；]", str(raw))
                           if p.strip()]
                break
    return Question.from_dict({
        "id": get("id") or index,
        "stem": get("stem"),
        "options": options,
        "answer": get("answer"),
        "explanation": get("explanation"),
        "category": get("category"),
        "image_hash": get("image_hash"),
    }, index)


def parse_csv(text: str) -> list[Question]:
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return []
    mapping = _field_map(list(rows[0].keys()))
    if "stem" not in mapping:
        raise ValueError(
            "CSV header has no recognizable stem column "
            f"(got {list(rows[0].keys())}); expected one of "
            "stem/question/text/prompt")
    return [_row_to_question(r, mapping, i) for i, r in enumerate(rows)
            if any(v and str(v).strip() for v in r.values())]


# ---------------------------------------------------------------------------
# Anki TSV
# ---------------------------------------------------------------------------

def parse_anki_tsv(text: str) -> list[Question]:
    """Anki plain-text export: tab-separated, optional #directives.

    Supported note shapes:
    * Header row naming fields (Question/A/B/C/D/Answer/Explanation...),
      mapped through the same alias presets as CSV.
    * Headerless multiple-choice notes: stem, option..., answer-letter
      (last column a single letter A-H or the correct option text).
    * Basic Front/Back notes: stem=Front, answer=Back, no options
      (still useful for exact/near-duplicate checks).
    HTML in fields is stripped; <br> becomes a space.
    """
    lines, columns = [], None
    for line in text.splitlines():
        if line.startswith("#"):
            if line.lower().startswith("#columns:"):
                columns = [c.strip() for c in line.split(":", 1)[1].split("\t")]
            continue
        if line.strip():
            lines.append(line)
    if not lines:
        return []
    rows = [line.split("\t") for line in lines]

    def clean(s: str) -> str:
        s = re.sub(r"<br\s*/?>", " ", s, flags=re.IGNORECASE)
        s = re.sub(r"<[^>]+>", "", s)
        return html.unescape(s).strip()

    # Header detection: explicit #columns, or a first row that maps.
    header = columns
    if header is None:
        candidate = [clean(c) for c in rows[0]]
        mapping = _field_map(candidate)
        if "stem" in mapping and (mapping["options"] or "answer" in mapping):
            header = candidate
            rows = rows[1:]
    if header is not None:
        mapping = _field_map([h.strip() for h in header])
        # Anki "Back" is the answer of a basic note.
        if "answer" not in mapping:
            for h in header:
                if h.strip().lower() == "back":
                    mapping["answer"] = h
        out = []
        for i, cells in enumerate(rows):
            row = {header[k]: clean(cells[k]) if k < len(cells) else ""
                   for k in range(len(header))}
            out.append(_row_to_question(row, mapping, i))
        return out

    out = []
    for i, cells in enumerate(rows):
        cells = [clean(c) for c in cells]
        if len(cells) >= 4 and re.fullmatch(r"[A-Ha-h]", cells[-1]):
            out.append(Question(id=str(i), stem=cells[0],
                                options=tuple(cells[1:-1]),
                                answer=cells[-1].upper()))
        elif len(cells) >= 2:
            out.append(Question(id=str(i), stem=cells[0], options=(),
                                answer=cells[1]))
        else:
            out.append(Question(id=str(i), stem=cells[0], options=(),
                                answer=None))
    return out


# ---------------------------------------------------------------------------
# Moodle XML
# ---------------------------------------------------------------------------

def _strip_html(s: str) -> str:
    s = re.sub(r"<br\s*/?>", " ", s or "", flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def _child_text(elem, path: str) -> str:
    node = elem.find(path)
    return _strip_html(node.text or "") if node is not None else ""


def parse_moodle_xml(text: str) -> list[Question]:
    """Moodle question-bank XML export (multichoice + truefalse).

    Category pseudo-questions set the category for following questions.
    The answer with fraction=100 is the key; general feedback becomes
    the explanation. Other question types are skipped.
    """
    root = ET.fromstring(text)
    out: list[Question] = []
    category = None
    for qelem in root.iter("question"):
        qtype = qelem.get("type", "")
        if qtype == "category":
            category = _child_text(qelem, "category/text") or category
            continue
        if qtype not in ("multichoice", "truefalse"):
            continue
        stem = _child_text(qelem, "questiontext/text")
        if not stem:
            continue
        name = _child_text(qelem, "name/text")
        options, answer = [], None
        for aelem in qelem.findall("answer"):
            opt = _child_text(aelem, "text")
            if not opt:
                continue
            try:
                fraction = float(aelem.get("fraction", "0"))
            except ValueError:
                fraction = 0.0
            if fraction >= 100:
                answer = len(options)
            options.append(opt)
        explanation = _child_text(qelem, "generalfeedback/text") or None
        out.append(Question(
            id=name or str(len(out)), stem=stem, options=tuple(options),
            answer=answer, category=category, explanation=explanation))
    return out


# ---------------------------------------------------------------------------
# JSON + dispatch
# ---------------------------------------------------------------------------

def parse_json(text: str) -> list[Question]:
    data = json.loads(text)
    if isinstance(data, dict):
        data = data.get("questions", data.get("items"))
        if data is None:
            raise ValueError("JSON object must contain a 'questions' list")
    if not isinstance(data, list):
        raise ValueError("expected a JSON list of questions")
    return [Question.from_dict(d, i) for i, d in enumerate(data)]


def load_questions(path: str) -> list[Question]:
    text = Path(path).read_text(encoding="utf-8-sig")
    lower = path.lower()
    if lower.endswith(".xml"):
        return parse_moodle_xml(text)
    if lower.endswith((".tsv", ".txt")):
        return parse_anki_tsv(text)
    if lower.endswith(".csv"):
        return parse_csv(text)
    if lower.endswith(".json"):
        return parse_json(text)
    # Sniff by content for extensionless files.
    stripped = text.lstrip()
    if stripped.startswith("<"):
        return parse_moodle_xml(text)
    if stripped.startswith(("[", "{")):
        return parse_json(text)
    if "\t" in text.splitlines()[0]:
        return parse_anki_tsv(text)
    return parse_csv(text)
