# Contributing

Thanks for helping keep question banks honest.

## Development

```bash
python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m qbankguard scan examples/synthetic-bank.json
python3 benchmarks/bench.py --quick
```

No third-party dependencies; please keep it that way. Python >= 3.10.

## Guidelines

- Every new detection type needs: a synthetic example, a unit test, and
  evidence fields a human reviewer can act on. Never auto-delete.
- Benchmark claims must be reproducible with `benchmarks/bench.py`.
- Examples and tests must use synthetic questions only -- never paste real
  exam content into this repository.
- Report false positives with a minimal synthetic pair that reproduces them.
