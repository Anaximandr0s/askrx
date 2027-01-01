#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_PORTS = {
    8000: "backend",
    8501: "frontend",
    5432: "postgres",
    6333: "qdrant",
    11434: "ollama",
}
LIVE_SERVICES = ("postgres", "qdrant", "ollama", "backend", "frontend")
QDRANT_COLLECTIONS = ("sql_examples", "schema_descriptions", "unique_values", "asset_index_meta")
PHARMACY_TABLES = (
    "branches",
    "categories",
    "employees",
    "inventory",
    "medications",
    "patients",
    "prescription_items",
    "prescriptions",
    "returns",
    "sale_items",
    "sales",
    "suppliers",
)
OPTIONAL_TOOLS = (
    ("uv", ("--version",), "install uv: https://docs.astral.sh/uv/getting-started/installation/"),
    ("ffmpeg", ("-version",), "install ffmpeg and add it to PATH"),
    ("pre-commit", ("--version",), "install pre-commit: uv tool install pre-commit"),
    ("npx", ("--version",), "install Node.js (includes npx): https://nodejs.org/"),
)


class Reporter:
    def __init__(self) -> None:
        self.passed = 0
        self.warnings = 0
        self.failures = 0

    def ok(self, label: str, detail: str = "") -> None:
        self.passed += 1
        self._print("✓", label, detail)

    def warn(self, label: str, detail: str = "") -> None:
        self.warnings += 1
        self._print("⚠", label, detail)

    def fail(self, label: str, detail: str = "") -> None:
        self.failures += 1
        self._print("✗", label, detail)

    @staticmethod
    def _print(symbol: str, label: str, detail: str) -> None:
        suffix = f" {detail}" if detail else ""
        print(f"{symbol} {label:<24}{suffix}")

    def summary(self) -> int:
        print()
        print(f"Summary: {self.passed} passed, {self.warnings} warnings, {self.failures} failed")
        return 1 if self.failures else 0


def run_command(args: list[str], timeout: int = 20) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].strip()
        values[key] = value
    return values


def compose_services() -> dict[str, dict[str, object]]:
    result = run_command(["docker", "compose", "ps", "--format", "json"], timeout=20)
    if result is None or result.returncode != 0 or not result.stdout.strip():
        return {}
    raw = result.stdout.strip()
    entries: list[object]
    try:
        parsed = json.loads(raw)
        entries = parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError:
        entries = []
        for line in raw.splitlines():
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    services: dict[str, dict[str, object]] = {}
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("Service"), str):
            services[entry["Service"]] = entry
    return services


def service_is_healthy(entry: dict[str, object] | None) -> bool:
    if not entry:
        return False
    state = str(entry.get("State", "")).lower()
    health = str(entry.get("Health", "")).lower()
    return state == "running" and health in ("", "healthy")


def port_is_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def fetch_json(url: str, timeout: int = 8) -> tuple[object | None, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8")), ""
    except urllib.error.HTTPError as error:
        return None, f"HTTP {error.code}"
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
        return None, str(error)


def check_python(reporter: Reporter) -> None:
    version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 11):
        reporter.ok("Python", version)
    else:
        reporter.fail("Python", f"{version} found; Python 3.11 or newer is required")


def check_git(reporter: Reporter) -> None:
    if shutil.which("git") is None:
        reporter.fail("Git", "not found; install Git")
        return
    result = run_command(["git", "--version"])
    if result is None or result.returncode != 0:
        reporter.fail("Git", "found but not runnable")
        return
    reporter.ok("Git", result.stdout.strip())


def check_docker(reporter: Reporter) -> None:
    if shutil.which("docker") is None:
        reporter.fail("Docker", "not found; install Docker Engine or Docker Desktop")
    else:
        result = run_command(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=20)
        if result is None or result.returncode != 0:
            reporter.fail("Docker daemon", "unreachable; start Docker and retry")
        else:
            reporter.ok("Docker daemon", result.stdout.strip())

    compose = run_command(["docker", "compose", "version", "--short"], timeout=15)
    if compose is None or compose.returncode != 0:
        reporter.fail("Docker Compose", "v2 not available; install the Docker Compose plugin")
        return
    version = compose.stdout.strip().lstrip("v")
    try:
        major = int(version.split(".", 1)[0])
    except ValueError:
        reporter.fail("Docker Compose", f"could not parse version {version!r}")
        return
    if major >= 2:
        reporter.ok("Docker Compose", version)
    else:
        reporter.fail("Docker Compose", f"{version} found; Compose v2 is required")


def check_environment(reporter: Reporter) -> dict[str, str]:
    env_path = ROOT / ".env"
    if not env_path.is_file():
        reporter.fail(".env", "missing; run: cp .env.example .env, then set GROQ_API_KEY")
        return {}
    reporter.ok(".env", "present")
    values = parse_env_file(env_path)
    if values.get("GROQ_API_KEY", "").strip():
        reporter.ok("GROQ_API_KEY", "set")
    else:
        reporter.fail("GROQ_API_KEY", "missing or empty in .env")

    langfuse_keys = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_PROJECT_ID")
    if all(values.get(key, "").strip() for key in langfuse_keys):
        reporter.ok("Langfuse", "configured")
    else:
        reporter.warn("Langfuse", "tracing disabled; optional keys are incomplete in .env")
    return values


def check_ports(reporter: Reporter) -> None:
    services = compose_services()
    for port, service in COMPOSE_PORTS.items():
        if not port_is_open(port):
            reporter.ok(f"Port {port}", f"free ({service})")
            continue
        if service_is_healthy(services.get(service)):
            reporter.ok(f"Port {port}", f"in use by healthy compose service {service}")
        else:
            reporter.warn(
                f"Port {port}",
                f"occupied ({service} not healthy); stop the other process or change the Compose port mapping",
            )


def check_compose_config(reporter: Reporter) -> None:
    result = run_command(["docker", "compose", "config", "-q"], timeout=30)
    if result is not None and result.returncode == 0:
        reporter.ok("Compose config", "valid")
    else:
        reporter.fail("Compose config", "invalid; run docker compose config for details")


def check_disk(reporter: Reporter) -> None:
    free_gb = shutil.disk_usage(ROOT).free / (1024**3)
    if free_gb >= 5:
        reporter.ok("Free disk", f"{free_gb:.1f} GB available")
    else:
        reporter.fail("Free disk", f"{free_gb:.1f} GB available; at least 5 GB is required")


def check_optional_tools(reporter: Reporter) -> None:
    for command, version_args, install_hint in OPTIONAL_TOOLS:
        if shutil.which(command) is None:
            reporter.warn(command, f"not found; {install_hint}")
            continue
        result = run_command([command, *version_args], timeout=15)
        if result is None or result.returncode != 0:
            reporter.warn(command, f"found but version check failed; {install_hint}")
            continue
        first_line = (result.stdout or result.stderr).strip().splitlines()[0] if (result.stdout or result.stderr).strip() else ""
        reporter.ok(command, first_line[:80])

    if shutil.which("gh") is None:
        reporter.warn("gh", "not found; install GitHub CLI: https://cli.github.com/")
        return
    version = run_command(["gh", "--version"], timeout=15)
    auth = run_command(["gh", "auth", "status"], timeout=15)
    if auth is not None and auth.returncode == 0:
        version_line = version.stdout.strip().splitlines()[0] if version and version.stdout.strip() else "installed"
        reporter.ok("gh", f"{version_line[:80]} (authenticated)")
    else:
        reporter.warn("gh", "installed but not authenticated; run: gh auth login")


def check_live(reporter: Reporter) -> None:
    print("\nLive checks")
    services = compose_services()
    for service in LIVE_SERVICES:
        entry = services.get(service)
        if entry is None:
            reporter.fail(f"Compose {service}", "not running; start the stack with docker compose up -d")
        elif not service_is_healthy(entry):
            state = entry.get("State") or "unknown"
            health = entry.get("Health") or "none"
            reporter.fail(f"Compose {service}", f"state={state}, health={health}")
        else:
            reporter.ok(f"Compose {service}", "healthy")

    health, health_error = fetch_json("http://127.0.0.1:8000/health")
    if isinstance(health, dict) and health.get("status") == "ok":
        reporter.ok("API /health", "200 ok")
    else:
        reporter.fail("API /health", health_error or "unexpected response")

    config, config_error = fetch_json("http://127.0.0.1:8000/config")
    required_config = {"query_timeout_seconds", "query_row_limit", "reference_date"}
    if isinstance(config, dict) and required_config.issubset(config):
        reporter.ok("API /config", f"200 (reference_date={config.get('reference_date')})")
    else:
        reporter.fail("API /config", config_error or "missing required fields")

    overview, overview_error = fetch_json("http://127.0.0.1:8000/overview")
    branch_count = overview.get("branch_count") if isinstance(overview, dict) else None
    if isinstance(branch_count, int) and branch_count > 0:
        reporter.ok("API /overview", f"200 ({branch_count} branches, reference_date={overview.get('reference_date')})")
    else:
        reporter.fail("API /overview", overview_error or "no seeded overview data")

    tags, tags_error = fetch_json("http://127.0.0.1:11434/api/tags")
    model_names: set[str] = set()
    if isinstance(tags, dict):
        for model in tags.get("models", []):
            if isinstance(model, dict):
                name = model.get("name") or model.get("model")
                if isinstance(name, str):
                    model_names.add(name)
    if "qwen3-embedding:0.6b" in model_names:
        reporter.ok("Ollama model", "qwen3-embedding:0.6b present")
    else:
        reporter.fail("Ollama model", tags_error or "qwen3-embedding:0.6b missing; run: docker compose exec ollama ollama pull qwen3-embedding:0.6b")

    collections, collections_error = fetch_json("http://127.0.0.1:6333/collections")
    names: set[str] = set()
    if isinstance(collections, dict):
        result = collections.get("result")
        if isinstance(result, dict):
            for item in result.get("collections", []):
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    names.add(item["name"])
    missing_collections = [name for name in QDRANT_COLLECTIONS if name not in names]
    if not missing_collections:
        reporter.ok("Qdrant collections", ", ".join(QDRANT_COLLECTIONS))
    else:
        reporter.fail("Qdrant collections", collections_error or f"missing: {', '.join(missing_collections)}")

    sql = " UNION ALL ".join(f"SELECT '{table}' AS table_name, COUNT(*) AS row_count FROM {table}" for table in PHARMACY_TABLES)
    result = run_command(
        ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "pharmacy", "-AtF", ":", "-c", f"{sql} ORDER BY table_name;"],
        timeout=30,
    )
    counts: dict[str, int] = {}
    if result is not None and result.returncode == 0:
        for line in result.stdout.splitlines():
            name, separator, count = line.partition(":")
            if separator and count.strip().isdigit():
                counts[name] = int(count)
    empty_tables = [table for table in PHARMACY_TABLES if counts.get(table, 0) <= 0]
    if not empty_tables:
        reporter.ok("Pharmacy data", f"{len(PHARMACY_TABLES)} tables populated")
    else:
        reporter.fail("Pharmacy data", f"empty or missing: {', '.join(empty_tables)}; run: docker compose --profile tools run --rm seed")


def main() -> int:
    parser = argparse.ArgumentParser(description="Check local AskRx prerequisites and optional live stack health.")
    parser.add_argument("--live", action="store_true", help="Check running Compose services, APIs, Ollama, Qdrant and seeded data")
    args = parser.parse_args()

    reporter = Reporter()
    print("AskRx doctor\n")
    check_python(reporter)
    check_git(reporter)
    check_docker(reporter)
    check_environment(reporter)
    check_ports(reporter)
    check_compose_config(reporter)
    check_disk(reporter)
    check_optional_tools(reporter)
    if args.live:
        check_live(reporter)
    return reporter.summary()


if __name__ == "__main__":
    raise SystemExit(main())
