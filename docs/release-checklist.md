# Release checklist

- [ ] Re-check name availability on GitHub and PyPI on release day
- [ ] Full test suite green on Python 3.10-3.13 (CI) — 42 tests at v0.2.0
- [ ] `benchmarks/bench.py` and `benchmarks/short_stem.py` re-run;
      numbers in README match `benchmarks/RESULTS.txt`
- [ ] Privacy scan: no personal names, accounts, emails, keys, or real
      exam content anywhere in the repository (synthetic examples only)
- [ ] README limitations section still honest and current
- [ ] CHANGELOG entry finalized with release date (0.2.0)
- [ ] `pyproject.toml` version matches `qbankguard.__version__` (0.2.0)
- [ ] Smoke-test every importer example (JSON/CSV/Anki TSV/Moodle XML),
      scan + diff, text/JSON/HTML formats, `--fail-on` exit codes
- [ ] Tag version, build sdist/wheel, publish to PyPI
- [ ] GitHub release notes with the synthetic-bank demo output and the
      diff-gate example from `docs/github-action.md`
- [ ] 30-day validation clock starts at publication (see project notes)
