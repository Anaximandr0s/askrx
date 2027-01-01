# Contributing to AskRx

Thanks for helping improve AskRx. Keep changes focused, tested, and easy to review.

## Development setup

Requirements: Docker with Compose v2, `uv`, and `pre-commit`.

```sh
cp .env.example .env
# Set GROQ_API_KEY in .env; Langfuse keys are optional.
uv tool install pre-commit
pre-commit install
docker compose up --build -d
docker compose --profile tools run --rm seed
```

Open the app at <http://localhost:8501>. The API is at <http://localhost:8000>.

## Tests and checks

Run the test suite in the backend container so the host Python environment can stay clean:

```sh
docker compose run --rm --no-deps -v "$PWD:/app" backend python -m pytest -q
```

Run every configured pre-commit hook:

```sh
pre-commit run --all-files
```

Ruff configuration lives in `ruff.toml`. Do not disable lint rules just to bypass a failure; fix the cause or explain the exception in review.

Media captured via Playwright MCP; architecture re-render: `npx -y @mermaid-js/mermaid-cli -i docs/architecture.mmd -o docs/architecture.svg` (Chromium no-sandbox on Linux).

## Commit and branch conventions

Use Conventional Commits:

- `feat(scope): ...` for a new capability
- `fix(scope): ...` for a behaviour fix
- `refactor(scope): ...` for a behaviour-preserving change
- `test(scope): ...`, `docs(scope): ...`, `ci(scope): ...`, `build(scope): ...`, `chore(scope): ...`, `perf(scope): ...`

Use the imperative mood, lowercase subject, and no final period. Keep each commit to one logical change. Branch names use `type/short-description`, for example `feat/query-timeout-guard`.

## Pull requests

- Explain the problem and the chosen approach.
- Include the commands you ran and their results.
- Keep the deterministic seed, API compatibility, and existing tests intact.
- Update docs or tests when behaviour changes.
- Never commit `.env`, credentials, real patient data, raw screen recordings, or `docs/demo/*.mp4`.

## Database data

All seed data is synthetic. Changes to `scripts/seed_database.py` must remain deterministic for the configured reference date and must keep the seed safe to re-run.
