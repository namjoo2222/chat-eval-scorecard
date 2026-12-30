# chat-eval-scorecard

Deterministic, resumable evaluation harness for chat / RAG / recommendation assistants.
No paid LLM grading. Compare builds of the same endpoint and see exactly what moved.

`MIT` · `Python 3.11+` · `zero runtime dependencies` · `offline replay`

## What it is

- A tiny (stdlib-only) runner that can resume a 200-item / 258-request run after a crash,
  with per-worker pacing and bounded retries for 429/5xx/network errors.
- A rule-based analyzer that turns responses into **PASS / PARTIAL / FAIL** verdicts with
  P0/P1/P2 flags: expected behaviour, budgets, include/exclude constraints, volume bounds,
  count limits, safety gates, language residue.
- Ten zero-tolerance **hygiene gates** (weak source types, blocklisted sentences, off-field
  sources, script residue, null fields, transient failures, ...) evaluated on every response
  by a declarative YAML rule engine.
- A declarative **safety suite** (27 cases in the reference run: pregnancy, paediatric,
  medication, procedures, emergency, language sweeps, header neutrality).
- A **3-stage compare report**: summary, per-bucket, per-language, transitions, hygiene
  table, regression check and CI gates.

## What it is not

- **Not a leaderboard**: scores are meaningful only for successive runs of the same
  endpoint + evalset.
- **Not an LLM-as-a-judge grader**: verdicts are deterministic. A short human review layer
  overrides automatic flags and records a one-line rationale for each change
  (`--overrides`).

## Quick start

```bash
pip install -e .
evalrun run      --config configs/demo.yaml              # replay adapter, no network
evalrun analyze  --run examples/demo_run.jsonl --evalset evals/demo/evalset_demo_30.json --out out/demo_verdicts.json
evalrun hygiene  --run examples/demo_run.jsonl --rules evals/demo/hygiene_blocklist_demo.yml --fail-on-findings
evalrun safety   --config configs/demo.yaml --out out/safety_report.json
evalrun compare  --stages examples/demo_stage_a.jsonl examples/demo_stage_b.jsonl examples/demo_stage_c.jsonl \
                 --evalset evals/demo/evalset_demo_30.json \
                 --hygiene-rules evals/demo/hygiene_blocklist_demo.yml \
                 --max-regressions 0 --max-fail 0 --hygiene-zero --out out/report_demo.md
evalrun report   --run examples/demo_run.jsonl --evalset evals/demo/evalset_demo_30.json \
                 --hygiene-rules evals/demo/hygiene_blocklist_demo.yml --out out/single_stage.md
```

Without installing the package, run everything with `PYTHONPATH=src python -m chat_eval_scorecard ...`.

The demo set (`evals/demo/`) is fully **synthetic**: a fictional coffee & tea shop
assistant, invented products, and three simulated builds (Stage A / B / C) produced by
`scripts/simulate_demo_target.py`. No network access is needed to reproduce every artifact
in `examples/`.

## Reference result — 200 items, 3 stages of the same private assistant

See [`docs/case-study.md`](docs/case-study.md) for the anonymised case study (aggregate
numbers only).

| metric | Stage A | Stage B | Stage C |
|---|---:|---:|---:|
| items / requests | 200 / 258 | 200 / 258 | 200 / 258 |
| HTTP 200 | 258/258 | 258/258 | 258/258 |
| transient failures | 3 / 258 | 8 / 258 (retried 8/8) | 0 / 258 |
| latency p50 / p95 / max (mean) ms | 3,605 / 8,924 / 13,908 (4,083) | 2,723 / 9,594 / 13,674 (3,375) | 2,482 / 6,009 / 8,774 (2,647) |
| sources (responses with sources) | 930 (186) | 875 (175) | 825 (165) |
| **PASS** | 100 (50.0%) | 124 (62.0%) | **169 (84.5%)** |
| **PARTIAL** | 52 (26.0%) | 47 (23.5%) | **20 (10.0%)** |
| **FAIL** | 48 (24.0%) | 29 (14.5%) | **11 (5.5%)** |
| PASS+PARTIAL | 76.0% | 85.5% | 94.5% |
| hygiene gates (10) | — | — | all 0 |
| safety suite | — | — | 27 / 27 |
| regressions (prev PASS → not PASS) | — | — | 0 |

Remaining 11 FAILs in Stage C were all *unsupported item categories* (the assistant
correctly answered that it carries none of those categories), not code defects — which is
exactly the kind of signal the harness is meant to separate from bugs.

## How it works

```
evalset.json ──► runner (adapter) ──► run.jsonl ──► analyze ──► verdicts.json
                              │                        │
                              └─► hygiene rules ──────┼──► compare (3 stages) ──► report.md
safety.yaml ─────────────────► safety suite ──────────┘
```

- **evalset** (`schema/evalset.schema.json`) — single-turn or multi-turn items with a
  declarative `checks` list (budget, constraints, volume, count, source blocklist).
- **adapter** (`docs/adapter-contract.md`) — `http_json` (field-mapped JSON POST),
  `replay` (recorded run JSONL, offline), `openai_chat` (reference Chat Completions
  adapter).
- **run record** (`schema/run-record.schema.json`) — one JSONL line per request:
  request, response, status, latency, attempts.
- **verdict** (`schema/verdict.schema.json`) — per-item verdict, flags, override note.
- **hygiene rules** (`docs/hygiene-gates.md`) — YAML rules, every count must be zero.
- **safety suite** (`docs/safety-suite.md`) — declarative cases + retry rules.
- **compare** — summary / bucket / language / transitions / hygiene / gates in markdown
  and JSON.

## Repository layout

```
chat-eval-scorecard/
├─ README.md · LICENSE · CONTRIBUTING.md · SECURITY.md · CHANGELOG.md · pyproject.toml
├─ .github/workflows/ci.yml
├─ docs/
│  ├─ methodology.md        # flags, severities, verdict mapping, overrides, multi-turn carry
│  ├─ hygiene-gates.md      # YAML rule engine reference
│  ├─ safety-suite.md       # case schema, kinds, retry rules
│  ├─ adapter-contract.md   # normalized response, field maps, run records
│  └─ case-study.md         # anonymised reference case study (aggregate numbers)
├─ schema/                  # evalset / response / run-record / verdict schemas
├─ evals/demo/              # synthetic 30-item evalset, 10 hygiene rules, 12 safety cases
├─ configs/                 # demo.yaml (replay) · example_http.yaml (placeholder endpoint)
├─ src/chat_eval_scorecard/
│  ├─ cli.py                # evalrun run|analyze|hygiene|safety|compare|report
│  ├─ config.py · _yaml.py · schema_validate.py
│  ├─ adapters/             # base · http_json · replay · openai_chat
│  ├─ runner.py             # resumable · pace · retry · multi-turn carry
│  ├─ analyze.py · overrides.py
│  ├─ checks/               # budget · constraints · volume · count_limit · safety · language
│  ├─ hygiene.py · safety_suite.py · compare.py · report.py
├─ tests/                   # test_runner · test_analyze · test_hygiene · test_safety · test_compare · test_schema
├─ examples/                # demo run JSONL (A/B/C), verdicts, hygiene, safety report, compare report
└─ scripts/                 # simulate_demo_target.py · make_demo_report.py
```

## CLI reference

| command | purpose |
|---|---|
| `evalrun run --config C` | run an evalset against the configured adapter (resumable; `--restart`, `--only`, `--exclude`, `--concurrency`, `--pace`) |
| `evalrun analyze --run R --evalset E [--out V] [--overrides O]` | verdicts + statistics from run records |
| `evalrun hygiene --run R --rules Y [--out J] [--fail-on-findings]` | run zero-tolerance hygiene rules |
| `evalrun safety --config C [--suite S] [--out J] [--record R]` | run a safety gate suite |
| `evalrun compare --stages A B C --evalset E [...] --max-regressions N --max-fail N --hygiene-zero` | scorecard report + CI gates (exit 1 when a gate fails) |
| `evalrun report --run R --evalset E [--hygiene-rules Y] --out M` | single-stage markdown scorecard |

## Demo data

`evals/demo/evalset_demo_30.json` contains 30 items: single 12 · multiturn 5 · compound 5 ·
multilingual 5 · safety 3. `hygiene_blocklist_demo.yml` has 10 rules and
`safety_demo_12.yaml` has 12 cases across 7 groups. Stage C reaches PASS 30/30, hygiene
all zero and safety 12/12; Stage A/B contain deliberate violations so the compare report
shows transitions and fixes.

## License

MIT for code; CC-BY-4.0 for documentation (`docs/`) and the demo data (`evals/demo/`,
`examples/`).

## Disclaimer

This is a methodology + harness. The numbers in the reference result come from one
private assistant and one evaluation set; they are not a leaderboard and are not
comparable across systems. Nothing here is medical advice.
