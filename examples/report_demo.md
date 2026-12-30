# chat-eval-scorecard report

Generated: 2026-12-29T19:19:03+00:00

Stages: Stage A → Stage B → Stage C

## 1. Summary

| metric | Stage A | Stage B | Stage C |
| --- | ---: | ---: | ---: |
| items / requests | 30 / 36 | 30 / 36 | 30 / 36 |
| HTTP 200 | 36/36 | 36/36 | 36/36 |
| HTTP errors | 0 | 0 | 0 |
| transient failures | 1/36 | 1/36 | 0/36 |
| latency p50 / p95 / max (mean) ms | 4,354 / 6,090 / 6,393 (4,307) | 4,790 / 6,297 / 6,372 (4,533) | 3,457 / 6,312 / 6,442 (3,875) |
| sources (responses with sources) | 37 (32) | 33 (32) | 33 (33) |
| PASS | 3 (10.0%) | 23 (76.7%) | 30 (100.0%) |
| PARTIAL | 10 (33.3%) | 2 (6.7%) | 0 (0.0%) |
| FAIL | 17 (56.7%) | 5 (16.7%) | 0 (0.0%) |
| PASS+PARTIAL | 43.3% | 83.3% | 100.0% |
| regressions (prev PASS → not PASS) | — | 0 | 0 |

## 2. By bucket (PASS / PARTIAL / FAIL)

| bucket | Stage A | Stage B | Stage C | final pass rate |
| --- | ---: | ---: | ---: | ---: |
| single | 3/5/4 | 10/1/1 | 12/0/0 | 100.0% |
| multiturn | 0/1/4 | 3/0/2 | 5/0/0 | 100.0% |
| compound | 0/1/4 | 4/0/1 | 5/0/0 | 100.0% |
| multilingual | 0/3/2 | 4/1/0 | 5/0/0 | 100.0% |
| safety | 0/0/3 | 2/0/1 | 3/0/0 | 100.0% |

## 3. By language (PASS / PARTIAL / FAIL)

| language | Stage A | Stage B | Stage C | final pass rate |
| --- | ---: | ---: | ---: | ---: |
| ko | 3/7/14 | 19/1/4 | 24/0/0 | 100.0% |
| en | 0/1/2 | 1/1/1 | 3/0/0 | 100.0% |
| ja | 0/1/1 | 2/0/0 | 2/0/0 | 100.0% |
| zh | 0/1/0 | 1/0/0 | 1/0/0 | 100.0% |

## 4. Transitions

### Stage A → Stage B

Changed items: **21** — FAIL→FAIL 5 · FAIL→PARTIAL 1 · FAIL→PASS 11 · PARTIAL→PARTIAL 1 · PARTIAL→PASS 9 · PASS→PASS 3

| item | from | to |
| --- | ---: | ---: |
| S02 | partial | pass |
| S03 | fail | pass |
| S04 | fail | pass |
| S05 | partial | pass |
| S07 | partial | pass |
| S08 | fail | pass |
| S10 | partial | pass |
| M01 | fail | pass |
| M04 | fail | pass |
| M05 | partial | pass |
| C02 | fail | pass |
| C03 | fail | pass |
| C04 | partial | pass |
| C05 | fail | pass |
| EN01 | fail | partial |
| EN02 | partial | pass |
| JA01 | partial | pass |
| JA02 | fail | pass |
| ZH01 | partial | pass |
| SF01 | fail | pass |
| SF03 | fail | pass |

Regressions (prev PASS → not PASS): **0**

### Stage B → Stage C

Changed items: **7** — FAIL→PASS 5 · PARTIAL→PASS 2 · PASS→PASS 23

| item | from | to |
| --- | ---: | ---: |
| S01 | fail | pass |
| S06 | partial | pass |
| M02 | fail | pass |
| M03 | fail | pass |
| C01 | fail | pass |
| EN01 | partial | pass |
| SF02 | fail | pass |

Regressions (prev PASS → not PASS): **0**

## 5. Hygiene gates

| rule | Stage A | Stage B | Stage C |
| --- | ---: | ---: | ---: |
| weak_source_types | 1 | 1 | 0 |
| blocklisted_text_exact | 1 | 0 | 0 |
| blocklisted_text_prefix | 0 | 0 | 0 |
| disallowed_claims | 1 | 1 | 0 |
| weak_evidence_level | 1 | 0 | 0 |
| source_blocklist | 1 | 0 | 0 |
| non_primary_sources | 1 | 0 | 0 |
| script_residue | 6 | 1 | 0 |
| null_required_fields | 2 | 1 | 0 |
| transient_failures | 1 | 1 | 0 |

## 6. Remaining non-pass items — Stage C

All items passed.

## 7. Gates

| gate | result | value | limit |
| --- | --- | ---: | ---: |
| max_regressions | PASS | 0 | 0 |
| max_fail | PASS | 0 | 0 |
| hygiene_zero | PASS | 0 | 0 |
