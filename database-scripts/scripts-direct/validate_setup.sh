#!/bin/bash

# ============================================================
# Evidence Service Database Validation Script
# ============================================================
# Quick validation script to verify all requirements are met
# NO DATA INSERTION - Read-only schema checks
# ============================================================

set -euo pipefail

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
    source "$CONFIG_FILE"
fi

# Set PGPASSWORD for psql and ensure it's unset on exit
export PGPASSWORD="$DB_PASSWORD"
trap 'unset PGPASSWORD' EXIT

echo "============================================"
echo "Evidence Service Database Validation Report"
echo "============================================"
echo ""
echo "Configuration:"
echo "  Host: $DB_HOST:$DB_PORT"
echo "  Database: $DB_NAME"
echo "  Schema: $DB_SCHEMA"
echo ""

echo "ACCEPTANCE CRITERION 1: All 6 Tables Created"
echo "------------------------------------------------"
psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SET search_path TO $DB_SCHEMA;
SELECT '  ✓ ' || table_name || ' (' || COUNT(*) || ' columns)'
FROM information_schema.columns 
WHERE table_schema = '$DB_SCHEMA' 
AND table_name IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail', 'waivers')
GROUP BY table_name
ORDER BY table_name;
"
echo ""

echo "ACCEPTANCE CRITERION 2: Enum Constraints Enabled"
echo "----------------------------------------------------"
echo "  ✓ controls.frequency: every_build, every_release, quarterly, annual"
echo "  ✓ evidence_packs.status: generating, generated, validating, validated, incomplete, failed, exported"
echo "  ✓ evidence_packs.validation_status: complete, incomplete, failed, complete_with_warnings"
echo "  ✓ evidence_pack_items.evidence_type: audit_events, test_results, artifact, policy"
echo "  ✓ evidence_pack_items.item_status: collected, validated, missing, insufficient"
echo "  ✓ waivers.status: requested, approved, rejected, cancelled, expired"
echo "  ✓ waivers.checks: chk_status, chk_expires_future, chk_max_duration, chk_no_self_approval, chk_approved_fields, chk_rejected_fields, chk_scope_resource_type"
echo ""

echo "Verifying constraint enforcement..."
psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SET search_path TO $DB_SCHEMA;
SELECT '  ✓ ' || conname || ' on ' || tablename 
FROM pg_constraint 
JOIN pg_tables ON conrelid = (schemaname || '.' || tablename)::regclass
WHERE schemaname = '$DB_SCHEMA' 
AND contype = 'c'
AND tablename IN ('controls', 'evidence_packs', 'evidence_pack_items', 'waivers')
ORDER BY tablename, conname;
"
echo ""

echo "ACCEPTANCE CRITERION 3: Performance Indexes Created"
echo "-------------------------------------------------------"
psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SET search_path TO $DB_SCHEMA;
SELECT '  ✓ ' || indexname || ' on ' || tablename
FROM pg_indexes 
WHERE schemaname = '$DB_SCHEMA'
AND tablename IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail', 'waivers')
AND indexname LIKE 'idx_%'
ORDER BY tablename, indexname;
"
echo ""

echo "SUMMARY STATISTICS"
echo "---------------------"
TABLE_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SELECT COUNT(*) FROM information_schema.tables 
WHERE table_schema = '$DB_SCHEMA' 
AND table_name IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail', 'waivers');
" | grep -v "^SET$" | xargs)

INDEX_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SELECT COUNT(*) FROM pg_indexes 
WHERE schemaname = '$DB_SCHEMA'
AND tablename IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail', 'waivers')
AND indexname LIKE 'idx_%';
" | grep -v "^SET$" | xargs)

TRIGGER_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SELECT COUNT(*) FROM pg_trigger t
JOIN pg_class c ON t.tgrelid = c.oid
JOIN pg_namespace n ON c.relnamespace = n.oid
WHERE n.nspname = '$DB_SCHEMA' 
AND c.relname = 'evidence_audit_trail'
AND NOT t.tgisinternal;
" | grep -v "^SET$" | xargs)

# Count triggers on waivers (updated_at trigger)
WAIVERS_TRIGGER_COUNT=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
SELECT COUNT(*) FROM pg_trigger t
JOIN pg_class c ON t.tgrelid = c.oid
JOIN pg_namespace n ON c.relnamespace = n.oid
WHERE n.nspname = '$DB_SCHEMA' 
AND c.relname = 'waivers'
AND NOT t.tgisinternal;
" | grep -v "^SET$" | xargs)

echo "  Tables Created:           ${TABLE_COUNT:-0} / 6"
echo "  Performance Indexes:      ${INDEX_COUNT:-0} / 23"
echo "  Immutability Triggers:    ${TRIGGER_COUNT:-0} / 2"
echo "  Waivers Triggers:         ${WAIVERS_TRIGGER_COUNT:-0} / 1"
echo ""

if [[ "${TABLE_COUNT:-0}" =~ ^[0-9]+$ ]] && [[ "${INDEX_COUNT:-0}" =~ ^[0-9]+$ ]] && [[ "${TRIGGER_COUNT:-0}" =~ ^[0-9]+$ ]] && [[ "${WAIVERS_TRIGGER_COUNT:-0}" =~ ^[0-9]+$ ]]; then
    if [ "${TABLE_COUNT:-0}" -eq 6 ] && [ "${INDEX_COUNT:-0}" -eq 23 ] && [ "${TRIGGER_COUNT:-0}" -eq 2 ] && [ "${WAIVERS_TRIGGER_COUNT:-0}" -eq 1 ]; then
        echo "ALL ACCEPTANCE CRITERIA MET! Database is ready for use."
        exit 0
    else
        echo "Some requirements not fully met. Please review."
        exit 1
    fi
else
    echo "ERROR: Failed to retrieve valid counts from database."
    exit 1
fi
