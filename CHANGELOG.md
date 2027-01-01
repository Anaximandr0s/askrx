# Changelog

All notable changes to AskRx are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.0.1] - 2027-01-01

### Security

- Sanitized user-controlled values in log output to resolve 7 CodeQL `py/log-injection` findings.

## [1.0.0] - 2027-01-01

### Added

- AskRx brand identity, shared light and dark palettes, favicon, and social preview.
- Human-in-the-loop planning with approve, revise, and cancel actions plus plan revision diffs.
- Governed SQL execution with schema retrieval, `EXPLAIN` validation, LLM review, repair attempts, and read-only database access.
- Multi-task and dependent query execution with per-task charts, tables, CSV downloads, and guardrail badges.
- Overview metrics, curated question templates, audit timeline, and JSON, Markdown, and audit exports.
- Deterministic synthetic pharmacy seed data, PostgreSQL checkpoints, LangGraph interrupts, and optional Langfuse tracing with clickable trace links.
- Docker Compose stack, CI, integration checks, and a preflight doctor script.

### Changed

- Unified product naming, Streamlit chrome, API metadata, and trace names under AskRx.
- Normalized `LANGFUSE_HOST` as the canonical tracing URL while keeping `LANGFUSE_BASE_URL` compatible.

### Security

- Added two-layer protection: request policy preflight before planning and a SQL AST plus `EXPLAIN` guard before execution.
- Kept analytics queries behind a read-only PostgreSQL role with statement timeout and row limits.
- Added trace sanitization, audit events, and repository secret scanning through gitleaks.

## [0.1.0] - 2026-12-30

Initial prototype — retroactively tagged pre-upgrade baseline.

### Added

- LangGraph plan and approve flow.
- Qdrant and Ollama retrieval-augmented context.
- SQL guard for read-only analytics queries.
- Langfuse tracing integration.
- Streamlit user interface.

[Unreleased]: https://github.com/Anaximandr0s/askrx/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Anaximandr0s/askrx/releases/tag/v1.0.0
[0.1.0]: https://github.com/Anaximandr0s/askrx/releases/tag/v0.1.0
