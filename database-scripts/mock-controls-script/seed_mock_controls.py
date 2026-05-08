"""
Seed controls catalog sample data for the controls endpoints.

"""

from __future__ import annotations

import argparse
from pathlib import PurePath
from datetime import datetime, timezone

import psycopg
from psycopg.types.json import Jsonb


DEFAULT_HOST = "localhost"
DEFAULT_PORT = 5433
DEFAULT_DB = "audit_events"
DEFAULT_USER = "audit"
DEFAULT_PASSWORD = "password"
DEFAULT_SCHEMA = "secgov_audit"


def _csv_filename(filename: str) -> str:
    name = PurePath(str(filename)).name
    if name.lower().endswith(".csv"):
        return name
    if "." in name:
        return name.rsplit(".", 1)[0]
    return name


def _audit(pattern: str, description: str, filename: str, reason_code: str = "") -> dict:
    return {
        "type": "audit_event",
        "pattern": pattern,
        "filter": {"reason_code": reason_code},
        "description": description,
        "filename": _csv_filename(filename),
    }


def _policy(path: str, filename: str, description: str) -> dict:
    """Build a required_evidence entry for a policy type."""
    return {
        "type": "policy",
        "path": path,
        "filename": filename,
        "description": description,
    }


def _control(
    control_id: str,
    title: str,
    statement: str,
    tests: list[str],
    evidence: list[dict],
    frequency: str,
    owner: str,
    control_sets: list[str],
    related: list[str] | None = None,
    enabled: bool = True,
) -> dict:
    return {
        "control_id": control_id,
        "title": title,
        "statement": statement,
        "required_tests": tests,
        "required_evidence": evidence,
        "frequency": frequency,
        "owner": owner,
        "description": f"Mock YAML-aligned control for {title}.",
        "related_controls": related or [],
        "is_active": enabled,
        "control_sets": control_sets,
    }


CONTROL_SPECS = [
    ("AC-01", "Access Control Policy", "All allow events", [], [_audit("policy.decision.made.allow", "Policy decision audit events", "allow_events")], "every_build", "AppSec", ["baseline"], [], False),
    ("AC-02", "Access Control Denials", "All deny events", [], [_audit("policy.decision.made.denied", "Policy decision audit events", "deny_events")], "every_build", "AppSec", ["baseline"], [], False),
    # POL-01: valid single policy path — agent_rules for a known agent under tenant_a.
    # OPA data path: data/v1/tenants/{tenant_id}/agent_rules/canvas-design-assistant
    # Hits GET /v1/data/data/v1/tenants/{tenant_id}/agent_rules/canvas-design-assistant
    ("POL-01", "Agent Rules Evidence Test", "Verifies that OPA agent rule data can be retrieved as policy evidence.", [], [_policy("agent_rules/canvas-design-assistant", "canvas-design-assistant.json", "OPA agent rule data for canvas-design-assistant")], "every_build", "AppSec", ["baseline"], [], True),
    # POL-02: valid single policy path — waiver data for tenant_a.
    # OPA data path: data/v1/tenants/{tenant_id}/waiver/connector_waiver
    # Hits GET /v1/data/data/v1/tenants/{tenant_id}/waiver/connector_waiver
    ("POL-02", "Connector Waiver Evidence Test", "Verifies that OPA connector waiver data can be retrieved as policy evidence.", [], [_policy("waiver/connector_waiver", "connector_waiver.json", "OPA connector waiver data for tenant")], "every_build", "AppSec", ["baseline"], [], True),
    # POL-03: multiple valid policy paths in one control — agent rules + product rules.
    ("POL-03", "Multiple Policy Evidence Test", "A control requiring multiple OPA data artifacts as policy evidence.", [], [
        _policy("agent_rules/canvas-design-assistant", "canvas-design-assistant.json", "OPA agent rule data for canvas-design-assistant"),
        _policy("product_rules/canvas", "canvas-product-rules.json", "OPA product rule data for the canvas product"),
    ], "every_build", "AppSec", ["baseline"], [], True),
    # POL-04: non-existent path — OPA returns null result, triggering 'missing' evidence status.
    # This is intentionally invalid to verify missing-evidence handling.
    ("POL-04", "Non-existent Policy Evidence Test", "A control with a required policy path that does not exist in OPA, to verify missing evidence handling.", [], [_policy("agent_rules/nonexistent-agent", "nonexistent-agent.json", "Non-existent OPA policy path")], "every_build", "AppSec", ["test-control-set"], [], True),
    # Additional POL entries for riai-sec product_rules paths
    ("POL-05", "Product Rules Marketplace Evidence Test", "Verifies that OPA product_rules marketplace data can be retrieved as policy evidence.", [], [_policy("product_rules/marketplace", "marketplace.json", "OPA product rule data for marketplace")], "every_build", "AppSec", ["riai_sec_policy_test_set"], [], True),
    ("POL-06", "Product Mapping Evidence Test", "Verifies that OPA product_mapping data can be retrieved as policy evidence.", [], [_policy("product_rules/product_mapping", "product_mapping.json", "OPA product mapping data for tenant riai-sec")], "every_build", "AppSec", ["riai_sec_policy_test_set"], [], True),
    ("POL-07", "RIAI-Sec Product Rules Evidence Test", "Verifies that OPA product_rules riai_sec data can be retrieved as policy evidence.", [], [_policy("product_rules/riai_sec", "riai_sec-product-rules.json", "OPA product rules for riai_sec tenant")], "every_build", "AppSec", ["riai_sec_policy_test_set"], [], True),
]


CONTROLS = [_control(*spec) for spec in CONTROL_SPECS]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed controls catalog sample data.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", default=DEFAULT_PORT, type=int)
    parser.add_argument("--db", default=DEFAULT_DB)
    parser.add_argument("--user", default=DEFAULT_USER)
    parser.add_argument("--password", default=DEFAULT_PASSWORD)
    parser.add_argument("--schema", default=DEFAULT_SCHEMA)
    parser.add_argument("--reset", action="store_true", help="Delete this script's sample rows before re-seeding.")
    return parser.parse_args()


def connect(args: argparse.Namespace) -> psycopg.Connection:
    return psycopg.connect(
        host=args.host,
        port=args.port,
        dbname=args.db,
        user=args.user,
        password=args.password,
        options=f"-c search_path={args.schema}",
    )


def build_mapping_id(control_id: str, control_set: str) -> str:
    return f"{control_set}-{control_id}".replace(".", "_")


def reset_seed_data(cur, schema: str) -> None:
    control_ids = [control["control_id"] for control in CONTROLS]
    mapping_ids = [build_mapping_id(control["control_id"], control_set) for control in CONTROLS for control_set in control["control_sets"]]
    cur.execute(f"DELETE FROM {schema}.controls_to_control_set WHERE id = ANY(%s)", (mapping_ids,))
    cur.execute(f"DELETE FROM {schema}.controls WHERE control_id = ANY(%s)", (control_ids,))


def upsert_controls(cur, schema: str) -> None:
    sql = f"""
        INSERT INTO {schema}.controls (
            control_id, title, statement, required_tests, required_evidence, frequency,
            owner, description, related_controls, is_active, created_at, updated_at, version
        ) VALUES (
            %(control_id)s, %(title)s, %(statement)s, %(required_tests)s, %(required_evidence)s, %(frequency)s,
            %(owner)s, %(description)s, %(related_controls)s, %(is_active)s, %(created_at)s, %(updated_at)s, %(version)s
        )
        ON CONFLICT (control_id) DO UPDATE SET
            title = EXCLUDED.title,
            statement = EXCLUDED.statement,
            required_tests = EXCLUDED.required_tests,
            required_evidence = EXCLUDED.required_evidence,
            frequency = EXCLUDED.frequency,
            owner = EXCLUDED.owner,
            description = EXCLUDED.description,
            related_controls = EXCLUDED.related_controls,
            is_active = EXCLUDED.is_active,
            updated_at = EXCLUDED.updated_at,
            version = EXCLUDED.version
    """
    now = datetime.now(timezone.utc)
    for control in CONTROLS:
        cur.execute(sql, {
            "control_id": control["control_id"],
            "title": control["title"],
            "statement": control["statement"],
            "required_tests": Jsonb(control["required_tests"]),
            "required_evidence": Jsonb(control["required_evidence"]),
            "frequency": control["frequency"],
            "owner": control["owner"],
            "description": control["description"],
            "related_controls": Jsonb(control["related_controls"]),
            "is_active": control["is_active"],
            "created_at": now,
            "updated_at": now,
            "version": 1,
        })


def upsert_control_set_mappings(cur, schema: str) -> None:
    sql = f"""
        INSERT INTO {schema}.controls_to_control_set (id, control_id, control_set)
        VALUES (%(id)s, %(control_id)s, %(control_set)s)
        ON CONFLICT (id) DO UPDATE SET
            control_id = EXCLUDED.control_id,
            control_set = EXCLUDED.control_set
    """
    for control in CONTROLS:
        for control_set in control["control_sets"]:
            cur.execute(sql, {
                "id": build_mapping_id(control["control_id"], control_set),
                "control_id": control["control_id"],
                "control_set": control_set,
            })


def print_summary() -> None:
    control_sets = sorted({control_set for control in CONTROLS for control_set in control["control_sets"]})
    print()
    print("Seeded controls catalog sample data.")
    print(f"Total controls: {len(CONTROLS)}")
    print(f"Control sets: {', '.join(control_sets)}")

def main() -> None:
    args = parse_args()

    print(f"Connecting to {args.user}@{args.host}:{args.port}/{args.db} (schema={args.schema})")
    try:
        with connect(args) as conn:
            with conn.cursor() as cur:
                if args.reset:
                    reset_seed_data(cur, args.schema)
                    print("Deleted prior sample controls and mappings.")
                upsert_controls(cur, args.schema)
                upsert_control_set_mappings(cur, args.schema)
            conn.commit()
    except psycopg.OperationalError as exc:
        print(f"Connection failed: {exc}")
        raise SystemExit(1) from exc

    print_summary()


if __name__ == "__main__":
    main()
