"""Source-only tests for the read-only migration adoption verifier."""

import builtins
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "verify_migration_adoption.py"
)

spec = importlib.util.spec_from_file_location(
    "migration_adoption_verifier_under_test", SCRIPT
)
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class MigrationGraphTests(unittest.TestCase):
    def test_repository_revision_chain_is_linear_and_expected(self):
        graph = verifier.migration_graph()
        self.assertTrue(graph["linear"])
        self.assertTrue(graph["expected_order_matches"])
        self.assertEqual(graph["count"], 20)
        self.assertEqual(len(graph["heads"]), 1)
        self.assertEqual(len(graph["roots"]), 1)

    def test_duplicate_revision_ids_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "a.py").write_text(
                "revision = 'same'\ndown_revision = None\n"
            )
            Path(directory, "b.py").write_text(
                "revision = 'same'\ndown_revision = None\n"
            )
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                verifier.migration_graph(directory)

    def test_missing_parent_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "a.py").write_text(
                "revision = 'child'\ndown_revision = 'missing'\n"
            )
            with self.assertRaisesRegex(ValueError, "Missing parent"):
                verifier.migration_graph(directory)

    def test_branch_migration_is_rejected_for_manual_review(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "a.py").write_text(
                "revision = 'root'\ndown_revision = None\n"
            )
            Path(directory, "b.py").write_text(
                "revision = 'merge'\ndown_revision = ('root', 'other')\n"
            )
            with self.assertRaisesRegex(ValueError, "Branch/merge"):
                verifier.migration_graph(directory)

    def test_nonliteral_revision_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "a.py").write_text(
                "revision = make_revision()\ndown_revision = None\n"
            )
            with self.assertRaisesRegex(ValueError, "Non-literal"):
                verifier.migration_graph(directory)


class ConnectionSafetyTests(unittest.TestCase):
    def test_missing_database_url_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "DATABASE_URL"):
            verifier.validate_target_database(None, "expected_db", "localhost")

    def test_missing_expected_database_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "EXPECTED_DATABASE"):
            verifier.validate_target_database(
                "postgresql://user:secret@localhost/db", None, "localhost"
            )

    def test_mismatched_database_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "does not match"):
            verifier.validate_target_database(
                "postgresql://user:secret@localhost/other_db",
                "expected_db",
                "localhost",
            )

    def test_postgres_legacy_scheme_is_normalized(self):
        result = verifier.validate_target_database(
            "postgres://user:secret@localhost/expected_db",
            "expected_db",
            "localhost",
        )
        self.assertTrue(result.startswith("postgresql://"))

    def test_connection_failure_does_not_disclose_credentials(self):
        password = "test-only-password"
        database_url = (
            f"postgresql://test_user:{password}@localhost/expected_db"
        )

        fake_psycopg = types.ModuleType("psycopg")

        def fail_connection(url, autocommit):
            raise RuntimeError(
                f"connection failed for {url}; password={password}"
            )

        fake_psycopg.connect = fail_connection

        graph = {
            "linear": True,
            "expected_order_matches": True,
        }

        stderr = io.StringIO()
        real_import = builtins.__import__

        def import_with_fake_psycopg(
            name, globals=None, locals=None, fromlist=(), level=0
        ):
            if name == "psycopg":
                return fake_psycopg
            return real_import(name, globals, locals, fromlist, level)

        with (
            mock.patch.dict(
                os.environ,
                {
                    "DATABASE_URL": database_url,
                    "APPEX_MIGRATION_VERIFY_EXPECTED_DATABASE": "expected_db",
                    "APPEX_MIGRATION_VERIFY_EXPECTED_HOST": "localhost",
                },
            ),
            mock.patch(
                "builtins.__import__",
                side_effect=import_with_fake_psycopg,
            ),
            mock.patch.object(verifier, "migration_graph", return_value=graph),
            contextlib.redirect_stderr(stderr),
        ):
            exit_code = verifier.main(["--inspect"])

        diagnostic = stderr.getvalue()

        self.assertEqual(exit_code, 2)
        self.assertIn("RuntimeError", diagnostic)
        self.assertIn("Details withheld to protect credentials", diagnostic)
        self.assertNotIn(password, diagnostic)
        self.assertNotIn(database_url, diagnostic)

    def test_expected_manifest_contains_accounting_objects(self):
        self.assertIn("journal_entry", verifier.EXPECTED_TABLES)
        self.assertIn("financial_year", verifier.EXPECTED_TABLES)
        self.assertIn("journal_line", verifier.EXPECTED_TABLES)
        self.assertIn("accounting_period_event", verifier.EXPECTED_TABLES)


    def test_inspection_sql_has_safe_literals(self):
        import inspect
        sql_source = inspect.getsource(verifier.inspect_database)
        quote = chr(39)
        module_source = inspect.getsource(verifier)
        self.assertIn("SET LOCAL statement_timeout = " + quote + "30s" + quote, module_source)
        self.assertIn("current_setting(" + quote + "server_version" + quote + ")", sql_source)
        self.assertIn("current_setting(" + quote + "transaction_read_only" + quote + ")", sql_source)
        self.assertIn("source_type <> " + quote + "payroll" + quote, sql_source)
        self.assertIn("source_type = " + quote + "payroll" + quote, sql_source)
        self.assertIn("public.journal_entry", sql_source)
        self.assertIn("public.payroll_run", sql_source)
        self.assertIn("public.accounting_period", sql_source)
        self.assertIn("public.alembic_version", sql_source)

    def test_inspection_refuses_non_read_only_transaction(self):
        from types import SimpleNamespace

        class FakeCursor:
            description = [
                SimpleNamespace(name=name)
                for name in (
                    "database_name", "database_user", "schema_name",
                    "server_version", "read_only"
                )
            ]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query):
                self.query = query

            def fetchall(self):
                return [("test_db", "test_user", "public", "17", "off")]

        class FakeConnection:
            def cursor(self):
                return FakeCursor()

        with self.assertRaisesRegex(RuntimeError, "READ ONLY"):
            verifier.inspect_database(FakeConnection(), "test_db")


    def test_connected_database_identity_mismatch_is_rejected(self):
        from types import SimpleNamespace

        class FakeCursor:
            description = [
                SimpleNamespace(name=name)
                for name in (
                    "database_name", "database_user", "schema_name",
                    "server_version", "read_only"
                )
            ]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query):
                self.query = query

            def fetchall(self):
                return [
                    ("unexpected_db", "test_user", "public", "17", "on")
                ]

        class FakeConnection:
            def cursor(self):
                return FakeCursor()

        with self.assertRaisesRegex(
            RuntimeError, "does not match the explicitly expected database"
        ):
            verifier.inspect_database(FakeConnection(), "expected_db")

    def _inspect_with_journal_entry_columns(self, column_names):
        class FakeCursor:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, query):
                self.query = query

            def fetchall(self):
                if "pg_catalog.pg_tables" in self.query:
                    return [("journal_entry",)]
                if "FROM pg_sequences" in self.query:
                    return []
                return []

        class FakeConnection:
            def cursor(self):
                return FakeCursor()

        column_rows = [
            {"table_name": "journal_entry", "column_name": column}
            for column in column_names
        ]

        with mock.patch.object(
            verifier,
            "_fetch_dicts",
            side_effect=[
                [{
                    "database_name": "test_db",
                    "database_user": "test_user",
                    "schema_name": "public",
                    "server_version": "17",
                    "read_only": "on",
                }],
                column_rows,
                [],
                [],
            ],
        ):
            return verifier.inspect_database(FakeConnection(), "test_db")

    def test_existing_table_with_all_required_key_columns_reports_none(self):
        report = self._inspect_with_journal_entry_columns(
            verifier.KEY_COLUMNS["journal_entry"]
        )
        self.assertNotIn("journal_entry", report["missing_key_columns"])

    def test_existing_table_reports_only_absent_required_key_columns(self):
        required = verifier.KEY_COLUMNS["journal_entry"]
        omitted = required[-1]

        report = self._inspect_with_journal_entry_columns(required[:-1])

        self.assertEqual(
            report["missing_key_columns"]["journal_entry"],
            [omitted],
        )

    def test_expected_host_is_required(self):
        with self.assertRaisesRegex(ValueError, "EXPECTED_HOST"):
            verifier.validate_target_database(
                "postgresql://user:secret@localhost/expected_db",
                "expected_db",
                None,
            )

    def test_mismatched_host_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "host does not match"):
            verifier.validate_target_database(
                "postgresql://user:secret@localhost/expected_db",
                "expected_db",
                "another-host.example.invalid",
            )


    def test_manifest_has_provenance_for_all_expected_tables(self):
        manifest = verifier.EXPECTED_SCHEMA_MANIFEST
        self.assertEqual(set(manifest), set(verifier.EXPECTED_TABLES))
        self.assertEqual(len(manifest), 36)
        for table, entry in manifest.items():
            self.assertIn(entry["introduced_in"], verifier.EXPECTED_REVISIONS)
            self.assertTrue(
                (verifier.VERSIONS / entry["source_file"]).is_file(),
                msg=f"Missing migration source for {table}",
            )
            self.assertIn(
                entry["column_coverage"],
                {"provenance_only", "key_columns_only"},
            )

    def test_manifest_tracks_later_schema_alterations(self):
        manifest = verifier.EXPECTED_SCHEMA_MANIFEST
        self.assertIn("p10_payroll_currency_01", manifest["payroll_run"]["altered_by"])
        self.assertIn("p10_payroll_journal_source_01", manifest["journal_entry"]["altered_by"])
        self.assertIn("p11_journal_period_fk_01", manifest["journal_entry"]["altered_by"])
        self.assertIn("p10_partner_review_rejection_01", manifest["partner_service_request_review"]["altered_by"])
        self.assertIn("p10_partner_reason_100_01", manifest["partner_service_request_review_event"]["altered_by"])

    def test_manifest_does_not_overstate_column_coverage(self):
        manifest = verifier.EXPECTED_SCHEMA_MANIFEST
        self.assertEqual(manifest["company"]["column_coverage"], "provenance_only")
        self.assertEqual(manifest["journal_entry"]["column_coverage"], "key_columns_only")
        self.assertEqual(
            set(manifest["journal_entry"]["verified_key_columns"]),
            set(verifier.KEY_COLUMNS["journal_entry"]),
        )

    def test_verified_column_facts_preserve_historical_nullability(self):
        facts = verifier.VERIFIED_COLUMN_FACTS
        self.assertIs(facts[("user", "role")]["nullable"], False)
        self.assertIs(facts[("employee", "employee_number")]["nullable"], False)
        self.assertIs(facts[("payroll_run", "pay_period")]["nullable"], False)
        self.assertIs(facts[("payslip", "payroll_run_id")]["nullable"], True)
        self.assertIs(facts[("loan_repayment", "balance_before")]["nullable"], True)
        self.assertIs(facts[("payroll_run", "currency")]["nullable"], True)

    def test_partial_index_facts_preserve_predicates(self):
        facts = {item["name"]: item for item in verifier.VERIFIED_PARTIAL_INDEX_FACTS}
        self.assertEqual(facts["ix_company_referral_code_unique"]["predicate"], "referral_code IS NOT NULL")
        self.assertEqual(facts["ix_employee_user_id_unique"]["predicate"], "user_id IS NOT NULL")
        self.assertEqual(
            facts["uq_journal_payroll_source"]["predicate"],
            "source_type = 'payroll' AND source_id IS NOT NULL",
        )



    def test_noncanonical_payroll_source_check_covers_whitespace(self):
        import inspect

        sql_source = inspect.getsource(verifier.inspect_database)
        self.assertIn(
            "lower(source_type) ~ '^[[:space:]]*payroll[[:space:]]*$'",
            sql_source,
        )
        self.assertNotIn("lower(btrim(source_type))", sql_source)


    def _assert_invalid_graph_blocks_database_inspection(self, graph):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        output = io.StringIO()
        with patch.object(
            verifier, "migration_graph", return_value=graph
        ), patch.object(verifier, "validate_target_database") as validate:
            with redirect_stdout(output):
                result = verifier.main(["--inspect"])

        self.assertEqual(result, 2)
        validate.assert_not_called()
        self.assertIn("SOURCE GRAPH STATUS: REVIEW REQUIRED", output.getvalue())
        self.assertIn("DATABASE INSPECTION BLOCKED", output.getvalue())

    def test_branch_migration_blocks_database_inspection(self):
        self._assert_invalid_graph_blocks_database_inspection({
            "linear": False,
            "expected_order_matches": True,
        })

    def test_unexpected_revision_order_blocks_database_inspection(self):
        self._assert_invalid_graph_blocks_database_inspection({
            "linear": True,
            "expected_order_matches": False,
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
