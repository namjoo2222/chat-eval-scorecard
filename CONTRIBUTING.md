# Contributing

Thanks for helping improve `chat-eval-scorecard`.

## Ground rules

- **Python 3.11+, standard library only** at runtime (`dependencies = []`). The YAML
  files are parsed by the bundled subset parser (`src/chat_eval_scorecard/_yaml.py`);
  keep new YAML inside the supported subset (block mappings/sequences, flow
  lists/maps, scalars, comments).
- Keep every verdict **deterministic**: no LLM calls in analysis, hygiene, safety or
  compare.
- Never commit real user data, API keys, private URLs, or scraped proprietary content.
  Use `https://example.com` in examples and environment variable *names* for secrets.
- Demo data must stay synthetic and domain-neutral.

## Development setup

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e . pytest
pytest -q
python -m compileall -q src tests scripts
```

Run the offline demo pipeline:

```bash
python scripts/simulate_demo_target.py --all   # regenerate synthetic stages (optional)
python scripts/make_demo_report.py             # regenerate examples/
```

## What to contribute

- **Adapters** (`src/chat_eval_scorecard/adapters/`): subclass `Adapter`, return
  `{status, headers, response, ms?}` with a normalized response, raise
  `AdapterNetworkError` for transport failures. Add a test with a local HTTP server or a
  scripted adapter.
- **Checks** (`src/chat_eval_scorecard/checks/`): expose `apply(check, ctx)` (and
  `evaluate_state(state, response)` if the check carries state across turns). Add the
  type to `CHECK_TYPES` in `checks/__init__.py` and to `schema/evalset.schema.json`.
- **Hygiene rule kinds** (`hygiene.py`): document them in `docs/hygiene-gates.md` and
  add fixtures to `tests/test_hygiene.py`.
- **Evalsets**: every evalset must validate against `schema/evalset.schema.json`. Run:

  ```python
  from chat_eval_scorecard.schema_validate import validate_file
  assert validate_file(evalset, "schema/evalset.schema.json") == []
  ```

- **Docs**: keep numbers consistent with `docs/case-study.md`; aggregate numbers only.

## Pull requests

- One topic per PR, with tests and docs updated together.
- `pytest -q` must be green and the demo pipeline in `.github/workflows/ci.yml` must pass.
- Describe *what moved*: which flags, which rules, which cases changed.

## License

By contributing you agree that code is licensed under MIT and documentation/demo data
under CC-BY-4.0 (see `LICENSE`).
