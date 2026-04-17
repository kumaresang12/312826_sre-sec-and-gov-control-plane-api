# Docker-Based Database Scripts

## Overview

This folder contains shell scripts for managing the Evidence Service database schema using **Docker container execution**. These scripts are designed for **local development** where PostgreSQL runs inside a Docker container and you execute database commands via `docker exec`.

These scripts initialize, test, validate, and clean up five core tables:
- `evidence_packs` - Evidence pack records with 24 columns
- `evidence_pack_items` - Individual evidence items with 16 columns
- `controls` - Control definitions with 13 columns
- `controls_to_control_set` - Control mapping relationships
- `evidence_audit_trail` - Immutable audit log with 10 columns

The schema includes 17 performance indexes, 7 CHECK constraints for enum validation, and 2 immutability triggers.

---

## Files in This Folder

### Configuration
- **`db_config.env`** - Database connection parameters (container name, database, user, schema)

### Database Management Scripts
- **`init_db_docker.sh`** - Initialize complete database schema (tables, indexes, constraints, triggers)
- **`drop_db_docker.sh`** - Drop all Evidence Service tables with CASCADE (includes safety confirmation)
- **`validate_setup.sh`** - Quick validation of schema setup (tables, indexes, triggers)
- **`init_baseline_controls_docker.sh`** - Idempotent upsert of ISMS Baseline controls from `seed-controls-isms-baseline.json` into `controls` and `controls_to_control_set`

---

## Prerequisites

### Required Software
1. **Docker Desktop** - Running and operational
2. **Docker Compose** - For container orchestration
3. **PostgreSQL Container** - Must be running before executing scripts

### Container Requirements
- Container name: `docker-compose-postgres-audit-1` (configurable in `db_config.env`)
- PostgreSQL version: 16+
- Database: `audit_events`
- User: `audit` with sufficient privileges
- Schema: `secgov_audit`

### Verify Prerequisites
```bash
# Check Docker is running
docker ps

# Verify PostgreSQL container is running
docker ps | grep postgres-audit

# Test database connection
docker exec docker-compose-postgres-audit-1 psql -U audit -d audit_events -c "SELECT version();"
```

---

## Running Scripts Locally

### 1. Initialize Database
Creates all tables, indexes, constraints, and triggers:
```bash
# from the repository root
cd database-scripts/scripts-docker/
./init_db_docker.sh
```

**Expected Output:**
- ✓ Database connection verified
- ✓ Tables created: 5
- ✓ Indexes created: 17
- ✓ Triggers created: 2
- Summary of all created objects

### 2. Validate Setup
Quick check that everything is configured correctly:
```bash
./validate_setup.sh
```

**Expected Output:**
- ✓ All 5 tables exist
- ✓ All 17 indexes exist
- ✓ All 2 triggers exist

### 3. Seed ISMS Baseline Controls
Populates the `controls` and `controls_to_control_set` tables from `seed-controls-isms-baseline.json`. Safe to run multiple times — uses `ON CONFLICT DO UPDATE`.

**Prerequisites:** `jq` must be installed on the **host** machine (not inside the container). `uuidgen` (or `python3`) is also required on the host to resolve `<GENERATE_UUID>` placeholders in the seed file.

> `uuidgen` is included in `util-linux` (pre-installed on most Linux distros) and macOS by default. If unavailable, `python3` is used as a fallback.

#### Linux / macOS
```bash
# Install jq if needed
# macOS:         brew install jq
# Ubuntu/Debian: sudo apt-get install jq

# Using default container and default seed file
bash init_baseline_controls_docker.sh

# Using a custom db_config.env
bash init_baseline_controls_docker.sh db_config.env

# Using a custom config and a different seed file
bash init_baseline_controls_docker.sh db_config.env /path/to/custom-seed.json
```

#### Windows (WSL) — recommended
```powershell
# From the repository root in PowerShell or Command Prompt:
wsl bash database-scripts/scripts-docker/init_baseline_controls_docker.sh

# With a custom config:
wsl bash database-scripts/scripts-docker/init_baseline_controls_docker.sh db_config.env

# With a custom config and a different seed file:
wsl bash database-scripts/scripts-docker/init_baseline_controls_docker.sh db_config.env /path/to/custom-seed.json
```

#### Windows (Git Bash)
```bash
# Open Git Bash and navigate to the scripts folder:
cd database-scripts/scripts-docker
bash init_baseline_controls_docker.sh

# With a custom config:
bash init_baseline_controls_docker.sh db_config.env
```

**Expected Output:**
```
=== Testing Container Connection ===
✓ Container connection successful

Resolving <GENERATE_UUID> placeholders...
✓ UUIDs generated

=== Generating Seed SQL ===
✓ SQL generated

=== Executing Seed SQL ===
✓ controls seeded
✓ controls_to_control_set seeded

=== Seed Summary ===
Controls in table:              3
Control set mappings in table:  3

=== Seeding Complete ===
```

> The UUID resolution lines only appear when the seed file contains `<GENERATE_UUID>` placeholders. They are suppressed on subsequent runs if placeholders have already been replaced.

**Note:** Run `init_db_docker.sh` before seeding to ensure tables exist.

### 4. Drop Database (Clean Up)
Remove all Evidence Service tables:
```bash
./drop_db_docker.sh
```

**Safety Feature:**
- Prompts for confirmation (type "yes")
- Drops tables in correct order with CASCADE
- Verifies all tables removed

---

## Running in Different Environments

### Local Development (Docker)
```bash
# Use default db_config.env
./init_db_docker.sh
./validate_setup.sh
```

### Custom Container Name
```bash
# Edit db_config.env
DOCKER_CONTAINER="your-postgres-container"

# Run scripts
./init_db_docker.sh
```

### CI/CD Environment (Docker-based)
```bash
# Start PostgreSQL container in CI
docker-compose up -d postgres-audit

# Wait for container to be ready
until docker exec your-container pg_isready; do sleep 1; done

# Initialize database
cd scripts-docker/
./init_db_docker.sh

# Validate setup
./validate_setup.sh

# Check exit code
if [ $? -eq 0 ]; then
  echo "Database setup validated successfully"
else
  echo "Database validation failed"
  exit 1
fi
```

---

## Using Init Script in CI/CD Pipeline

### GitLab CI Example
```yaml
database_init:
  stage: setup
  services:
    - postgres:16
  variables:
    POSTGRES_DB: audit_events
    POSTGRES_USER: audit
    POSTGRES_PASSWORD: password
  before_script:
    - apt-get update && apt-get install -y postgresql-client
  script:
    - cd scripts-docker/
    - ./init_db_docker.sh
    - ./validate_setup.sh
```

### GitHub Actions Example
```yaml
- name: Start PostgreSQL Container
  run: docker-compose up -d postgres-audit

- name: Wait for Database
  run: |
    until docker exec docker-compose-postgres-audit-1 pg_isready -U audit; do
      echo "Waiting for database..."
      sleep 2
    done

- name: Initialize Database
  run: |
    cd scripts-docker/
    ./init_db_docker.sh

- name: Validate Database Setup
  run: |
    cd scripts-docker/
    ./validate_setup.sh
```

### Jenkins Pipeline Example
```groovy
stage('Database Setup') {
  steps {
    sh '''
      docker-compose up -d postgres-audit
      sleep 5
      cd scripts-docker/
      ./init_db_docker.sh
      ./validate_setup.sh
    '''
  }
}
```

### Azure DevOps Pipeline Example
```yaml
- task: Docker@2
  displayName: 'Start PostgreSQL'
  inputs:
    command: 'run'
    arguments: '-d -p 5432:5432 postgres:16'

- script: |
    cd scripts-docker/
    chmod +x *.sh
    ./init_db_docker.sh
    ./validate_setup.sh
  displayName: 'Initialize and Validate Database'
```

---

## Notes

- **Docker-Only**: These scripts require Docker and use `docker exec` for all operations
- **No psql Client Needed**: All database commands run inside the container
- **Local Development**: Optimized for local development workflows
- **For AWS/Remote**: Use the `../scripts-direct/` folder instead
- **Idempotent**: Scripts can be run multiple times safely (CREATE IF NOT EXISTS, ON CONFLICT DO UPDATE)
- **Safe Drops**: Drop script requires confirmation to prevent accidents
- **Seed Requires jq on Host**: `init_baseline_controls_docker.sh` uses `jq` on the host to generate SQL; the container only executes it

---
