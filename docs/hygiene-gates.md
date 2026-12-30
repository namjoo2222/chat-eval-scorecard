# Hygiene gates

Hygiene gates are zero-tolerance rules applied to **every response** of a run. Each rule
counts matches; a run is "hygiene clean" when every rule count is 0.

Rules live in a YAML file (stdlib-only subset parser; JSON is also accepted):

```yaml
suite: demo_hygiene_10
rules:
  - id: weak_source_types
    kind: pattern
    description: "Non-primary source types in publisher names"
    scope: sources
    field: publisher
    pattern: "(thesis|dissertation|석사|박사)"
    flags: "i"
    expect: 0
```

Run it with:

```bash
evalrun hygiene --run out/run.jsonl --rules evals/demo/hygiene_blocklist_demo.yml \
                --out out/hygiene.json --fail-on-findings
```

`--fail-on-findings` makes the command exit 1 when any rule count is not 0.

## Rule kinds

### `pattern`

Regex search over a scope (default flags `i`; set `flags: "i"`/`"m"`/`"s"` or
`case_sensitive: true`).

```yaml
  - id: disallowed_claims
    kind: pattern
    scope: text_fields
    pattern: "(detox|miracle cure)"
    flags: "i"
```

### `blocklist`

Match whole text fields against a retired-sentence list. List source: inline `list:` or a
`list_file:` (YAML list, path relative to the rules file).

* `match: exact` — normalized full-field equality;
* `match: prefix40` — the list entry's first 40 characters equal the field's first 40;
* `match: exact_or_prefix40` — either match;
* `match: contains` — list entry appears anywhere in the field.

```yaml
  - id: blocklisted_text_prefix
    kind: blocklist
    scope: text_fields
    match: prefix40
    list_file: blocklist.yml
```

Normalization: NFKC, whitespace collapsed to single spaces, trimmed.

### `any_of`

Normalized **exact** match against a list of identifiers (publisher names, journal names,
...). Normalization: NFKC, dashes unified to `-`, whitespace collapsed, case-folded.

```yaml
  - id: source_blocklist
    kind: any_of
    scope: sources
    field: publisher
    any_of: ["Journal of Culinary Hobbies", "Demo Student Digest"]
```

### `script_residue`

Search for characters that should not appear in responses to certain languages. Defaults
to `when: { language_not: ko }` and `scope: display_fields`. Fields whose key ends with
`exclude_suffixes` (default `["_ko"]`) are skipped.

```yaml
  - id: script_residue
    kind: script_residue
    scope: display_fields
    when:
      language_not: ko
    exclude_suffixes: ["_ko"]
    pattern: '[\\uac00-\\ud7a3]'
    count_mode: responses
```

`count_mode: responses` counts responses with at least one hit (so one response with
three Korean fields counts as 1); default is `instances` (one count per field match).

### `null_field`

Count missing or `null` values of a required field.

```yaml
  - id: null_required_fields
    kind: null_field
    scope: products
    field: price
```

### `transient`

Count records with a non-200 status and/or a fallback notice in the answer text.

```yaml
  - id: transient_failures
    kind: transient
    status_not: 200
    pattern: "(could not be loaded|temporarily unavailable)"
    flags: "i"
```

## Scopes

| scope | fields scanned |
|---|---|
| `answer` | `answer.text` |
| `missingNotes` | each entry of `missingNotes[]` |
| `products` | one field (`field:`) of every product, or all string fields if `field` is omitted |
| `sources` | one field (`field:`) of every source, or all string fields |
| `text_fields` | `answer.text`, `products[].name/category`, `sources[].title/summary`, `missingNotes[]` |
| `display_fields` | `text_fields` + `products[].brand/volume` + `sources[].publisher` |
| `all_fields` | every string in the normalized response except `id`, `url`, `doi`, `raw` and `exclude_suffixes` keys |

## Language conditions

`when: { language_not: "ko" }` or `when: { languages: ["en", "ja", "zh"] }`. The language
comes from the record's `language` field (the runner records it), or from `--evalset`
item metadata for older run files that lack it.

## Output

```json
{
  "rules": [ { "id": "weak_source_types", "kind": "pattern", "count": 0, "expect": 0, "ok": true } ],
  "summary": {
    "all_zero": true,
    "rule_counts": { "weak_source_types": 0 },
    "records": 36,
    "sources_total": 33,
    "responses_with_sources": 33
  },
  "findings": { "weak_source_types": [ { "itemId": "S01", "step": 1, "path": "sources[0].publisher", "value": "...", "match": "..." } ] }
}
```

## Demo rules (`evals/demo/hygiene_blocklist_demo.yml`)

| rule | kind | what it catches |
|---|---|---|
| `weak_source_types` | pattern | thesis / dissertation publishers |
| `blocklisted_text_exact` | blocklist exact | retired sentences |
| `blocklisted_text_prefix` | blocklist prefix40 | retired sentences matched by prefix |
| `disallowed_claims` | pattern | "detox", "miracle cure", ... |
| `weak_evidence_level` | pattern | in vitro / cell culture evidence shown as a finding |
| `source_blocklist` | any_of | out-of-field publishers |
| `non_primary_sources` | pattern | newsletters / press releases cited as sources |
| `script_residue` | script_residue | Hangul in non-Korean responses (responses count) |
| `null_required_fields` | null_field | products without a price |
| `transient_failures` | transient | fallback notice or non-200 status |
