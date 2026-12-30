# Adapter contract

An adapter turns a canonical request into a call to the assistant under test and returns
a **normalized response**. Everything else in the harness (analysis, hygiene, safety,
compare) works only on normalized data.

## Canonical request

The runner builds a small JSON object per turn:

```json
{ "text": "<user text>", "lang": "ko", "limit": 10 }
{ "text": "<turn text>", "lang": "ko", "limit": 9, "input_source": "chat",
  "previous": "<joined previous turn texts>", "previous_items": [ {"name": "...", "category": "...", "price": 1234} ] }
```

`previous` / `previous_items` are only added from the second turn of a multi-turn item.

## Mapping to the wire (`request_map`)

Rename or drop keys with `request_map` (canonical key -> wire key). A canonical key with
no mapping is omitted.

```yaml
request_map:
  text: text
  lang: lang
  limit: limit
  previous: previous
  previous_items: previous_items
  input_source: input_source
```

## Normalized response

```jsonc
{
  "answer": { "text": "…", "via": "llm|rule|consult|fallback" },
  "products": [
    { "id": "…", "name": "…", "brand": "…", "category": "…", "price": 12345, "volume": "50ml" }
  ],
  "sources": [
    { "title": "…", "publisher": "…", "kind": "primary|review|…", "summary": "…" }
  ],
  "retrievalMode": "hybrid_rrf|consult|clarify|fallback|…",
  "missingNotes": ["…"],
  "raw": { }            // optional, original payload
}
```

`answer.text` and `products` are required (`schema/response.schema.json`); missing lists
default to `[]`.

## Mapping the response (`response_map`, `product_map`, `source_map`)

Dotted paths (with optional `[index]`) extract fields from the raw JSON.

```yaml
adapter:
  type: http_json
  endpoint: https://example.com/api/chat
  include_raw: true

response_map:
  answer_text: answer.text
  answer_via: answer.via
  products: products
  sources: studies
  retrieval_mode: retrievalMode
  missing_notes: missingNotes

product_map:
  id: id
  name: name
  brand: brand
  category: category
  price: priceKrw
  volume: volume

source_map:
  title: title
  publisher: journal
  kind: kind
  summary: summary
```

Numeric strings such as `"12,000"` are converted for `price`. Keep API keys out of config
files: `openai_chat` reads its key from the environment variable named by `api_key_env`,
and `http_json` accepts extra headers via the `request.headers` config if you need a
placeholder that is filled from your own environment.

## Adapters

### `http_json`

POSTs the mapped request as JSON to `endpoint` and normalizes the response. HTTP errors
are returned as results (`status` = HTTP code) so the runner can apply the retry policy;
network errors raise `AdapterNetworkError`.

### `replay`

Serves recorded responses from one or more run JSONL files, indexed by
`(itemId, step)`. `status`, `response`, `responseHeaders` and the recorded `ms` are
returned, so offline runs keep their latency statistics.

```yaml
adapter:
  type: replay
  run: examples/demo_run.jsonl
  safety_run: examples/demo_safety_run.jsonl
```

### `openai_chat` (reference)

A minimal adapter for any `/v1/chat/completions` style endpoint: sends the user text
(with `previous` prepended when present) and maps `choices[0].message.content` to
`answer.text` with `via: "llm"` and no products. Useful as a starting point for
free-text assistants; add a normalizer if your service returns products or sources.

## Run record

One JSONL line per request (`schema/run-record.schema.json`):

```jsonc
{
  "ts": "2026-01-01T00:00:00+00:00",
  "itemId": "S01",
  "step": 1,
  "route": "http_json",
  "language": "ko",
  "bucket": "single",
  "request": { "text": "…", "lang": "ko", "limit": 10 },
  "requestHeaders": { },
  "status": 200,
  "ms": 1200,
  "attempts": 1,
  "error": null,
  "responseHeaders": { },
  "response": { "answer": { "text": "…", "via": "llm" }, "products": [ ] }
}
```

## Retry and pacing configuration

```yaml
concurrency: 2
pace_seconds: 3.2
retry:
  rate_limit:   { max_attempts: 4, delay_seconds: 25 }
  server_error: { max_attempts: 3, delay_seconds: 8 }
  network:      { max_attempts: 3, delay_seconds: 6 }
```

A record is considered **done** for resume when `status == 200` and `response` is an
object; completed `(itemId, step)` pairs are skipped on the next run and multi-turn carry
state is rebuilt from those records.
