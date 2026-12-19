# GitHub Action: guard your question bank on every PR

Copy this workflow into your question-bank repository as
`.github/workflows/qbankguard.yml`. It scans the bank on every pull
request, uploads a single-file HTML report as an artifact, diffs the
bank against the base branch, and **blocks the merge if an answer key
changed or a critical conflict appeared**.

```yaml
name: qbankguard

on:
  pull_request:
    paths:
      - "bank/**"          # adjust to where your bank lives

jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0   # need the base branch for the diff

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install qbankguard
        run: pip install qbankguard

      # 1. Integrity scan of the new bank; critical findings fail the job.
      - name: Scan question bank
        run: |
          qbankguard scan bank/questions.json \
            --format html --out qbankguard-report.html \
            --fail-on critical

      # 2. Version diff vs the base branch; a silently changed answer
      #    key (answer_changed, critical) fails the job even if the new
      #    bank is internally consistent.
      - name: Diff against base branch
        run: |
          git show "origin/${{ github.base_ref }}:bank/questions.json" \
            > /tmp/bank-old.json
          qbankguard diff /tmp/bank-old.json bank/questions.json \
            --format html --out qbankguard-diff.html \
            --fail-on critical

      - name: Upload reports
        if: always()
        uses: actions/upload-artifact@v4
        with:
          name: qbankguard-reports
          path: |
            qbankguard-report.html
            qbankguard-diff.html
```

Notes:

- Input may be JSON, CSV, Anki TSV, or Moodle XML — point the commands
  at your file; the format is detected by extension.
- `--fail-on high` also blocks on negation flips and near-duplicates
  whose answers disagree. `--fail-on medium` blocks on any duplicate.
- The HTML reports are single self-contained files (no external
  assets), safe to attach to a PR or archive with a release.
- Exit codes: `0` clean, `1` load error, `2` gate tripped.
