# Evals

Checks that a model calls the MCP tool with the right arguments. Only the first call is scored, and no database is needed.

```sh
EVAL_BASE_URL=http://localhost:13305/v1 EVAL_MODEL=<model> uv run -m evals.run
```

| Date | Model | Passed | Settings |
|---|---|---|---|
| 2026-12-31 | gemma-4-E4B-it-Q4_K_M | 1/3 | temperature 0, 15 runs |
| 2026-12-31 | Qwen3.6-35B-A3B-Q4_K_M | 2/3 | temperature 0, 10 runs |
