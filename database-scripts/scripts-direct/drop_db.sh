#!/bin/bash

# ============================================================
# Evidence Service Database Drop Script
# ============================================================
# This script drops all tables in the Evidence Service schema
# Use with caution - this will delete all data!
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
echo -e "${RED}=== WARNING: Database Drop Operation ===${NC}"
echo "This will drop all tables in schema: $DB_SCHEMA"
echo "Host: $DB_HOST"
echo "Port: $DB_PORT"
echo "Database: $DB_NAME"
echo ""

# Confirmation prompt
read -p "Are you sure you want to drop all tables? (yes/no): " -r
if [[ ! $REPLY =~ ^yes$ ]]; then
    echo "Operation cancelled."
    exit 0
fi

# Set PGPASSWORD for psql
export PGPASSWORD="$DB_PASSWORD"

# Function to execute SQL
execute_sql() {
    local sql="$1"
    local description="$2"
    
    echo -e "${YELLOW}$description${NC}"
    if psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "$sql" > /dev/null 2>&1; then
        echo -e "${GREEN}✓ Success${NC}"
        return 0
    else
        echo -e "${RED}✗ Failed (may not exist)${NC}"
        return 0  # Continue even if table doesn't exist
    fi
}

# Test database connection
echo -e "${GREEN}=== Testing Database Connection ===${NC}"
if ! psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -c "SELECT 1;" > /dev/null 2>&1; then
    echo -e "${RED}Failed to connect to database${NC}"
    exit 1
fi
echo -e "${GREEN}✓ Database connection successful${NC}"
echo ""

# Drop tables in correct order (respecting foreign key dependencies)
echo -e "${GREEN}=== Dropping Tables ===${NC}"

execute_sql "SET search_path TO $DB_SCHEMA; DROP TABLE IF EXISTS evidence_pack_items CASCADE;" "Dropping evidence_pack_items table"
execute_sql "SET search_path TO $DB_SCHEMA; DROP TABLE IF EXISTS evidence_packs CASCADE;" "Dropping evidence_packs table"
execute_sql "SET search_path TO $DB_SCHEMA; DROP TABLE IF EXISTS controls_to_control_set CASCADE;" "Dropping controls_to_control_set table"
execute_sql "SET search_path TO $DB_SCHEMA; DROP TABLE IF EXISTS controls CASCADE;" "Dropping controls table"
execute_sql "SET search_path TO $DB_SCHEMA; DROP TABLE IF EXISTS evidence_audit_trail CASCADE;" "Dropping evidence_audit_trail table"

echo ""

# Drop the trigger function
echo -e "${GREEN}=== Dropping Functions ===${NC}"
execute_sql "SET search_path TO $DB_SCHEMA; DROP FUNCTION IF EXISTS prevent_audit_event_modification() CASCADE;" "Dropping prevent_audit_event_modification function"

echo ""

# Verify all tables were dropped
REMAINING_TABLES=$(psql -h "$DB_HOST" -p "$DB_PORT" -U "$DB_USER" -d "$DB_NAME" -t -c "
    SELECT COUNT(*) FROM information_schema.tables 
    WHERE table_schema = '$DB_SCHEMA'
    AND table_name IN ('controls', 'controls_to_control_set', 'evidence_packs', 'evidence_pack_items', 'evidence_audit_trail');
" | grep -v "^SET$" | xargs)

echo -e "${GREEN}=== Drop Operation Summary ===${NC}"
echo "Remaining Evidence Service tables in schema $DB_SCHEMA: $REMAINING_TABLES"

if [ "$REMAINING_TABLES" -eq 0 ] 2>/dev/null; then
    echo -e "${GREEN}✓ All Evidence Service tables dropped successfully${NC}"
else
    echo -e "${YELLOW}⚠ Some tables may still exist or verification had issues${NC}"
fi

# Unset password
unset PGPASSWORD
