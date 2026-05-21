#!/bin/bash

# ============================================================
# Evidence Service Database Initialization Script
# ============================================================
# This script initializes the Evidence Service database schema
# with all required tables, constraints, indexes, and triggers.
# ============================================================

set -e  # Exit on any error

# Color codes for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Default configuration
DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-5433}"
DB_NAME="${DB_NAME:-audit_events}"
DB_USER="${DB_USER:-audit}"
DB_PASSWORD="${DB_PASSWORD:-password}"
DB_SCHEMA="${DB_SCHEMA:-secgov_audit}"

# Load configuration from file if it exists
CONFIG_FILE="${1:-db_config.env}"
if [ -f "$CONFIG_FILE" ]; then
    echo -e "${YELLOW}Loading configuration from $CONFIG_FILE${NC}"
    source "$CONFIG_FILE"
fi

# Display configuration
echo -e "${GREEN}=== Database Configuration ===${NC}"
echo "Host: $DB_HOST"
echo "Port: $DB_PORT"
echo "Database: $DB_NAME"
echo "User: $DB_USER"
echo "Schema: $DB_SCHEMA"
echo ""

# Set PGPASSWORD for psql
export PGPASSWORD="$DB_PASSWORD"

# Function to execute SQL
execute_sql() {
    local sql="$1"
    local description="$2"
    
    echo -e "${YELLOW}$description${NC}"
    if PGPASSWORD="$DB_PASSWORD" psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "$sql" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Success${NC}"
        return 0
    else
        echo -e "${RED}✗ Failed${NC}"
        return 1
    fi
}

# Function to execute SQL from heredoc
execute_sql_block() {
    local sql="$1"
    local description="$2"
    
    echo -e "${YELLOW}$description${NC}"
    if echo "$sql" | PGPASSWORD="$DB_PASSWORD" psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Success${NC}"
        return 0
    else
        echo -e "${RED}✗ Failed${NC}"
        # Re-run to capture error output for logging
        local error_output
        error_output=$(echo "$sql" | PGPASSWORD="$DB_PASSWORD" psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" 2>&1)
        echo -e "${RED}Error: $error_output${NC}"
        return 1
    fi
}

# Test database connection
echo -e "${GREEN}=== Testing Database Connection ===${NC}"
if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1;" > /dev/null 2>&1; then
    echo -e "${RED}Failed to connect to database${NC}"
    echo "Please check your database configuration and ensure PostgreSQL is running."
    exit 1
fi
echo -e "${GREEN}✓ Database connection successful${NC}"
echo ""

# Create schema if it doesn't exist
echo -e "${GREEN}=== Creating Schema ===${NC}"
execute_sql "CREATE SCHEMA IF NOT EXISTS $DB_SCHEMA;" "Creating schema $DB_SCHEMA"
execute_sql "SET search_path TO $DB_SCHEMA;" "Setting search path to $DB_SCHEMA"

# Enable pgcrypto extension for gen_random_uuid() (PostgreSQL <13 compatibility)
echo -e "${GREEN}=== Enabling Extensions ===${NC}"
execute_sql "CREATE EXTENSION IF NOT EXISTS pgcrypto;" "Enabling pgcrypto extension"
echo ""

# Create Controls table
echo -e "${GREEN}=== Creating Controls Table ===${NC}"

# Create validation function for required_evidence structure
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE OR REPLACE FUNCTION validate_required_evidence_structure(evidence JSONB)
RETURNS BOOLEAN AS \$\$
DECLARE
    elem JSONB;
    elem_type TEXT;
BEGIN
    -- Evidence must be a non-null JSON array
    IF evidence IS NULL OR jsonb_typeof(evidence) <> 'array' THEN
        RETURN FALSE;
    END IF;

    -- Allow empty arrays
    IF jsonb_array_length(evidence) = 0 THEN
        RETURN TRUE;
    END IF;
    -- Type-aware validation: each element is validated based on its type field
    FOR elem IN SELECT * FROM jsonb_array_elements(evidence)
    LOOP
        IF jsonb_typeof(elem) <> 'object' THEN
            RETURN FALSE;
        END IF;

        IF NOT (elem ? 'type') OR elem->>'type' IS NULL THEN
            RETURN FALSE;
        END IF;

        elem_type := elem->>'type';

        IF elem_type = 'audit_event' THEN
            -- audit_event: require pattern and filename; validate optional fields when present
            IF NOT (
                elem ? 'pattern' AND elem->>'pattern' IS NOT NULL AND
                elem ? 'filename' AND elem->>'filename' IS NOT NULL
            ) THEN
                RETURN FALSE;
            END IF;

            IF elem ? 'filter' AND elem->'filter' IS NOT NULL THEN
                IF jsonb_typeof(elem->'filter') <> 'object' THEN
                    RETURN FALSE;
                END IF;

                IF (elem->'filter') ? 'reason_code'
                   AND (elem->'filter'->'reason_code') IS NOT NULL
                   AND jsonb_typeof(elem->'filter'->'reason_code') NOT IN ('string', 'array') THEN
                    RETURN FALSE;
                END IF;
            END IF;

            IF elem ? 'description'
               AND elem->'description' IS NOT NULL
               AND jsonb_typeof(elem->'description') <> 'string' THEN
                RETURN FALSE;
            END IF;

        ELSIF elem_type = 'policy' THEN
            -- policy: require path and filename; description is optional but if present must be string
            IF NOT (
                elem ? 'path' AND elem->>'path' IS NOT NULL AND
                elem ? 'filename' AND elem->>'filename' IS NOT NULL
            ) THEN
                RETURN FALSE;
            END IF;

            IF elem ? 'description' AND elem->'description' IS NOT NULL AND jsonb_typeof(elem->'description') <> 'string' THEN
                RETURN FALSE;
            END IF;

        ELSE
            -- Unknown type: fail the constraint
            RETURN FALSE;
        END IF;
    END LOOP;

    RETURN TRUE;
END;
\$\$ LANGUAGE plpgsql IMMUTABLE;
" "Creating validation function for required_evidence"

execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE TABLE IF NOT EXISTS controls (
    control_id          VARCHAR(50) PRIMARY KEY,
    title               VARCHAR(255) NOT NULL,
    statement           TEXT NOT NULL,
    required_tests      JSONB NOT NULL DEFAULT '[]'::jsonb,
    required_evidence   JSONB NOT NULL DEFAULT '[]'::jsonb,
    frequency           VARCHAR(50) NOT NULL,
    owner               VARCHAR(100) NOT NULL,
    description         TEXT,
    related_controls    JSONB DEFAULT '[]'::jsonb,
    is_active           BOOLEAN NOT NULL DEFAULT true,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    version             INT NOT NULL DEFAULT 1,
    CONSTRAINT chk_frequency CHECK (frequency IN (
        'every_build', 'every_release', 'quarterly', 'annual'
    )),
    CONSTRAINT chk_required_evidence_structure CHECK (validate_required_evidence_structure(required_evidence))
);
" "Creating controls table"
echo ""

# Create indexes for Controls table
echo -e "${GREEN}=== Creating Indexes for Controls Table ===${NC}"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_controls_owner ON controls(owner);" "Creating index on owner"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_controls_frequency ON controls(frequency);" "Creating index on frequency"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_controls_active ON controls(is_active) WHERE is_active = true;" "Creating partial index on is_active"
echo ""

# Create Control_to_Control_Set table
echo -e "${GREEN}=== Creating Control_to_Control_Set Table ===${NC}"
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE TABLE IF NOT EXISTS controls_to_control_set (
    id                  VARCHAR(50) PRIMARY KEY,
    control_id          VARCHAR(50) NOT NULL,
    control_set         VARCHAR(50) NOT NULL
);
" "Creating controls_to_control_set table"
echo ""

# Create indexes for Control_to_Control_Set table
echo -e "${GREEN}=== Creating Indexes for Control_to_Control_Set Table ===${NC}"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_rel_controlset_control ON controls_to_control_set(control_id);" "Creating index on control_id"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_controls_controlset ON controls_to_control_set(control_set);" "Creating index on control_set"
echo ""

# Create Evidence Packs table
echo -e "${GREEN}=== Creating Evidence Packs Table ===${NC}"
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE TABLE IF NOT EXISTS evidence_packs (
    pack_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           VARCHAR(255) NOT NULL,
    time_window_start   TIMESTAMPTZ NOT NULL,
    time_window_end     TIMESTAMPTZ NOT NULL,
    control_set         VARCHAR(100) NOT NULL,
    status              VARCHAR(50) NOT NULL DEFAULT 'generating',
    validation_status   VARCHAR(50),
    validation_details  JSONB,
    validated_at        TIMESTAMPTZ,
    artifact_refs       JSONB NOT NULL DEFAULT '{}'::jsonb,
    signature           TEXT,
    signed_at           TIMESTAMPTZ,
    signing_key_id      VARCHAR(255),
    generated_by        UUID NOT NULL,
    generation_trigger  VARCHAR(50) NOT NULL DEFAULT 'manual',
    generation_duration_ms BIGINT,
    total_controls      INT NOT NULL DEFAULT 0,
    controls_with_evidence INT NOT NULL DEFAULT 0,
    controls_missing_evidence INT NOT NULL DEFAULT 0,
    total_audit_events  BIGINT NOT NULL DEFAULT 0,
    total_test_results  INT NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    version             INT NOT NULL DEFAULT 1,
    CONSTRAINT chk_pack_status CHECK (status IN (
        'generating', 'generated', 'validating', 'validated', 'incomplete', 'failed', 'exported'
    )),
    CONSTRAINT chk_time_window CHECK (time_window_end > time_window_start),
    CONSTRAINT chk_time_window_not_future CHECK (time_window_end <= NOW()),
    CONSTRAINT chk_validation_status CHECK (validation_status IS NULL OR validation_status IN (
        'complete', 'incomplete', 'failed', 'complete_with_warnings'
    ))
);
" "Creating evidence_packs table"
echo ""

# Create indexes for Evidence Packs table
echo -e "${GREEN}=== Creating Indexes for Evidence Packs Table ===${NC}"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_tenant ON evidence_packs(tenant_id);" "Creating index on tenant_id"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_control_set ON evidence_packs(control_set);" "Creating index on control_set"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_status ON evidence_packs(status);" "Creating index on status"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_validation ON evidence_packs(validation_status);" "Creating index on validation_status"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_time_window ON evidence_packs(tenant_id, time_window_start, time_window_end);" "Creating composite index on time_window"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_created ON evidence_packs(created_at);" "Creating index on created_at"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_packs_generated_by ON evidence_packs(generated_by);" "Creating index on generated_by"
echo ""

# Create Evidence Pack Items table
echo -e "${GREEN}=== Creating Evidence Pack Items Table ===${NC}"
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE TABLE IF NOT EXISTS evidence_pack_items (
    item_id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    pack_id             UUID NOT NULL REFERENCES evidence_packs(pack_id),
    control_id          VARCHAR(50) NOT NULL REFERENCES controls(control_id),
    evidence_type       VARCHAR(50) NOT NULL,
    audit_event_count   BIGINT DEFAULT 0,
    audit_event_query   JSONB,
    sample_events       JSONB DEFAULT '[]'::jsonb,
    test_name           VARCHAR(255),
    test_passed         BOOLEAN,
    test_result_ref     VARCHAR(500),
    test_executed_at    TIMESTAMPTZ,
    artifact_ref        VARCHAR(500),
    artifact_type       VARCHAR(50),
    evidence_filename   VARCHAR(255),
    item_status         VARCHAR(50) NOT NULL DEFAULT 'collected',
    validation_notes    TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_evidence_type CHECK (evidence_type IN (
        'audit_events', 'test_results', 'artifact', 'policy'
    )),
    CONSTRAINT chk_item_status CHECK (item_status IN (
        'collected', 'validated', 'missing', 'insufficient'
    ))
);
" "Creating evidence_pack_items table"
echo ""

# Create indexes for Evidence Pack Items table
echo -e "${GREEN}=== Creating Indexes for Evidence Pack Items Table ===${NC}"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_items_pack ON evidence_pack_items(pack_id);" "Creating index on pack_id"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_items_control ON evidence_pack_items(control_id);" "Creating index on control_id"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_items_status ON evidence_pack_items(item_status);" "Creating index on item_status"
echo ""

# Create Evidence Audit Trail table
echo -e "${GREEN}=== Creating Evidence Audit Trail Table ===${NC}"
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE TABLE IF NOT EXISTS evidence_audit_trail (
    audit_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    entity_type         VARCHAR(50) NOT NULL,
    entity_id           VARCHAR(255) NOT NULL,
    action              VARCHAR(50) NOT NULL,
    actor_id            UUID NOT NULL,
    actor_role          VARCHAR(100) NOT NULL,
    timestamp           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    details             JSONB,
    ip_address          INET,
    user_agent          TEXT
);
" "Creating evidence_audit_trail table"
echo ""

# Create indexes for Evidence Audit Trail table
echo -e "${GREEN}=== Creating Indexes for Evidence Audit Trail Table ===${NC}"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_evidence_audit_entity ON evidence_audit_trail(entity_type, entity_id, timestamp);" "Creating composite index on entity"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_evidence_audit_actor ON evidence_audit_trail(actor_id, timestamp);" "Creating composite index on actor"
echo ""

# Create trigger function to prevent audit trail modifications
echo -e "${GREEN}=== Creating Audit Trail Protection Triggers ===${NC}"
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE OR REPLACE FUNCTION prevent_audit_event_modification()
RETURNS TRIGGER AS \$\$
BEGIN
    RAISE EXCEPTION 'Audit event records cannot be modified or deleted';
END;
\$\$ LANGUAGE plpgsql;
" "Creating trigger function to prevent audit modifications"

execute_sql_block "
SET search_path TO $DB_SCHEMA;

DROP TRIGGER IF EXISTS trg_evidence_audit_immutable_update ON evidence_audit_trail;
CREATE TRIGGER trg_evidence_audit_immutable_update
    BEFORE UPDATE ON evidence_audit_trail
    FOR EACH ROW EXECUTE FUNCTION prevent_audit_event_modification();
" "Creating UPDATE trigger on evidence_audit_trail"

execute_sql_block "
SET search_path TO $DB_SCHEMA;

DROP TRIGGER IF EXISTS trg_evidence_audit_immutable_delete ON evidence_audit_trail;
CREATE TRIGGER trg_evidence_audit_immutable_delete
    BEFORE DELETE ON evidence_audit_trail
    FOR EACH ROW EXECUTE FUNCTION prevent_audit_event_modification();
" "Creating DELETE trigger on evidence_audit_trail"
echo ""

# Create Waivers table
echo -e "${GREEN}=== Creating Waivers Table ===${NC}"
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE TABLE IF NOT EXISTS waivers (
    waiver_id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id           VARCHAR(255) NOT NULL,
    -- Scope fields (composite scope)
    scope_resource_type VARCHAR(100) NOT NULL,
    scope_resource_id   VARCHAR(255) NOT NULL,
    scope_action        VARCHAR(100) NOT NULL,
    scope_model_id      VARCHAR(255),
    scope_usage_type    VARCHAR(100),
    scope_classification VARCHAR(50),
    scope_region        VARCHAR(50),
    -- Lifecycle
    justification       TEXT NOT NULL,
    status              VARCHAR(50) NOT NULL DEFAULT 'requested',
    requested_by        UUID NOT NULL,
    requested_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at          TIMESTAMPTZ NOT NULL,
    max_duration_days   INT NOT NULL DEFAULT 90,
    -- Approval
    approved_by         UUID,
    approved_at         TIMESTAMPTZ,
    approval_notes      TEXT,
    approval_evidence_refs JSONB DEFAULT '[]'::jsonb,
    rejected_by         UUID,
    rejected_at         TIMESTAMPTZ,
    rejection_reason    TEXT,
    -- Cancellation tracking
    cancelled_at        TIMESTAMPTZ,
    -- Evidence references
    evidence_refs       JSONB NOT NULL DEFAULT '[]'::jsonb,
    -- Renewal tracking
    parent_waiver_id    UUID REFERENCES waivers(waiver_id),
    renewal_count       INT NOT NULL DEFAULT 0,
    -- Notification tracking
    last_notification_at TIMESTAMPTZ,
    -- Metadata
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    version             INT NOT NULL DEFAULT 1,
    -- Constraints
    CONSTRAINT chk_status CHECK (status IN (
        'requested', 'approved', 'rejected', 'cancelled', 'expired'
    )),
    CONSTRAINT chk_scope_resource_type CHECK (scope_resource_type IN (
        'connector', 'tool', 'product', 'marketplace_asset', 'export', 'agent', 'model'
    )),
    CONSTRAINT chk_expires_future CHECK (expires_at > requested_at),
    CONSTRAINT chk_max_duration CHECK (
        expires_at <= requested_at + (max_duration_days || ' days')::interval
    ),
    CONSTRAINT chk_no_self_approval CHECK (approved_by IS DISTINCT FROM requested_by),

    CONSTRAINT chk_approved_fields CHECK (
        status != 'approved'
        OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)
    ),
    CONSTRAINT chk_rejected_fields CHECK (
        status != 'rejected'
        OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL AND rejection_reason IS NOT NULL)
    )
);
" "Creating waivers table"

# Indexes for waivers
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_tenant ON waivers(tenant_id);" "Creating index idx_waivers_tenant"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_status ON waivers(status);" "Creating index idx_waivers_status"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_expires ON waivers(expires_at) WHERE status = 'approved';" "Creating partial index idx_waivers_expires"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_scope_lookup ON waivers(tenant_id, scope_resource_type, scope_resource_id, scope_action, status) WHERE status = 'approved';" "Creating partial composite index idx_waivers_scope_lookup"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_scope_model_lookup ON waivers(tenant_id, scope_resource_type, scope_resource_id, scope_model_id, scope_usage_type, status) WHERE status = 'approved';" "Creating partial composite index idx_waivers_scope_model_lookup"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_requested_by ON waivers(requested_by);" "Creating index idx_waivers_requested_by"
execute_sql "SET search_path TO $DB_SCHEMA; CREATE INDEX IF NOT EXISTS idx_waivers_parent ON waivers(parent_waiver_id) WHERE parent_waiver_id IS NOT NULL;" "Creating index idx_waivers_parent"

# Trigger/function to keep updated_at current
execute_sql_block "
SET search_path TO $DB_SCHEMA;

CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS \$\$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
\$\$ LANGUAGE plpgsql;
" "Creating set_updated_at trigger function"

execute_sql_block "
SET search_path TO $DB_SCHEMA;

DROP TRIGGER IF EXISTS trg_waivers_set_updated_at ON waivers;
CREATE TRIGGER trg_waivers_set_updated_at
    BEFORE UPDATE ON waivers
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
" "Creating updated_at trigger on waivers"


# Verify all tables were created
echo -e "${GREEN}=== Verifying Tables ===${NC}"
TABLES=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
    SET search_path TO $DB_SCHEMA;
    SELECT table_name FROM information_schema.tables 
    WHERE table_schema = '$DB_SCHEMA' 
    ORDER BY table_name;
")

echo "Tables created in schema $DB_SCHEMA:"
echo "$TABLES"
echo ""

# Count and display created objects
TABLE_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
    SELECT COUNT(*) FROM information_schema.tables 
    WHERE table_schema = '$DB_SCHEMA';
" | xargs)

INDEX_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
    SELECT COUNT(*) FROM pg_indexes 
    WHERE schemaname = '$DB_SCHEMA';
" | xargs)

TRIGGER_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
    SELECT COUNT(*) FROM pg_trigger t
    JOIN pg_class c ON t.tgrelid = c.oid
    JOIN pg_namespace n ON c.relnamespace = n.oid
    WHERE n.nspname = '$DB_SCHEMA' AND NOT t.tgisinternal;
" | xargs)

echo -e "${GREEN}=== Initialization Summary ===${NC}"
echo "✓ Tables created: $TABLE_COUNT"
echo "✓ Indexes created: $INDEX_COUNT"
echo "✓ Triggers created: $TRIGGER_COUNT"
echo ""
echo -e "${GREEN}Database initialization completed successfully!${NC}"

# Unset password
unset PGPASSWORD
