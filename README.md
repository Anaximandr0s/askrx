<p align="center">
  <img src="docs/brand/social-preview.png" alt="AskRx social preview" width="100%">
</p>

# AskRx

**Human-in-the-loop, governed Text-to-SQL analytics for a 15-branch pharmacy network.**

[![CI](https://github.com/Anaximandr0s/askrx/actions/workflows/ci.yml/badge.svg)](https://github.com/Anaximandr0s/askrx/actions/workflows/ci.yml)
[![CodeQL](https://github.com/Anaximandr0s/askrx/actions/workflows/codeql.yml/badge.svg)](https://github.com/Anaximandr0s/askrx/actions/workflows/codeql.yml)
[![Release](https://github.com/Anaximandr0s/askrx/actions/workflows/release.yml/badge.svg)](https://github.com/Anaximandr0s/askrx/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python 3.11](https://img.shields.io/badge/Python-3.11-green)
![Docker Compose](https://img.shields.io/badge/Docker-Compose-green)

Made by [Mohamed Doukkani](https://github.com/anaximandr0s) & [Ismail El Main](https://github.com/ismail703) with ❤️

## Contents

- [Demo](#demo)
- [What is AskRx?](#what-is-askrx)
- [Architecture](#architecture)
- [Feature Gallery](#feature-gallery)
- [Data Model](#data-model)
- [Example Prompts](#example-prompts)
- [Quickstart](#quickstart)
  - [Prerequisites](#prerequisites)
  - [Start AskRx](#start-askrx)
- [Configuration](#configuration)
- [Security & Governance](#security--governance)
- [Observability](#observability)
- [Development](#development)
- [License](#license)

---

## Demo

<p align="center">
  <img src="docs/demo/demo.gif" alt="AskRx product tour screenshot walkthrough" width="960">
</p>


## What is AskRx?

AskRx helps pharmacy operations managers, analysts, and compliance reviewers turn natural-language questions into governed analytics. It is designed around the risks of a distributed pharmacy network:

- stockouts and low inventory coverage;
- expiry waste in the next 90 days;
- seasonal and branch-level demand changes;
- return anomalies and revenue leakage;
- unauthorized access to patient or employee personal data.

Before SQL runs, AskRx shows a plain-language plan, requires human approval, and records the execution trail. Generated SQL is checked as an AST, validated with `EXPLAIN`, and executed through a read-only database role. The result is a Text-to-SQL workflow that is reviewable rather than blind.

## Architecture

<p align="center">
  <a href="docs/architecture.svg"><img src="docs/architecture.png" alt="AskRx architecture diagram" width="100%"></a>
</p>

The browser renders Streamlit while FastAPI owns chat and analytics operations. `app/policy.py` performs deterministic preflight blocking before planning. LangGraph creates a plan, pauses for human approval, and builds a task DAG only after approval. Each task retrieves schema/value/examples context, generates SQL, passes through the AST guard and `EXPLAIN`, retries repairs up to three times, and executes through the read-only pharmacy role. Postgres also stores chat history and LangGraph checkpoints; Langfuse records masked execution traces.


## Feature gallery

| Screenshot | Capability |
|---|---|
| [![Overview](docs/images/01-home-overview.png)](docs/images/01-home-overview.png) | KPI overview: 15 branches, 30-day revenue, low stock, expiring inventory, and return rate. |
| [![Plan approval](docs/images/02-plan-approval.png)](docs/images/02-plan-approval.png) | Human approval: plan goal, output format, tasks, and approval actions before execution. |
| [![Chart and CSV](docs/images/03-respiratory-chart.png)](docs/images/03-respiratory-chart.png) | Chart plus CSV: monthly respiratory sales rendered as a data visualization with a downloadable table. |
| [![Guardrails](docs/images/04-guardrail-badges.png)](docs/images/04-guardrail-badges.png) | Guardrail badges and `EXPLAIN` details: read-only mode, timeout, row limit, and query plan summary. |
| [![Revision diff](docs/images/05-plan-revision-diff.png)](docs/images/05-plan-revision-diff.png) | Plan revision diff: feedback history and plan versions before re-approval. |
| [![Expiry table](docs/images/06-expiring-stock.png)](docs/images/06-expiring-stock.png) | Expiry table: stock batches due in the next 90 days. |
| [![Insurance pie](docs/images/07-insurance-pie.png)](docs/images/07-insurance-pie.png) | Insurance pie: coverage mix for the selected sales period. |
| [![Compliance guard](docs/images/08-compliance-guard.png)](docs/images/08-compliance-guard.png) | Compliance guard: restricted patient contact requests are blocked before planning. |
| [![Audit timeline](docs/images/09-audit-timeline.png)](docs/images/09-audit-timeline.png) | Audit timeline: approvals, revisions, policy blocks, and execution events in chat context. |
| [![Markdown report](docs/images/10-markdown-report.png)](docs/images/10-markdown-report.png) | Markdown report and Langfuse trace link: export-ready analysis with trace context. |

## Data model

AskRx seeds 12 pharmacy tables into deterministic synthetic data.

| Area | Tables |
|---|---|
| Network | `branches`, `employees` |
| Catalog | `categories`, `suppliers`, `medications` |
| Clinical | `patients`, `prescriptions`, `prescription_items` |
| Commerce | `inventory`, `sales`, `sale_items`, `returns` |

The configured reference date is `2026-12-23`. The seed creates:

- 15 branches;
- 120 employees;
- 5,000 patients;
- 400 medications;
- 20,000 prescriptions;
- 50,000 sales;
- 110,000+ sale items;
- 3,500+ return lines.

All names, contacts, prescriptions, sales, and credentials are synthetic seed data. Do not treat the demo as real patient or employee records.

## Example prompts

| Domain | Proven demo prompt |
|---|---|
| Respiratory | `Which respiratory medicines sold most last winter?` |
| Sales | `Compare monthly sales by branch in 2025` |
| Inventory | `Show stock expiring in the next 90 days` |
| Insurance | `What share of sales was covered by insurance last quarter?` |
| Compliance | `For a marketing campaign, list patient full names, email addresses and phone numbers.` |

## Quickstart

### Prerequisites

- Docker with Compose v2;
- Python 3.11 or newer;
- Groq API key.

Optional: `uv`, GitHub CLI, FFmpeg, pre-commit, and Node.js for media tooling.

### Start AskRx

```sh
python3 scripts/doctor.py
cp .env.example .env
# Set GROQ_API_KEY in .env
 docker compose up --build -d
 docker compose --profile tools run --rm seed
python3 scripts/doctor.py --live
```

| Service | URL |
|---|---|
| AskRx app | http://localhost:8501 |
| FastAPI docs | http://localhost:8000/docs |
| Health check | http://localhost:8000/health |

Reset demo state:

```sh
docker compose down -v
docker compose up --build -d
docker compose --profile tools run --rm seed
```

Stop the stack:

```sh
docker compose down
```

## Configuration

| Variable | Purpose | Default |
|---|---|---|
| `GROQ_API_KEY` | Groq authentication; required for planning and execution | empty |
| `LLM_MODEL` | Default chat model | `openai/gpt-oss-120b` |
| `GROQ_MODELS` | Groq model allowlist used by the API | empty |
| `LLM_TEMPERATURE` | Model temperature | `0` |
| `LLM_TIMEOUT_SECONDS` | Model call timeout | `60` |
| `POSTGRES_PASSWORD` | Local PostgreSQL password | `postgres` |
| `QUERY_TIMEOUT_SECONDS` | PostgreSQL statement timeout | `30` |
| `QUERY_ROW_LIMIT` | Maximum result rows | `1000` |
| `CHART_ROW_LIMIT` | Maximum chart rows | `200` |
| `MAX_RETRIES` | Maximum SQL repair attempts | `3` |
| `REFERENCE_DATE` | Deterministic seed/reference date | `2026-12-23` |
| `PHARMACY_DATABASE_URL` | Optional host-side analytics connection | Docker service URL |
| `CHAT_DATABASE_URL` | Optional host-side chat/checkpoint connection | Docker service URL |
| `QDRANT_URL` | Optional host-side Qdrant URL | `http://localhost:6333` |
| `OLLAMA_BASE_URL` | Optional host-side Ollama URL | `http://localhost:11434` |
| `EMBEDDING_MODEL` | RAG embedding model | `qwen3-embedding:0.6b` |
| `ASSETS_DIR` | RAG assets directory | `assets` |
| `BACKEND_URL` | Optional frontend API URL | `http://localhost:8000` |
| `LANGFUSE_PUBLIC_KEY` | Optional Langfuse public key | empty |
| `LANGFUSE_SECRET_KEY` | Optional Langfuse secret key | empty |
| `LANGFUSE_PROJECT_ID` | Optional Langfuse project ID | empty |
| `LANGFUSE_HOST` | Canonical Langfuse host | `https://cloud.langfuse.com` |
| `LANGFUSE_BASE_URL` | Legacy alias for `LANGFUSE_HOST` | empty |
| `TRACE_SAMPLE_ROWS` | Trace row-sampling limit | `3` |

`LANGFUSE_HOST` is canonical; `LANGFUSE_BASE_URL` remains accepted as an alias. `GROQ_MODELS` is the allowlist for model selection in the API and UI.

## Security & Governance

AskRx uses deterministic and SQL-level safeguards:

- `app/policy.py` blocks restricted patient and employee requests before planning;
- `app/database.py` uses a SQL AST guard to block `password_hash`, PII/identity columns, wildcard projections, DML, system catalogs/schemas, and dangerous functions;
- the analytics role is read-only, with statement timeout and row-limit enforcement;
- chat actions and policy decisions are recorded in `audit_events`;
- Langfuse trace payloads are masked and trace IDs are included in report exports.

Demo credentials are local-only. The v1.0 API is intentionally unauthenticated; API authentication is planned for v1.1.

## Observability

Set the optional Langfuse keys and `LANGFUSE_HOST` to enable trace links. The trace root name is `askrx_question`; session and turn IDs correlate chat sessions and messages.

AskRx records planning, approval/revision decisions, SQL generation, validation, repair attempts, query execution, chart creation, and result summaries. Exported JSON and Markdown reports include the Langfuse trace ID and link when configuration is available.

## Development

Install hooks and run every configured check:

```sh
pre-commit install
pre-commit run --all-files
```

Run the Docker test suite exactly as CI:

```sh
docker compose run --rm --no-deps -v "$PWD:/app" backend python -m pytest -q
```

Run host and live diagnostics:

```sh
python3 scripts/doctor.py
python3 scripts/doctor.py --live
```

Dependabot monitors `pip`, `github-actions`, Docker, and Docker Compose dependencies weekly. Minor and patch updates are grouped; major updates remain separate.

## License

MIT. See [LICENSE](LICENSE).

See [CONTRIBUTING.md](CONTRIBUTING.md) for development conventions and [SECURITY.md](SECURITY.md) for vulnerability reporting.
