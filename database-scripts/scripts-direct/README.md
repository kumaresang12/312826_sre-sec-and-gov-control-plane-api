# Direct Connection Database Scripts

## Overview

This folder contains shell scripts for managing the Evidence Service database schema using **direct PostgreSQL connections**. These scripts are designed for **remote environments** (AWS RDS, production, staging) where you connect to PostgreSQL over the network using the `psql` client.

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
- **`db_config.env`** - Database connection parameters (host, port, database, user, schema, password)

### Database Management Scripts
- **`init_db.sh`** - Initialize complete database schema (tables, indexes, constraints, triggers)
- **`drop_db.sh`** - Drop all Evidence Service tables with CASCADE (includes safety confirmation)
- **`validate_setup.sh`** - Quick validation of schema setup (NO data insertion, read-only checks)
- **`init_baseline_controls.sh`** - Idempotent upsert of ISMS Baseline controls from `seed-controls-isms-baseline.json` into `controls` and `controls_to_control_set`


---

## Prerequisites

### Required Software
1. **PostgreSQL Client (psql)** - Version 14+ recommended
2. **Bash Shell** - Standard on Linux/macOS, Git Bash on Windows
3. **Network Access** - Ability to connect to target database server

### Installing psql Client

#### macOS (Homebrew)
```bash
brew install libpq
echo 'export PATH="/opt/homebrew/opt/libpq/bin:$PATH"' >> ~/.zshrc
source ~/.zshrc
psql --version
```

#### Ubuntu/Debian
```bash
sudo apt-get update
sudo apt-get install -y postgresql-client
psql --version
```

#### Red Hat/CentOS/Amazon Linux
```bash
sudo yum install -y postgresql
psql --version
```

#### Windows
```bash
# Download PostgreSQL installer from postgresql.org
# Or use Chocolatey:
choco install postgresql
```

### Database Requirements
- PostgreSQL version: 14+ (tested with PostgreSQL 16)
- Database: Must exist (e.g., `audit_events`)
- User: Must have CREATE, DROP, INSERT, SELECT privileges on target schema
- Schema: `secgov_audit` (created automatically if missing)
- Network: Firewall rules allowing connection to database port (typically 5432/5433)

### Verify Prerequisites
```bash
# Test psql installation
psql --version

# Test database connection (replace with your credentials)
psql -h your-db-host -p 5432 -U audit -d audit_events -c "SELECT version();"
```

---

## Configuration Setup

### For Local Testing
Edit `db_config.env` for local PostgreSQL:
```bash
DB_HOST="127.0.0.1"
DB_PORT="5433"
DB_NAME="audit_events"
DB_USER="audit"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="password"
```

### For AWS RDS
Create environment-specific config (e.g., `production.env`):
```bash
DB_HOST="your-rds-instance.region.rds.amazonaws.com"
DB_PORT="5432"
DB_NAME="audit_events"
DB_USER="audit_admin"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="your-secure-password"
```

### For Staging/Development
Create `staging.env`:
```bash
DB_HOST="staging-db.example.com"
DB_PORT="5432"
DB_NAME="audit_events_staging"
DB_USER="audit"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="${STAGING_DB_PASSWORD}"  # From environment variable
```

---

## Running Scripts Locally

### 1. Configure Connection
```bash
cd database-scripts/scripts-direct/

# Option A: Edit default config
nano db_config.env

# Option B: Create environment-specific config
cp db_config.env local.env
nano local.env
```

### 2. Initialize Database
Creates all tables, indexes, constraints, and triggers:
```bash
# Using default config
./init_db.sh

# Using custom config
./init_db.sh local.env
```

**Expected Output:**
```
🔄 Connecting to database audit_events on 127.0.0.1:5433...
✓ Database connection verified
🔄 Initializing database schema...
✓ Schema secgov_audit created/verified
✓ Tables created: 5
✓ Indexes created: 17
✓ Triggers created: 2
✓ Database initialization complete!
```

### 3. Quick Validation (Recommended First Step)
Fast schema validation without data insertion:
```bash
# Using default config
./validate_setup.sh

# Using custom config
./validate_setup.sh local.env
```

**Expected Output:**
```
ACCEPTANCE CRITERION 1: All 5 Tables Created
✓ controls (13 columns)
✓ evidence_packs (24 columns)
...

SUMMARY STATISTICS
Tables Created:           5 / 5
Performance Indexes:      17 / 17
Immutability Triggers:    2 / 2

✅ ALL ACCEPTANCE CRITERIA MET! Database is ready for use.
```

**Note:** This script performs **read-only checks** and does NOT insert any test data.

### 4. Seed ISMS Baseline Controls
Populates the `controls` and `controls_to_control_set` tables from `seed-controls-isms-baseline.json`. Safe to run multiple times — uses `ON CONFLICT DO UPDATE`.

**Prerequisites:** `jq` must be installed. `uuidgen` (or `python3`) is required to resolve `<GENERATE_UUID>` placeholders in the seed file.

#### Linux / macOS
```bash
# Install jq if needed
# macOS:         brew install jq
# Ubuntu/Debian: sudo apt-get install jq

# uuidgen is included in util-linux (pre-installed on most Linux distros)
# macOS includes uuidgen by default
# If unavailable, python3 is used as a fallback (no extra install needed)

# Using default config and default seed file
bash init_baseline_controls.sh

# Using custom config
bash init_baseline_controls.sh local.env

# Using custom config and a different seed file
bash init_baseline_controls.sh local.env /path/to/custom-seed.json
```

#### Windows (WSL) — recommended
```powershell
# From the repository root in PowerShell or Command Prompt:
wsl bash database-scripts/scripts-direct/init_baseline_controls.sh

# With a custom config:
wsl bash database-scripts/scripts-direct/init_baseline_controls.sh db_config.env

# With a custom config and a different seed file:
wsl bash database-scripts/scripts-direct/init_baseline_controls.sh db_config.env /path/to/custom-seed.json
```

#### Windows (Git Bash)
```bash
# Open Git Bash and navigate to the scripts folder:
cd database-scripts/scripts-direct
bash init_baseline_controls.sh

# With a custom config:
bash init_baseline_controls.sh db_config.env
```

**Expected Output:**
```
=== Testing Database Connection ===
✓ Database connection successful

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

**Note:** Run `init_db.sh` before seeding to ensure tables exist.

### 5. Drop Database (Clean Up)
Remove all Evidence Service tables:
```bash
# Using default config
./drop_db.sh

# Using custom config
./drop_db.sh local.env
```

**Safety Feature:**
- Prompts for confirmation (type "yes")
- Drops tables in correct order with CASCADE
- Verifies all tables removed

---

## Running in Different Environments

### Local Testing (Before AWS Deployment)
```bash
# Test against local PostgreSQL
cd scripts-direct/

# Configure for local
export DB_HOST="127.0.0.1"
export DB_PORT="5433"
export DB_PASSWORD="password"

# Initialize and validate
./init_db.sh
./validate_setup.sh
```

### AWS RDS - Staging Environment
```bash
# Create staging config
cat > staging.env << EOF
DB_HOST="staging-db.us-east-1.rds.amazonaws.com"
DB_PORT="5432"
DB_NAME="audit_events_staging"
DB_USER="audit_admin"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="${STAGING_DB_PASSWORD}"
EOF

# Deploy
./init_db.sh staging.env
./validate_setup.sh staging.env
```

### AWS RDS - Production Environment
```bash
# Create production config (DO NOT commit password)
cat > production.env << EOF
DB_HOST="prod-db.us-east-1.rds.amazonaws.com"
DB_PORT="5432"
DB_NAME="audit_events_prod"
DB_USER="audit_admin"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="${PROD_DB_PASSWORD}"  # From AWS Secrets Manager
EOF

# Deploy
./init_db.sh production.env
./validate_setup.sh production.env
```

### Using AWS Secrets Manager
```bash
# Fetch password from AWS Secrets Manager
export PGPASSWORD=$(aws secretsmanager get-secret-value \
  --secret-id prod/database/audit/password \
  --query SecretString \
  --output text)

# Run scripts
./init_db.sh production.env
```

---

## Using Init Script in CI/CD Pipeline

### GitLab CI Example
```yaml
deploy_database:
  stage: deploy
  image: postgres:16
  variables:
    DB_HOST: $RDS_HOST
    DB_PORT: "5432"
    DB_NAME: audit_events
    DB_USER: audit_admin
    PGPASSWORD: $RDS_PASSWORD
  before_script:
    - apt-get update && apt-get install -y postgresql-client
  script:
    - cd scripts-direct/
    - |
      cat > pipeline.env << EOF
      DB_HOST="$DB_HOST"
      DB_PORT="$DB_PORT"
      DB_NAME="$DB_NAME"
      DB_USER="$DB_USER"
      DB_SCHEMA="secgov_audit"
      DB_PASSWORD="$PGPASSWORD"
      EOF
    - ./init_db.sh pipeline.env
    - ./validate_setup.sh pipeline.env
  only:
    - main
  environment:
    name: production
```

### GitHub Actions Example
```yaml
name: Deploy Database Schema

on:
  push:
    branches: [main]

jobs:
  deploy:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v3
      
      - name: Install PostgreSQL Client
        run: |
          sudo apt-get update
          sudo apt-get install -y postgresql-client
      
      - name: Configure Database Connection
        env:
          DB_HOST: ${{ secrets.RDS_HOST }}
          DB_PASSWORD: ${{ secrets.RDS_PASSWORD }}
        run: |
          cd scripts-direct/
          cat > production.env << EOF
          DB_HOST="$DB_HOST"
          DB_PORT="5432"
          DB_NAME="audit_events"
          DB_USER="audit_admin"
          DB_SCHEMA="secgov_audit"
          DB_PASSWORD="$DB_PASSWORD"
          EOF
      
      - name: Initialize Database
        run: |
          cd scripts-direct/
          ./init_db.sh production.env
      
      - name: Validate Database Setup
        run: |
          cd scripts-direct/
          ./validate_setup.sh production.env
```

### Jenkins Pipeline Example
```groovy
pipeline {
  agent any
  
  environment {
    DB_HOST = credentials('rds-host')
    DB_PASSWORD = credentials('rds-password')
  }
  
  stages {
    stage('Deploy Database') {
      steps {
        sh '''
          cd scripts-direct/
          
          # Create config from environment
          cat > jenkins.env << EOF
DB_HOST="${DB_HOST}"
DB_PORT="5432"
DB_NAME="audit_events"
DB_USER="audit_admin"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="${DB_PASSWORD}"
EOF
          
          # Deploy schema
          ./init_db.sh jenkins.env
          ./validate_setup.sh jenkins.env
        '''
      }
    }
  }
}
```

### AWS CodePipeline / CodeBuild Example
```yaml
version: 0.2

phases:
  install:
    commands:
      - apt-get update
      - apt-get install -y postgresql-client
  
  pre_build:
    commands:
      - echo "Fetching database password from Secrets Manager"
      - export PGPASSWORD=$(aws secretsmanager get-secret-value --secret-id prod/db/password --query SecretString --output text)
  
  build:
    commands:
      - cd scripts-direct/
      - |
        cat > codebuild.env << EOF
        DB_HOST="${RDS_ENDPOINT}"
        DB_PORT="5432"
        DB_NAME="audit_events"
        DB_USER="audit_admin"
        DB_SCHEMA="secgov_audit"
        DB_PASSWORD="${PGPASSWORD}"
        EOF
      - ./init_db.sh codebuild.env
      - ./validate_setup.sh codebuild.env

  post_build:
    commands:
      - echo "Database schema deployment complete"

artifacts:
  files:
    - scripts-direct/*.log
```

### Terraform Integration Example
```hcl
resource "null_resource" "init_database" {
  depends_on = [aws_db_instance.postgres]
  
  provisioner "local-exec" {
    command = <<-EOT
      cd scripts-direct/
      cat > terraform.env << EOF
DB_HOST="${aws_db_instance.postgres.endpoint}"
DB_PORT="5432"
DB_NAME="audit_events"
DB_USER="audit_admin"
DB_SCHEMA="secgov_audit"
DB_PASSWORD="${var.db_password}"
EOF
      ./init_db.sh terraform.env
    EOT
  }
}
```

---


## Notes

- **Direct psql Connection**: Requires psql client installed locally/in CI environment
- **Network Access Required**: Must be able to reach database server over network
- **AWS RDS Compatible**: Tested with Amazon RDS PostgreSQL
- **Production Ready**: Includes all safety features and validations
- **For Local Docker**: Use the `../scripts-docker/` folder instead
- **Idempotent**: Scripts can be run multiple times safely (CREATE IF NOT EXISTS, ON CONFLICT DO UPDATE)
- **Safe Drops**: Drop script requires manual confirmation
- **Seed Requires jq**: `init_baseline_controls.sh` requires `jq` for JSON-to-SQL transformation
- **Tested Locally**: See LOCAL_TEST_REPORT.md for validation evidence (100% pass rate)

---
