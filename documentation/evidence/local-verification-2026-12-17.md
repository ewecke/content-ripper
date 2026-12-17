# Local verification — December 17, 2026

Checks run after consolidating the application to one LLM stage and adding the required failure cases. The checks below use local fixtures and do not call Google or OpenAI APIs; the separate model benchmark attempt is documented in model-benchmark-attempt.md.

| Check | Result |
|---|---|
| ./.venv/bin/pytest -q | 115 passed; 1 warning about optional PySocks support in urllib3. |
| ./.venv/bin/ruff check backend tests | Passed. |
| ./.venv/bin/black --check backend tests | Passed; 45 files required no formatting changes. |
| cd frontend && npm run build | Passed; TypeScript checks and Vite production build completed. |
| ./.venv/bin/python -m backend.generator --fixture --run-id delivery-check-final-20261217 | Generated and validated 9 fixture pack files. |
| ./.venv/bin/python -m eval.run_eval --output eval/results.json | Passed; three 20-page fixtures recorded 100% crawl coverage and broken-link recall; robots/rate-limit checks passed. |

The offline evaluation makes no model calls. Full-run LLM classification/evidence metrics and the three-reviewer score remain not_evaluated in eval/results.json.

