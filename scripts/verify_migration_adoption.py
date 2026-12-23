"""Read-only evidence collector for Appex migration adoption review.

This script never imports the Flask application or executes Alembic migrations.
Database inspection requires --inspect and an exact expected database name.
It opens a PostgreSQL READ ONLY transaction and performs catalog/data SELECTs.
It does not stamp, migrate, repair, or modify database objects or rows.
"""

import argparse
import ast
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ROOT / "migrations" / "versions"

EXPECTED_REVISIONS = (
    "p6_prod_base_01",
    "p6_loan_repay_01",
    "p6_loan_app_01",
    "p7_subscription_01",
    "p7_billing_01",
    "p7_audit_01",
    "p8_integration_01",
    "p8_payment_recon_01",
    "p8_payroll_disb_01",
    "p9_partner_audit_01",
    "p9_partner_consent_01",
    "p9_partner_review_01",
    "p10_payroll_currency_01",
    "p10_journal_foundation_01",
    "p10_payroll_journal_source_01",
    "p10_partner_review_rejection_01",
    "p10_partner_reason_100_01",
    "p11_accounting_calendar_01",
    "p11_journal_period_fk_01",
    "p11_accounting_detail_01",
)

KEY_COLUMNS = {
    "journal_entry": (
        "id", "company_id", "journal_number", "journal_date",
        "accounting_period_id", "currency", "source_type", "source_id",
        "status", "created_by_id", "posted_by_id", "posted_at",
        "reversal_of_id", "created_at",
    ),
    "financial_year": (
        "id", "company_id", "name", "start_date", "end_date",
        "status", "created_at", "closed_at", "closed_by_id",
    ),
    "accounting_period": (
        "id", "company_id", "financial_year_id", "period_number",
        "name", "start_date", "end_date", "status", "created_at",
        "closed_at", "closed_by_id",
    ),
    "accounting_period_event": (
        "id", "company_id", "financial_year_id", "accounting_period_id",
        "event_type", "performed_by_id", "performed_at", "reason",
    ),
    "account": (
        "id", "company_id", "account_code", "name", "account_type",
        "normal_balance", "parent_id", "system_code", "is_active",
        "allow_manual_posting", "created_at",
    ),
    "journal_line": (
        "id", "company_id", "journal_entry_id", "account_id",
        "line_number", "description", "debit", "credit",
    ),
    "journal_audit_event": (
        "id", "company_id", "journal_entry_id", "event_type",
        "performed_by_id", "performed_at", "reason", "details",
    ),
}



# Source-reviewed table provenance. This records where each table is created
# and later altered; it does not claim complete structural verification.
# "provenance_only" means full column/constraint/index coverage is not encoded.
# "key_columns_only" means only the existing KEY_COLUMNS subset is represented.
_TABLE_PROVENANCE = (
    ("client_referral", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("company", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("company_subscription", "p7_subscription_01", "20261113_subscription_foundation.py", (), "provenance_only"),
    ("employee", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("employee_invitation", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("loan_application", "p6_prod_base_01", "20261113_production_schema_baseline.py", ("p6_loan_app_01",), "provenance_only"),
    ("loan_product", "p6_prod_base_01", "20261113_production_schema_baseline.py", ("p6_loan_app_01",), "provenance_only"),
    ("loan_repayment", "p6_prod_base_01", "20261113_production_schema_baseline.py", ("p6_loan_repay_01",), "provenance_only"),
    ("payroll_input", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("payroll_run", "p6_prod_base_01", "20261113_production_schema_baseline.py", ("p10_payroll_currency_01",), "provenance_only"),
    ("payslip", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("sales_lead", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("subscription_plan", "p7_subscription_01", "20261113_subscription_foundation.py", (), "provenance_only"),
    ("user", "p6_prod_base_01", "20261113_production_schema_baseline.py", (), "provenance_only"),
    ("subscription_invoice", "p7_billing_01", "20261114_subscription_billing_foundation.py", (), "provenance_only"),
    ("subscription_invoice_item", "p7_billing_01", "20261114_subscription_billing_foundation.py", (), "provenance_only"),
    ("subscription_payment", "p7_billing_01", "20261114_subscription_billing_foundation.py", (), "provenance_only"),
    ("platform_audit_log", "p7_audit_01", "20261114_platform_audit_log.py", (), "provenance_only"),
    ("integration_provider", "p8_integration_01", "20261114_integration_foundation.py", (), "provenance_only"),
    ("company_integration", "p8_integration_01", "20261114_integration_foundation.py", (), "provenance_only"),
    ("integration_event", "p8_integration_01", "20261114_integration_foundation.py", (), "provenance_only"),
    ("payment_reconciliation", "p8_payment_recon_01", "20261115_payment_reconciliation.py", (), "provenance_only"),
    ("payroll_disbursement_batch", "p8_payroll_disb_01", "20261115_payroll_disbursement.py", (), "provenance_only"),
    ("payroll_disbursement_instruction", "p8_payroll_disb_01", "20261115_payroll_disbursement.py", (), "provenance_only"),
    ("partner_service_audit_log", "p9_partner_audit_01", "20261115_partner_service_audit.py", (), "provenance_only"),
    ("partner_service_consent", "p9_partner_consent_01", "20261115_partner_service_consent.py", (), "provenance_only"),
    ("partner_service_consent_event", "p9_partner_consent_01", "20261115_partner_service_consent.py", (), "provenance_only"),
    ("partner_service_request_review", "p9_partner_review_01", "20261115_partner_service_review.py", ("p10_partner_review_rejection_01",), "provenance_only"),
    ("partner_service_request_review_event", "p9_partner_review_01", "20261115_partner_service_review.py", ("p10_partner_review_rejection_01", "p10_partner_reason_100_01"), "provenance_only"),
    ("journal_entry", "p10_journal_foundation_01", "20261118_journal_foundation.py", ("p10_payroll_journal_source_01", "p11_journal_period_fk_01"), "key_columns_only"),
    ("financial_year", "p11_accounting_calendar_01", "20261119_p11_accounting_calendar.py", (), "key_columns_only"),
    ("accounting_period", "p11_accounting_calendar_01", "20261119_p11_accounting_calendar.py", (), "key_columns_only"),
    ("accounting_period_event", "p11_accounting_calendar_01", "20261119_p11_accounting_calendar.py", (), "key_columns_only"),
    ("account", "p11_accounting_detail_01", "20261121_p11_accounting_detail_tables.py", (), "key_columns_only"),
    ("journal_line", "p11_accounting_detail_01", "20261121_p11_accounting_detail_tables.py", (), "key_columns_only"),
    ("journal_audit_event", "p11_accounting_detail_01", "20261121_p11_accounting_detail_tables.py", (), "key_columns_only"),
)

EXPECTED_SCHEMA_MANIFEST = {
    table: {
        "introduced_in": revision,
        "source_file": source_file,
        "altered_by": altered_by,
        "column_coverage": coverage,
        "verified_key_columns": KEY_COLUMNS.get(table, ()),
    }
    for table, revision, source_file, altered_by, coverage in _TABLE_PROVENANCE
}

# Compatibility view retained for existing inspection/reporting code.
EXPECTED_TABLES = tuple(item[0] for item in _TABLE_PROVENANCE)

# Explicitly reviewed nullability facts from the migration chain.
# These describe the intended migration schema, not the live database.
VERIFIED_COLUMN_FACTS = {
    ("user", "role"): {"nullable": False, "source_revision": "p6_prod_base_01"},
    ("employee", "employee_number"): {"nullable": False, "source_revision": "p6_prod_base_01"},
    ("payroll_run", "pay_period"): {"nullable": False, "source_revision": "p6_prod_base_01"},
    ("payslip", "payroll_run_id"): {"nullable": True, "source_revision": "p6_prod_base_01"},
    ("loan_repayment", "balance_before"): {"nullable": True, "source_revision": "p6_loan_repay_01"},
    ("loan_repayment", "balance_after"): {"nullable": True, "source_revision": "p6_loan_repay_01"},
    ("loan_repayment", "payment_number"): {"nullable": True, "source_revision": "p6_loan_repay_01"},
    ("loan_repayment", "source"): {"nullable": True, "source_revision": "p6_loan_repay_01"},
    ("payroll_run", "currency"): {"nullable": True, "source_revision": "p10_payroll_currency_01"},
    ("journal_entry", "accounting_period_id"): {"nullable": True, "source_revision": "p10_journal_foundation_01"},
}

# Selected partial unique indexes with source-inspected predicates.
# This is intentionally not represented as a complete index manifest.
VERIFIED_PARTIAL_INDEX_FACTS = (
    {
        "table": "company",
        "name": "ix_company_referral_code_unique",
        "unique": True,
        "predicate": "referral_code IS NOT NULL",
        "source_revision": "p6_prod_base_01",
    },
    {
        "table": "employee",
        "name": "ix_employee_user_id_unique",
        "unique": True,
        "predicate": "user_id IS NOT NULL",
        "source_revision": "p6_prod_base_01",
    },
    {
        "table": "journal_entry",
        "name": "uq_journal_payroll_source",
        "unique": True,
        "predicate": "source_type = 'payroll' AND source_id IS NOT NULL",
        "source_revision": "p10_payroll_journal_source_01",
    },
)



def migration_graph(directory=VERSIONS):
    """Read revision metadata using AST; never import migration modules."""
    revisions = []
    for path in sorted(Path(directory).glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as exc:
            raise ValueError(f"Cannot parse migration source {path.name}: {exc}") from exc

        values = {}
        for node in tree.body:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value_node = node.value
            for target in targets:
                if isinstance(target, ast.Name) and target.id in {
                    "revision", "down_revision"
                }:
                    try:
                        values[target.id] = ast.literal_eval(value_node)
                    except (ValueError, TypeError):
                        raise ValueError(
                            f"Non-literal {target.id} in {path.name}"
                        )

        if "revision" in values:
            revisions.append({
                "file": path.name,
                "revision": values["revision"],
                "down_revision": values.get("down_revision"),
            })

    ids = [item["revision"] for item in revisions]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate migration revision IDs detected.")

    known = set(ids)
    for item in revisions:
        parent = item["down_revision"]
        if isinstance(parent, (tuple, list)):
            raise ValueError(
                f"Branch/merge migration requires manual review: {item['file']}"
            )
        if parent is not None and parent not in known:
            raise ValueError(
                f"Missing parent revision {parent!r} for {item['file']}"
            )

    heads = [
        item["revision"] for item in revisions
        if item["revision"] not in {
            entry["down_revision"] for entry in revisions
        }
    ]
    roots = [item["revision"] for item in revisions if item["down_revision"] is None]

    actual_order = []
    by_parent = {item["down_revision"]: item for item in revisions}
    if len(roots) == 1 and len(heads) == 1:
        current = roots[0]
        while current is not None:
            actual_order.append(current)
            child = by_parent.get(current)
            current = child["revision"] if child else None

    return {
        "count": len(revisions),
        "roots": roots,
        "heads": heads,
        "linear": len(actual_order) == len(revisions),
        "actual_order": actual_order,
        "expected_order_matches": tuple(actual_order) == EXPECTED_REVISIONS,
        "files": revisions,
    }


def validate_target_database(database_url, expected_database, expected_host):
    """Validate the URL database name before opening a connection."""
    if not database_url:
        raise ValueError("DATABASE_URL is not set.")
    if not expected_database or not expected_database.strip():
        raise ValueError(
            "APPEX_MIGRATION_VERIFY_EXPECTED_DATABASE must be set."
        )

    if not expected_host or not expected_host.strip():
        raise ValueError("APPEX_MIGRATION_VERIFY_EXPECTED_HOST must be set.")

    from psycopg.conninfo import conninfo_to_dict

    normalized = database_url
    if normalized.startswith("postgres://"):
        normalized = "postgresql://" + normalized[len("postgres://"):]

    details = conninfo_to_dict(normalized)
    actual_database = details.get("dbname")
    actual_host = details.get("host")
    if actual_database != expected_database:
        raise ValueError(
            "DATABASE_URL database name does not match the explicitly "
            "expected database. Refusing to connect."
        )
    if actual_host != expected_host:
        raise ValueError("DATABASE_URL host does not match the explicitly expected host. Refusing to connect.")
    return normalized


def _fetch_dicts(cursor):
    names = [item.name for item in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def inspect_database(connection, expected_database):
    """Collect read-only catalog evidence and selected data-integrity counts."""
    report = {
        "identity": {},
        "tables": [],
        "columns": [],
        "constraints": [],
        "indexes": [],
        "sequences": [],
        "alembic_version": None,
        "data_checks": {},
        "warnings": [
            "Catalog similarity does not prove migration history.",
            "This report is evidence only; it does not authorize stamping or upgrades.",
            "Migration-specific business/data review may still be required.",
        ],
    }

    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT current_database() AS database_name,
                   current_user AS database_user,
                   current_schema() AS schema_name,
                   current_setting('server_version') AS server_version,
                   current_setting('transaction_read_only') AS read_only
            """
        )
        report["identity"] = _fetch_dicts(cur)[0]

        if report["identity"]["read_only"] != "on":
            raise RuntimeError("Connection is not in a READ ONLY transaction.")
        if report["identity"]["database_name"] != expected_database:
            raise RuntimeError(
                "Connected database does not match the explicitly expected "
                "database; refusing inspection."
            )
        if report["identity"]["schema_name"] != "public":
            raise RuntimeError(
                "Current schema is not public; stop for manual review."
            )

        cur.execute(
            """
            SELECT tablename
            FROM pg_catalog.pg_tables
            WHERE schemaname = current_schema()
            ORDER BY tablename
            """
        )
        report["tables"] = [row[0] for row in cur.fetchall()]
        present = set(report["tables"])

        cur.execute(
            """
            SELECT table_name, column_name, data_type, udt_name,
                   character_maximum_length, numeric_precision,
                   numeric_scale, is_nullable, column_default
            FROM information_schema.columns
            WHERE table_schema = current_schema()
            ORDER BY table_name, ordinal_position
            """
        )
        report["columns"] = _fetch_dicts(cur)

        cur.execute(
            """
            SELECT t.relname AS table_name, c.conname AS constraint_name,
                   c.contype AS constraint_type,
                   pg_get_constraintdef(c.oid, true) AS definition,
                   c.convalidated AS validated
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname = current_schema()
            ORDER BY t.relname, c.conname
            """
        )
        report["constraints"] = _fetch_dicts(cur)

        cur.execute(
            """
            SELECT tablename, indexname, indexdef
            FROM pg_indexes
            WHERE schemaname = current_schema()
            ORDER BY tablename, indexname
            """
        )
        report["indexes"] = _fetch_dicts(cur)

        cur.execute(
            """
            SELECT sequencename
            FROM pg_sequences
            WHERE schemaname = current_schema()
            ORDER BY sequencename
            """
        )
        report["sequences"] = [row[0] for row in cur.fetchall()]

        if "alembic_version" in present:
            cur.execute("SELECT version_num FROM public.alembic_version ORDER BY version_num")
            report["alembic_version"] = [row[0] for row in cur.fetchall()]

        column_map = {}
        for item in report["columns"]:
            column_map.setdefault(item["table_name"], set()).add(
                item["column_name"]
            )

        report["missing_expected_tables"] = sorted(
            set(EXPECTED_TABLES) - present
        )
        report["missing_key_columns"] = {}
        for table, required in KEY_COLUMNS.items():
            if table in present:
                missing = sorted(set(required) - column_map.get(table, set()))
                if missing:
                    report["missing_key_columns"][table] = missing
            else:
                report["missing_key_columns"][table] = list(required)

        # Data checks are SELECT-only and run only when their prerequisites exist.
        if {
            "journal_entry", "payroll_run"
        }.issubset(present) and {
            "id", "company_id", "source_type", "source_id"
        }.issubset(column_map.get("journal_entry", set())) and {
            "id", "company_id"
        }.issubset(column_map.get("payroll_run", set())):

            cur.execute(
                """
                SELECT COUNT(*) FROM public.journal_entry
                WHERE lower(source_type) ~ '^[[:space:]]*payroll[[:space:]]*$'
                  AND source_type <> 'payroll'
                """
            )
            noncanonical = cur.fetchone()[0]

            cur.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT company_id, source_id
                    FROM public.journal_entry
                    WHERE source_type = 'payroll' AND source_id IS NOT NULL
                    GROUP BY company_id, source_id
                    HAVING COUNT(*) > 1
                ) duplicates
                """
            )
            duplicates = cur.fetchone()[0]

            cur.execute(
                """
                SELECT COUNT(*)
                FROM public.journal_entry je
                LEFT JOIN public.payroll_run pr
                  ON pr.id = je.source_id AND pr.company_id = je.company_id
                WHERE je.source_type = 'payroll'
                  AND je.source_id IS NOT NULL
                  AND pr.id IS NULL
                """
            )
            orphans = cur.fetchone()[0]

            report["data_checks"]["payroll_journal_sources"] = {
                "noncanonical_source_type_rows": noncanonical,
                "duplicate_company_source_groups": duplicates,
                "orphan_or_cross_company_references": orphans,
            }
        else:
            report["data_checks"]["payroll_journal_sources"] = (
                "NOT RUN: required tables or columns are missing."
            )

        if {
            "journal_entry", "accounting_period"
        }.issubset(present) and {
            "company_id", "accounting_period_id"
        }.issubset(column_map.get("journal_entry", set())) and {
            "company_id", "id"
        }.issubset(column_map.get("accounting_period", set())):

            cur.execute(
                """
                SELECT COUNT(*)
                FROM public.journal_entry j
                LEFT JOIN public.accounting_period p
                  ON p.company_id = j.company_id
                 AND p.id = j.accounting_period_id
                WHERE j.accounting_period_id IS NOT NULL
                  AND p.id IS NULL
                """
            )
            report["data_checks"]["journal_period_orphans"] = cur.fetchone()[0]
        else:
            report["data_checks"]["journal_period_orphans"] = (
                "NOT RUN: required tables or columns are missing."
            )

        if "partner_service_request_review_event" in present and {
            "reason_code"
        }.issubset(column_map.get("partner_service_request_review_event", set())):
            cur.execute(
                """
                SELECT COUNT(*)
                FROM public.partner_service_request_review_event
                WHERE reason_code IS NOT NULL AND length(reason_code) > 80
                """
            )
            report["data_checks"]["partner_reason_codes_over_80"] = cur.fetchone()[0]

    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inspect",
        action="store_true",
        help="perform explicit read-only PostgreSQL inspection",
    )
    args = parser.parse_args(argv)

    try:
        graph = migration_graph()
        print("MIGRATION SOURCE GRAPH")
        print(json.dumps(graph, indent=2, default=str))
        if not graph["linear"] or not graph["expected_order_matches"]:
            print("SOURCE GRAPH STATUS: REVIEW REQUIRED")
            print(
                "DATABASE INSPECTION BLOCKED: migration source graph "
                "requires manual review."
            )
            return 2
        else:
            print("SOURCE GRAPH STATUS: VERIFIED")

        if not args.inspect:
            print(
                "DATABASE STATUS: NOT INSPECTED. Re-run with --inspect "
                "only after separately approving a read-only Preview inspection."
            )
            return 0

        database_url = os.environ.get("DATABASE_URL")
        expected_database = os.environ.get(
            "APPEX_MIGRATION_VERIFY_EXPECTED_DATABASE"
        )
        expected_host = os.environ.get("APPEX_MIGRATION_VERIFY_EXPECTED_HOST")
        normalized_url = validate_target_database(
            database_url, expected_database, expected_host
        )

        import psycopg

        connection = psycopg.connect(normalized_url, autocommit=True)
        try:
            connection.execute("BEGIN TRANSACTION READ ONLY")
            connection.execute("SET LOCAL statement_timeout = '30s'")
            report = inspect_database(connection, expected_database)
            print("DATABASE INSPECTION REPORT")
            print(json.dumps(report, indent=2, default=str))
        finally:
            try:
                if not connection.closed:
                    connection.execute("ROLLBACK")
            finally:
                connection.close()

        print(
            "DATABASE STATUS: READ-ONLY EVIDENCE COLLECTED. "
            "No adoption decision has been made."
        )
        return 0

    except Exception as exc:
        # Exception messages may contain connection strings or credentials.
        print(
            f"VERIFIER STOPPED: {type(exc).__name__}: "
            "Details withheld to protect credentials.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
