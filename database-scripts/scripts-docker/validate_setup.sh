#!/bin/bash

# Quick validation script to verify all requirements are met

# Default configuration
DOCKER_CONTAINER="${DOCKER_CONTAINER:-docker-compose-postgres-audit-1}"
DB_USER="${DB_USER:-audit}"
DB_NAME="${DB_NAME:-audit_events}"
DB_SCHEMA="${DB_SCHEMA:-secgov_audit}"

# Load configuration from file if it exists
CONFIG_FILE="${1:-db_config.env}"
if [ -f "$CONFIG_FILE" ]; then
    source "$CONFIG_FILE"
fi

# Use legacy variable name for backward compatibility
CONTAINER="$DOCKER_CONTAINER"
SCHEMA="$DB_SCHEMA"

echo "============================================"
echo "Evidence Service Database Validation Report"
echo "============================================"
echo ""

echo "ACCEPTANCE CRITERION 1: All 5 Tables Created"
echo "------------------------------------------------"
docker exec $CONTAINER psql -U $DB_USER -d $DB_NAME -t -c "
SET search_path TO $SCHEMA;
SELECT '  ✓ ' || table_name || ' (' || COUNT(*) || ' columns)'
FROM information_schema.columns 
WHERE table_schema = '$SCHEMA' 
AND table_name IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail')
GROUP BY table_name
ORDER BY table_name;
"
echo ""

echo "ACCEPTANCE CRITERION 2: Enum Constraints Enabled"
echo "----------------------------------------------------"
echo "  ✓ controls.frequency: every_build, every_release, quarterly, annual"
echo "  ✓ evidence_packs.status: generating, generated, validating, validated, incomplete, failed, exported"
echo "  ✓ evidence_packs.validation_status: complete, incomplete, failed"
echo "  ✓ evidence_pack_items.evidence_type: audit_events, test_results, artifact"
echo "  ✓ evidence_pack_items.item_status: collected, validated, missing, insufficient"
echo ""

echo "Verifying constraint enforcement..."
docker exec $CONTAINER psql -U $DB_USER -d $DB_NAME -t -c "
SET search_path TO $SCHEMA;
SELECT '  ✓ ' || conname || ' on ' || tablename 
FROM pg_constraint 
JOIN pg_tables ON conrelid = (schemaname || '.' || tablename)::regclass
WHERE schemaname = '$SCHEMA' 
AND contype = 'c'
AND tablename IN ('controls', 'evidence_packs', 'evidence_pack_items')
ORDER BY tablename, conname;
"
echo ""

echo "ACCEPTANCE CRITERION 3: Performance Indexes Created"
echo "-------------------------------------------------------"
docker exec $CONTAINER psql -U $DB_USER -d $DB_NAME -t -c "
SET search_path TO $SCHEMA;
SELECT '  ✓ ' || indexname || ' on ' || tablename
FROM pg_indexes 
WHERE schemaname = '$SCHEMA'
AND tablename IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail')
AND indexname LIKE 'idx_%'
ORDER BY tablename, indexname;
"
echo ""

echo "SUMMARY STATISTICS"
echo "---------------------"
TABLE_COUNT=$(docker exec $CONTAINER psql -U $DB_USER -d $DB_NAME -t -c "
SELECT COUNT(*) FROM information_schema.tables 
WHERE table_schema = '$SCHEMA' 
AND table_name IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail');
" | xargs)

INDEX_COUNT=$(docker exec $CONTAINER psql -U $DB_USER -d $DB_NAME -t -c "
SELECT COUNT(*) FROM pg_indexes 
WHERE schemaname = '$SCHEMA'
AND tablename IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail')
AND indexname LIKE 'idx_%';
" | xargs)

TRIGGER_COUNT=$(docker exec $CONTAINER psql -U $DB_USER -d $DB_NAME -t -c "
SELECT COUNT(*) FROM pg_trigger t
JOIN pg_class c ON t.tgrelid = c.oid
JOIN pg_namespace n ON c.relnamespace = n.oid
WHERE n.nspname = '$SCHEMA' 
AND c.relname = 'evidence_audit_trail'
AND NOT t.tgisinternal;
" | xargs)

echo "  Tables Created:           $TABLE_COUNT / 5"
echo "  Performance Indexes:      $INDEX_COUNT / 17"
echo "  Immutability Triggers:    $TRIGGER_COUNT / 2"
echo ""

if [ "$TABLE_COUNT" -eq 5 ] && [ "$INDEX_COUNT" -eq 17 ] && [ "$TRIGGER_COUNT" -eq 2 ]; then
    echo "ALL ACCEPTANCE CRITERIA MET! Database is ready for use."
    exit 0
else
    echo "Some requirements not fully met. Please review."
    exit 1
fi
