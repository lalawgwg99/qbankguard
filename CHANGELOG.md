# Changelog

## 0.2.0 (unreleased)

- **Version diff** (`qbankguard diff old new`, `diff_banks`): matches by
  id, then shuffle-invariant canonical key, then stem. Reports
  `answer_changed` (critical, by correct-option content — option
  reordering is not a change), `options_changed` (high when the old
  correct content vanished), `stem_changed`, `question_removed`,
  `question_added`. Same `--format`/`--fail-on` CI gate as scan.
- **Duplicate clusters**: union-find over duplicate findings; each
  cluster recommends a keeper (most complete copy: explanation, figure,
  resolvable answer, options, stem, category) with reasons and merge
  candidates. Conflict clusters are `review`, never `merge`; numeric
  variants and negation flips are never clustered.
- **Importers**: Moodle XML (multichoice/truefalse, category and
  general feedback), Anki TSV (header/`#columns:`/headerless
  multiple-choice/Front-Back, HTML stripped), CSV field-alias presets
  (English + Chinese headers). Synthetic example per format.
- **Reports**: `--format html` single self-contained file (inline CSS,
  severity-grouped, evidence + clusters, no external assets) for both
  scan and diff; JSON reports now include clusters.
- **Short-stem guard**: length-aware threshold plus option-set
  similarity for short stems. Synthetic CJK boilerplate set: false
  positives 380 → 0, true pairs 5/5 (`benchmarks/short_stem.py`); real
  6,317-question bank near-duplicate review pairs 679 → 323, conflicts
  and flips unchanged. Opt out with `ScanConfig(short_stem_guard=False)`.
- **Negation markers** expanded (English + Chinese); short flipped
  stems below the near-duplicate bar are admitted on option evidence.
- **Numeric variants** now cover option numbers too, with
  singular/plural normalization ("1 ampere" vs "2 amperes"); a
  boilerplate stem with unrelated numbered options is no longer
  misclassified as a variant.
- **Performance**: one-pass precompute, prefix-filter candidate
  generation with a global (freq, hash) order, singleton-bucket
  pruning, ASCII normalization fast paths. 108,000-question synthetic
  bank: 27.8s → 20.7s recorded (shared-CPU variance noted in
  `benchmarks/RESULTS.txt`), planted-issue recall still 100%,
  brute-force recall/precision still 1.000/1.000.
- **GitHub Action example** (`docs/github-action.md`): scan + diff on
  every PR, HTML report artifacts, critical findings block the merge.
- 42 tests (15 original + 27 new), zero runtime dependencies,
  Python >= 3.10.

## 0.1.0 (unreleased)

- Initial engine: exact duplicates, shuffle duplicates (option-order
  invariant canonical form), answer conflicts judged by correct-option
  content rather than letter, near duplicates via rare-shingle inverted
  index with exact Jaccard verification, numeric-variant classification,
  negation-flip high-risk flagging, image-hash duplicates.
- CLI: `qbankguard scan bank.json|bank.csv` with text/JSON reports and a
  `--fail-on` CI gate. Nothing is ever auto-deleted; every finding carries
  similarity, evidence, severity, and a recommended action.
- Zero runtime dependencies, Python >= 3.10.
