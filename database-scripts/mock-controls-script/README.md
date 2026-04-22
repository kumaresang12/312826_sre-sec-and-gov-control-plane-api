# Controls Catalog Seed Script

## Overview

This folder contains a Python seed script for inserting sample control definitions into the Evidence Service database.

The script populates:
- `secgov_audit.controls`
- `secgov_audit.controls_to_control_set`

It is intended for local development and testing after the database schema has already been initialized.

---

## Files in This Folder

- **`seed_mock_controls.py`** - Inserts or updates sample controls and control set mappings

---

## Prerequisites

1. The Evidence Service schema must already exist
2. Python environment must have `psycopg` installed
3. PostgreSQL must be reachable from your machine

Initialize the schema first using one of these:
- `../scripts-direct/init_db.sh`
- `../scripts-docker/init_db_docker.sh`

---

## Default Connection Settings

The script defaults to:

```text
host=localhost
port=5433
db=audit_events
user=audit
password=password
schema=secgov_audit
```

These defaults match the local `postgres-audit` Docker service if it is exposed on `localhost:5433`.

---

## Usage

From the repository root:

```bash
python database-scripts/scripts-controls-seed/seed_mock_controls.py
```

Using custom connection values:

```bash
python database-scripts/scripts-controls-seed/seed_mock_controls.py \
  --host localhost \
  --port 5433 \
  --db audit_events \
  --user audit \
  --password password \
  --schema secgov_audit
```

To delete this script's sample rows first and then reseed:

```bash
python database-scripts/scripts-controls-seed/seed_mock_controls.py --reset
```

---

## What the Script Does

- Upserts sample rows into `controls`
- Upserts matching rows into `controls_to_control_set`
- Supports audit-event and policy-based `required_evidence`
- Optionally removes previously seeded sample rows with `--reset`

---

## Notes

- This script uses a direct PostgreSQL connection through `psycopg`
- It works with either direct or Docker-based database setup, as long as the database is reachable on the configured host and port
- It does not create tables or schema objects; run an init script first
- The script is safe to run multiple times because inserts use upsert behavior

---
