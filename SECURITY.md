# Security policy

## Reporting a vulnerability

Please report security issues privately through the repository's security advisory
feature rather than opening a public issue. Include a minimal reproduction and the
affected version.

## Handling response data

Run records contain the **full request and response** returned by the target
assistant. Before sharing a run file, an evalset or a report:

1. Remove or mask secrets (API keys, tokens, passwords) and personal data (names, phone
   numbers, addresses, account ids) from response text.
2. Check attachments and free-text fields; run records intentionally keep `raw`
   payloads when `adapter.include_raw: true` - set it to `false` for services whose raw
   payload includes internal metadata.
3. The demo files in this repository are synthetic and contain no real data.

## Secrets

- Never put API keys or passwords in config files, evalsets, rules files or tests.
- For HTTP targets, keep credentials in environment variables and inject them at run
  time; `openai_chat` reads the key from the environment variable named by
  `api_key_env`.
- The harness never sends data anywhere except the endpoint configured by the user.

## Scope

This repository is an evaluation harness. It does not provide medical, legal or
financial advice, and the numbers in the case study are not a safety certification of
any product.
