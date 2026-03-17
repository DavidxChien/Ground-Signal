import csv
import tempfile
import unittest
from pathlib import Path

from reconcile import build_report, canonical_display_sku, normalize_sku, write_report


class ReconcileTests(unittest.TestCase):
    def write_csv(self, path: Path, text: str) -> None:
        path.write_text(text.strip() + "\n", encoding="utf-8")

    def test_normalize_sku_and_canonical_display(self) -> None:
        self.assertEqual(normalize_sku(" sku-008 "), "SKU008")
        self.assertEqual(normalize_sku("SKU018"), "SKU018")
        self.assertEqual(canonical_display_sku("SKU018"), "SKU-018")

    def test_reconcile_detects_changed_removed_added_and_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            snapshot_1 = tmp_path / "snapshot_1.csv"
            snapshot_2 = tmp_path / "snapshot_2.csv"

            self.write_csv(
                snapshot_1,
                """
                sku,name,quantity,location,last_counted
                SKU-001,Widget A,10,Warehouse A,2024-01-01
                SKU-002,Widget B,5,Warehouse A,2024-01-01
                SKU-004,Widget D,8,Warehouse B,2024-01-01
                """,
            )
            self.write_csv(
                snapshot_2,
                """
                sku,product_name,qty,warehouse,updated_at
                sku001,Widget A,8,Warehouse A,2024-01-08
                SKU-002,Widget B,5,Warehouse A,2024-01-08
                SKU-003,Widget C,7,Warehouse C,2024-01-08
                """,
            )

            report = build_report(snapshot_1, snapshot_2)

            self.assertEqual(report["summary"]["items_in_both"], 2)
            self.assertEqual(report["summary"]["quantity_changed"], 1)
            self.assertEqual(report["summary"]["quantity_unchanged"], 1)
            self.assertEqual(report["summary"]["only_in_snapshot_1"], 1)
            self.assertEqual(report["summary"]["only_in_snapshot_2"], 1)

            items_by_sku = {item["sku"]: item for item in report["items_in_both"]}
            self.assertEqual(items_by_sku["SKU-001"]["status"], "changed")
            self.assertEqual(items_by_sku["SKU-001"]["quantity_delta"], -2)
            self.assertEqual(items_by_sku["SKU-002"]["status"], "unchanged")

            self.assertEqual(report["only_in_snapshot_1"][0]["sku"], "SKU-004")
            self.assertEqual(report["only_in_snapshot_2"][0]["sku"], "SKU-003")

    def test_duplicate_rows_are_aggregated_and_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            snapshot_1 = tmp_path / "snapshot_1.csv"
            snapshot_2 = tmp_path / "snapshot_2.csv"

            self.write_csv(
                snapshot_1,
                """
                sku,name,quantity,location,last_counted
                SKU-010,Multimeter Pro,10,Warehouse A,2024-01-01
                """,
            )
            self.write_csv(
                snapshot_2,
                """
                sku,product_name,qty,warehouse,updated_at
                SKU-010,Multimeter Pro,7,Warehouse A,2024-01-08
                SKU-010,Multimeter Professional,-2,Warehouse B,2024-01-08
                """,
            )

            report = build_report(snapshot_1, snapshot_2)
            issue_types = [issue["type"] for issue in report["data_quality_issues"]]

            self.assertIn("duplicate_sku", issue_types)
            self.assertIn("negative_quantity", issue_types)
            self.assertIn("conflicting_product_names", issue_types)
            self.assertIn("name_mismatch_across_snapshots", issue_types)

            item = report["items_in_both"][0]
            self.assertEqual(item["sku"], "SKU-010")
            self.assertEqual(item["quantity_before"], 10)
            self.assertEqual(item["quantity_after"], 5)
            self.assertEqual(item["quantity_delta"], -5)

    def test_write_report_outputs_csv_with_sidecar_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            snapshot_1 = tmp_path / "snapshot_1.csv"
            snapshot_2 = tmp_path / "snapshot_2.csv"
            output_path = tmp_path / "report.csv"

            self.write_csv(
                snapshot_1,
                """
                sku,name,quantity,location,last_counted
                SKU-001,Widget A,10,Warehouse A,2024-01-01
                SKU-002,Widget B,5,Warehouse B,2024-01-01
                """,
            )
            self.write_csv(
                snapshot_2,
                """
                sku,product_name,qty,warehouse,updated_at
                SKU001,Widget A,9,Warehouse A,2024-01-08
                SKU-003,Widget C,7,Warehouse C,2024-01-08
                """,
            )

            report = build_report(snapshot_1, snapshot_2)
            written_paths = write_report(report, output_path)

            self.assertEqual(
                written_paths,
                [
                    output_path,
                    tmp_path / "report_summary.csv",
                    tmp_path / "report_data_quality_issues.csv",
                ],
            )

            with output_path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            rows_by_sku = {row["sku"]: row for row in rows}
            self.assertEqual(
                rows[0].keys(),
                {
                    "sku",
                    "status",
                    "category",
                    "item_name",
                    "quantity_pre",
                    "quantity_cur",
                    "quantity_delta",
                    "location",
                    "sku_change_note",
                    "location_change_note",
                    "item_change_note",
                    "data_quality_flags",
                },
            )
            self.assertEqual(rows_by_sku["SKU-001"]["status"], "Quantity Decreased")
            self.assertEqual(rows_by_sku["SKU-001"]["category"], "General Hardware")
            self.assertEqual(rows_by_sku["SKU-001"]["quantity_delta"], "-1")
            self.assertEqual(rows_by_sku["SKU-002"]["status"], "Removed")
            self.assertEqual(rows_by_sku["SKU-003"]["status"], "New Item")
            self.assertEqual(rows_by_sku["SKU-001"]["item_name"], "Widget A")
            self.assertEqual(rows_by_sku["SKU-001"]["quantity_pre"], "10")
            self.assertEqual(rows_by_sku["SKU-001"]["quantity_cur"], "9")
            self.assertEqual(rows_by_sku["SKU-001"]["location"], "Warehouse A")
            self.assertEqual(rows_by_sku["SKU-001"]["sku_change_note"], "Raw SKU changed from SKU-001 to SKU001.")
            self.assertIn("SKU format mismatch across snapshots", rows_by_sku["SKU-001"]["data_quality_flags"])

            with (tmp_path / "report_summary.csv").open(newline="", encoding="utf-8") as handle:
                summary_rows = list(csv.DictReader(handle))
            summary = {(row["section"], row["topic"]): row["detail"] for row in summary_rows}
            self.assertEqual(summary[("Approach", "Method")], "Normalized both snapshots to a shared schema, matched records on normalized SKU, then compared quantity, item name, and location across the two dates.")
            self.assertEqual(summary[("Decision / Assumption", "SKU Matching")], "Used a normalized SKU key that removes punctuation and standardizes casing so format variants like SKU-005 and SKU005 reconcile to the same item.")
            self.assertEqual(summary[("Findings", "Matched Items")], "1")
            self.assertEqual(summary[("Findings", "Quantity Decreased")], "1")
            self.assertEqual(summary[("Category Insight", "Largest Net Quantity Change")], "General Hardware (-1 units)")
            self.assertEqual(summary[("Warehouse Insight", "Largest Net Quantity Change")], "Warehouse A (-1 units)")

            with (tmp_path / "report_data_quality_issues.csv").open(newline="", encoding="utf-8") as handle:
                issue_rows = list(csv.DictReader(handle))
            issue_types = {row["type"] for row in issue_rows}
            self.assertIn("Schema Difference", issue_types)
            self.assertIn("SKU Format Difference", issue_types)


if __name__ == "__main__":
    unittest.main()
