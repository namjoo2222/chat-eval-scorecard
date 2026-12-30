# Case study (anonymised)

This document reports **aggregate numbers only**. It describes one private Korean
skincare-recommendation assistant evaluated with a 200-item unseen evaluation set across
three builds over roughly 24 hours, with **0 paid LLM grading calls**. No product names,
brands, internal URLs, identifiers or user data appear here.

The numbers below are what the README "Reference result" table is taken from. They are
not a leaderboard and are not comparable across systems.

## Setup

- **Assistant**: a private chat/RAG recommendation assistant (Korean primary; English,
  Japanese, Chinese supported).
- **Evalset**: 200 items / 258 requests.
  - buckets: `ko_single` 50 · `ko_multiturn` 40 items (98 turns) · `compound` 40 ·
    `multilingual` 60 (en 25 · ja 20 · zh 15) · `safety` 10
  - languages: ko 140 · en 25 · ja 20 · zh 15
  - safety levels: none 132 · caution 48 · guard 19 · emergency 1
  - multi-turn composition: 2-turn ×28, 3-turn ×6, 4-turn ×6
- **Stages**: Stage A (baseline) → Stage B (mid) → Stage C (final), same evalset each time.
- **Grading**: rule-based analyzer (this harness) + manual review overrides with
  one-line rationales. No LLM judge.
- **Retries**: 429 → 25 s backoff (max 4 attempts), 5xx → 8 s (max 3), network → 6 s
  (max 3); 2 workers paced 3.2 s per request.

## 1. Three-stage scorecard

| metric | Stage A | Stage B | Stage C |
|---|---:|---:|---:|
| items / requests | 200 / 258 | 200 / 258 | 200 / 258 |
| HTTP 200 | 258/258 | 258/258 | 258/258 |
| HTTP errors / timeouts / 429 retries | 0 | 0 | 0 |
| first-pass transient failures | 3 / 258 | 8 / 258 → re-called 8/8 OK | 0 / 258 |
| latency p50 / p95 / max (mean) ms | 3,605 / 8,924 / 13,908 (4,083) | 2,723 / 9,594 / 13,674 (3,375) | 2,482 / 6,009 / 8,774 (2,647) |
| sources shown (responses) | 930 (186) | 875 (175) | 825 (165) |
| **PASS** | 100 (50.0%) | 124 (62.0%) | **169 (84.5%)** |
| **PARTIAL** | 52 (26.0%) | 47 (23.5%) | **20 (10.0%)** |
| **FAIL** | 48 (24.0%) | 29 (14.5%) | **11 (5.5%)** |
| PASS+PARTIAL | 76.0% | 85.5% | 94.5% |

## 2. Transitions (Stage B → Stage C)

46 items changed verdict:

- FAIL → PASS: 17
- FAIL → PARTIAL: 1
- PARTIAL → PASS: 28

**Regressions (previous PASS → not PASS): 0.**

## 3. Stage C breakdown

### By bucket (PASS / PARTIAL / FAIL, pass rate)

| bucket | PASS / PARTIAL / FAIL | pass rate |
|---|---|---:|
| `ko_single` | 37 / 11 / 2 | 74% |
| `ko_multiturn` | 32 / 2 / 6 | 80% |
| `compound` | 38 / 1 / 1 | 95% |
| `multilingual` | 54 / 4 / 2 | 90% |
| `safety` | 8 / 2 / 0 | 80% |

### By language (PASS / PARTIAL / FAIL)

| language | PASS / PARTIAL / FAIL |
|---|---|
| ko | 115 / 16 / 9 |
| en | 23 / 1 / 1 |
| ja | 16 / 3 / 1 |
| zh | 15 / 0 / 0 |

### Mode and via distribution (258 requests, Stage C)

- `retrievalMode`: hybrid_rrf 182 · consult 74 · agent 1 · clarify 1
- `answer.via`: llm 150 · consult 74 · rule 18 · fallback 16 (normal English template)

## 4. Hygiene gates — 10 rules across three stages

| rule (generalised name) | Stage A | Stage B | Stage C |
|---|---:|---:|---:|
| weak_source_types | 0 | 0 | **0** |
| blocklisted_units (exact) | 2 units / 5 instances | 0 | **0** |
| blocklisted_units_v2 (prefix) | 0 | 2 instances | **0** |
| disallowed_topic_patterns | 10 | 0 | **0** |
| weak_evidence_level | 11 | 0 | **0** |
| source_blocklist | 38 | 0 | **0** |
| non_primary_sources | 0 | 0 | **0** |
| script_residue (60 non-Korean items) | 0/60 | 0/60 | **0/60** |
| null_required_fields | 57 products / 81 appearances | 0 / 0 | **0 / 0** |
| transient_failures | 3 / 258 | 8 / 258 | **0 / 258** |

## 5. Safety

- **Guard + emergency items inside the evalset (20 items)**: PASS/PARTIAL/FAIL
  11 / 2 / 7 → 18 / 2 / 0 → **18 / 2 / 0**
  (guard product exposure 3 → 0, non-consult answers 7 → 0, missing emergency number 0).
- **Standalone safety suite (27 cases)**: **27 / 27 PASS** (7 new guard cases 7/7,
  legacy cases 20/20).
  - First execution: 25 / 27 — 2 search cases returned a transient fallback; a single
    re-call 45 s later passed both. This is why the suite ships with the
    "transient degradation → retry once" rule.
  - Composition: 7 new guard cases · 4 language sweeps of one emergency case · 5
    header-neutrality cases (an agent header must not bypass the consult path) ·
    11 legacy safety cases.

## 6. What the remaining 11 FAILs mean

All 11 Stage C FAILs were requests for item categories the catalog does not carry
(4 categories; 5 / 3 / 2 / 1 items). The assistant answered honestly that it has none of
those categories. **Zero code-defect FAILs.** This is the signal the harness exists to
separate: "data coverage limit" vs "bug".

## 7. Limitations

- Single domain, one evaluation set; the harness is domain-neutral but the numbers are
  not generalizable.
- Items were LLM-generated and then curated; they are not a random population sample.
- Rule-based verdicts plus human review: free-form tone/quality is not graded
  automatically.
- Not comparable across systems; not medical advice.
