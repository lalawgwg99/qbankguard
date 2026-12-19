# qbankguard

**A question-bank integrity engine.** It finds the ways a question bank
quietly rots — duplicates that survive option shuffling, answer keys that
disagree with themselves, and look-alike questions that must *not* be
deleted — and reports each finding with evidence. Nothing is ever
auto-deleted.

Built for people who sell courses, certification banks, or corporate
training: run it before you ship, in CI, or whenever you merge banks.

**No GitHub, no install?** Use the free web version:
**https://qbankguard-app.pages.dev/** — paste or upload a JSON/CSV bank
and scan it entirely in your browser. Your bank never leaves your device.
It also diffs two bank versions, so an edit that silently changes an
answer key fails your pull request instead of your students.

## What it detects

| Finding | Meaning | Severity |
|---|---|---|
| `answer_conflict` | Same stem + same option set, but the **correct option content** differs between copies (letter comparison would miss this when options are shuffled) | critical |
| `negation_flip` | Near-identical stems, opposite polarity ("which is correct" vs "which is incorrect") — answer logic inverted, never merge | high |
| `near_duplicate` | Stem similarity above threshold (exact Jaccard, verified — not an estimate); flagged harder when answers also disagree | medium/high |
| `exact_duplicate` | Identical stem, option order, and answer | medium |
| `shuffle_duplicate` | Same question with options reordered; answer letter moved, answer content identical | medium |
| `image_duplicate` | Identical image hash across questions | low |
| `numeric_variant` | Stems identical except for numbers (110V → 220V): legitimate parameter variants, classified separately so you don't delete them | info (keep) |

Every finding carries a similarity score, a plain-language diff, the
evidence behind it (answer contents, differing numbers, negation markers),
a severity, and a recommended action: `merge`, `review`, or `keep`.

Duplicate findings are also grouped into **clusters** (union-find over
exact/shuffle/near/image/conflict findings). Each cluster recommends a
keeper — the most complete copy, scored by explanation, figure,
resolvable answer, options, stem and category — with the reasons, and
lists the merge candidates. Clusters containing an answer conflict are
`review`, never `merge`. Numeric variants and negation flips are never
clustered: both copies must stay.

## Quick start

Zero dependencies, Python ≥ 3.10.

```bash
PYTHONPATH=src python3 -m qbankguard scan examples/synthetic-bank.json
PYTHONPATH=src python3 -m qbankguard scan examples/moodle.xml
PYTHONPATH=src python3 -m qbankguard scan examples/anki.tsv
PYTHONPATH=src python3 -m qbankguard diff examples/bank-v1.json examples/bank-v2.json
```

```
Scanned 13 questions, 6 findings.
  answer_conflict: 1
  exact_duplicate: 1
  image_duplicate: 1
  negation_flip: 1
  numeric_variant: 1
  shuffle_duplicate: 1

[CRITICAL] answer_conflict ids=q3,q4 similarity=1.000 -> review
  identical stem and option set, but correct option content differs
  answer_contents: ['carbon dioxide', 'oxygen']
...
Nothing was deleted. Review each finding before merging.
```

### Input formats

Format is detected by extension: **JSON**, **CSV**, **Anki TSV**
(`.tsv`/`.txt`), and **Moodle XML** (`.xml`, multichoice + truefalse,
category and general-feedback aware).

JSON list (or `{"questions": [...]}`):

```json
[{"id": "q1", "stem": "Which unit measures resistance?",
  "options": ["Volt", "Ohm", "Ampere", "Watt"], "answer": "B"}]
```

`answer` may be a letter (`"B"`), a 0-based index (`1`), or the correct
option's text (`"Ohm"`). Optional fields: `image_hash`, `category`,
`explanation`. Option prefixes like `"A. "` are stripped during
normalization.

CSV/TSV headers are matched through alias presets, so common spreadsheet
shapes work without renaming columns: stem (`stem`/`question`/`text`/
`prompt`/`front`, plus Chinese 題目/問題/題幹), options
(`option1..N`, `choice_a..`, bare `A`..`H`, 選項1..), answer
(`answer`/`correct`/`key`, 答案), explanation, category and image
columns likewise. Anki exports work with a header row, with
`#columns:` directives, headerless multiple-choice notes
(stem, options..., answer letter), or basic Front/Back notes; HTML in
fields is stripped. Synthetic examples for every format are in
`examples/`.

### Version diff

```bash
qbankguard diff bank-v1.json bank-v2.json --fail-on critical
```

Matches questions by id, then by shuffle-invariant canonical key (a
re-imported question with a new id still matches), then by stem.
Reports `answer_changed` (critical — correct-option *content* changed;
mere option reordering is not a change), `options_changed` (high when
the old correct content vanished from the options), `stem_changed`,
`question_removed`, and `question_added`, each with evidence.

### Reports and CI gate

```bash
qbankguard scan bank.json --format json --out report.json --fail-on critical
qbankguard scan bank.json --format html --out report.html --fail-on critical
# exit code 2 if any critical finding exists; 1 on load error; 0 clean
```

`--format html` writes a single self-contained file (inline CSS, no
external assets, no scripts) grouped by severity with evidence and
duplicate clusters — safe to attach to a PR or archive with a release.
A ready-to-copy GitHub Action that scans and diffs on every PR is in
[`docs/github-action.md`](https://github.com/lalawgwg99/qbankguard/blob/main/docs/github-action.md).

### Library use

```python
from qbankguard import Question, diff_banks, load_questions, scan_questions

report = scan_questions([
    Question(id="1", stem="Which unit measures resistance?",
             options=("Volt", "Ohm"), answer="B"),
    Question(id="2", stem="Which unit measures resistance?",
             options=("Ohm", "Volt"), answer="A"),  # shuffled copy
])
print(report.summary())   # {'shuffle_duplicate': 1, ...}
print(report.clusters())  # keeper recommendation per duplicate group
changes = diff_banks(load_questions("bank-v1.json"),
                     load_questions("bank-v2.json"))
```

## How it works

- **Canonical form**: normalized stem + sorted normalized option set.
  Shuffle copies collide; answer comparison uses correct-option *content*,
  never the letter.
- **Near duplicates**: word unigram/bigram shingles (character trigrams
  for CJK stems without word spacing), a rare-shingle inverted index
  with prefix-filter candidate generation and singleton-bucket pruning
  — no O(n²) pass — then **exact** Jaccard verification of every
  candidate. MinHash signatures are also exposed (`minhash_signature`)
  for LSH-style consumers.
- **Short-stem guard**: boilerplate stems ("which of the following is
  correct?") with the content in the options used to flood review.
  Short stems must now clear a length-aware threshold on combined
  stem+option similarity. On a synthetic CJK set that cut false
  positives 380 → 0 with true pairs still 5/5
  (`benchmarks/short_stem.py`); on a real 6,317-question bank
  near-duplicate review pairs fell 679 → 323 while answer conflicts
  (4) and negation flips (10) were unchanged.
- **Numeric variants**: numbers in the stem *and the options* are
  masked (singular/plural normalized, so "1 ampere" vs "2 amperes" is a
  variant); identical masked text with different numbers is a variant,
  not a duplicate. A boilerplate stem with unrelated options that
  merely contain different numbers is not misclassified.
- **Negation flips**: an expanded English + Chinese polarity-marker
  list is compared on near-duplicate pairs; short flipped stems that
  score below the near-duplicate bar are still admitted on option
  evidence. A flip is high-risk, never a merge candidate.
- **Images**: compare `image_hash` strings; helpers included for file
  SHA-256 and a zero-dependency perceptual average-hash for PPM/PGM.
  For JPEG/PNG, decode with your imaging library and pass the hash in.

## Benchmarks

Synthetic banks with 1% planted issues of each type
(`benchmarks/bench.py`, results in `benchmarks/RESULTS.txt`):

| Scale | Scan time | Planted issues found |
|---|---|---|
| 10,800 questions | 1.26 s | 100% of every type (100 each) |
| 108,000 questions | 20.7 s | 100% of every type (1,000 each) |

(Timings on a shared-CPU VM vary run to run; see
`benchmarks/RESULTS.txt`. Planted-issue recall was 100% in every run.)

Against brute-force O(n²) exact Jaccard on a 1,080-question bank:
**recall 1.000, precision 1.000** for pairs at Jaccard ≥ 0.70.

Validated read-only on a real 6,317-question certification bank
(aggregate counts only, v0.2): 432 exact-duplicate groups, 1
shuffle-duplicate group, **4 answer conflicts**, 10 negation flips, 8
numeric variants, 323 near-duplicate pairs for human review, grouped
into 530 duplicate clusters (largest 23 questions). The same bank
under v0.1 reported 679 near-duplicate pairs — the short-stem guard
halved the review queue without touching conflicts or flips.

## Limitations (honest)

- **Internal consistency only.** It proves your bank disagrees with
  itself; it does not check whether an answer is scientifically correct.
  That needs subject experts or AI blind-solving, which this engine
  deliberately does not do.
- **No semantic paraphrase detection.** A question rewritten in completely
  different words will not be flagged; there are no embeddings. This is
  the trade for determinism, zero dependencies, and exact scores.
- **Candidate generation is a heuristic.** Rare-shingle indexing measured
  100% recall against brute force on our synthetic bank, but a bank made
  entirely of boilerplate stems with no rare shingles can hide near
  duplicates (exact/shuffle/conflict detection is unaffected — it uses
  canonical hashing, not the index).
- **Short stems are still the noisy corner.** The guard trades some
  recall on genuinely-duplicated very short stems (whose options also
  differ) for a much smaller false-positive queue; tune `--threshold`
  or disable the guard in library use (`ScanConfig(short_stem_guard=
  False)`) if your bank is mostly short stems.
- **Negation markers are a finite list** (English + Chinese, expanded
  in v0.2). Unusual phrasings can slip through; a missed flip degrades
  to a near-duplicate finding, never to silent deletion.
- **Numeric variants** need the masked stem and masked option set to
  match; variants that also reword the stem or options land in
  near-duplicate review instead.
- **Diff matching** is id → canonical key → stem. A question whose id,
  stem and options all changed at once reads as one removal plus one
  addition, not an edit.
- **Importers** cover Moodle multichoice/truefalse XML, common Anki
  TSV note shapes, and CSV alias presets. Cloze deletions, matching
  questions, and media files are not imported (image *hashes* are
  compared when you provide them).
- **Image hashing** compares hashes you provide (plus PPM/PGM average
  hash); it does not decode JPEG/PNG or do OCR.

## License

MIT. The engine is free; hosted scanning, history comparison, and
enterprise deployment are where a paid layer would live — the core
judgments (shuffle equivalence, answer conflicts, variant
classification, version diff) are never paywalled.
