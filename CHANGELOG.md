# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to
[Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-30

### Added

- `evalrun` CLI with six commands: `run`, `analyze`, `hygiene`, `safety`, `compare`,
  `report`.
- Resumable runner with per-worker pacing, bounded 429/5xx/network retries and
  multi-turn `previous` / `previous_items` carry.
- Adapters: `http_json` (field-mapped JSON POST), `replay` (offline recorded runs),
  `openai_chat` (reference Chat Completions adapter).
- Rule-based analyzer with declarative checks: `budget_max`, `budget_range`, `count_max`,
  `field_must_contain`, `field_must_not_contain`, `volume_min`, `volume_max`,
  `source_blocklist`; P0/P1/P2 flags mapped to PASS / PARTIAL / FAIL; cumulative
  multi-turn state; human review overrides.
- Declarative hygiene rule engine (pattern, blocklist, any_of, script_residue,
  null_field, transient) with 10-rule demo file.
- Declarative safety suite (consult / search / emergency / header-neutral) with 429
  backoff and one-shot transient degradation retry; 12-case demo suite.
- Three-stage compare report (markdown + JSON): summary, per-bucket, per-language,
  transitions, regressions, hygiene table, remaining patterns, CI gates
  (`--max-regressions`, `--max-fail`, `--hygiene-zero`).
- Four JSON Schemas (draft 2020-12) with a tiny stdlib validator.
- Synthetic, domain-neutral demo evalset (30 items: single 12 · multiturn 5 · compound 5 ·
  multilingual 5 · safety 3), example run records for three stages, verdicts, safety
  report and compare report.
- Documentation: methodology, hygiene gates, safety suite, adapter contract, anonymised
  case study.
- CI: pytest (3.11, 3.12), `compileall`, offline demo pipeline.
