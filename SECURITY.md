# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 1.0.x | Yes |
| < 1.0 | No |

## Reporting a vulnerability

Do not open a public issue for a security problem. Use GitHub's **Security → Report a vulnerability** workflow on the AskRx repository so maintainers can review it privately. If the repository is not yet public, contact the maintainers directly through GitHub.

Include the affected version or commit, reproduction steps, the potential impact, and any suggested fix. Do not include real patient information, production credentials, or other sensitive personal data in a report.

We aim to acknowledge reports within seven days and will coordinate disclosure timing with the reporter.

## Scope and deployment notes

AskRx ships with synthetic demo data and a read-only analytics role. The FastAPI service does not yet include user authentication; deploy it behind an authenticated gateway or private network until API authentication is added.

The SQL guard and read-only database role are defense in depth, not a substitute for network isolation, secrets management, or a review of the data loaded into the database.
