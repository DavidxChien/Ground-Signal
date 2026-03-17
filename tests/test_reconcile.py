import tempfile
import unittest
from pathlib import Path

from reconcile import build_report, canonical_display_sku, normalize_sku


class ReconcileTests(unittest.TestCase):
    def write_csv(self, path: Path, text: str) -> None:
        path.write_text(text.strip() + '\n', encoding='utf-8')

    def test_normalize_sku_and_canonical_display(self) -> None:
        self.assertEqual(normalize_sku(' sku-008 '), 'SKU008')
        self.assertEqual(canonical_display_sku('SKU018'), 'SKU-018')

    def test_reconcile_detects_changed_removed_added_and_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            snapshot_1 = tmp_path / 'snapshot_1.csv'
            snapshot_2 = tmp_path / 'snapshot_2.csv'

            self.write_csv(
                snapshot_1,
                '''
                sku,name,quantity,location,last_counted
                SKU-001,Widget A,10,Warehouse A,2024-01-01
                SKU-002,Widget B,5,Warehouse A,2024-01-01
                SKU-004,Widget D,8,Warehouse B,2024-01-01
                ''',
            )
            self.write_csv(
                snapshot_2,
                '''
                sku,product_name,qty,warehouse,updated_at
                sku001,Widget A,8,Warehouse A,2024-01-08
                SKU-002,Widget B,5,Warehouse A,2024-01-08
                SKU-003,Widget C,7,Warehouse C,2024-01-08
                ''',
            )

            report = build_report(snapshot_1, snapshot_2)

            self.assertEqual(report['summary']['items_in_both'], 2)
            self.assertEqual(report['summary']['quantity_changed'], 1)
            self.assertEqual(report['summary']['quantity_unchanged'], 1)
            self.assertEqual(report['summary']['only_in_snapshot_1'], 1)
            self.assertEqual(report['summary']['only_in_snapshot_2'], 1)

    def test_duplicate_rows_are_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            snapshot_1 = tmp_path / 'snapshot_1.csv'
            snapshot_2 = tmp_path / 'snapshot_2.csv'

            self.write_csv(
                snapshot_1,
                '''
                sku,name,quantity,location,last_counted
                SKU-010,Multimeter Pro,10,Warehouse A,2024-01-01
                ''',
            )
            self.write_csv(
                snapshot_2,
                '''
                sku,product_name,qty,warehouse,updated_at
                SKU-010,Multimeter Pro,7,Warehouse A,2024-01-08
                SKU-010,Multimeter Professional,-2,Warehouse B,2024-01-08
                ''',
            )

            report = build_report(snapshot_1, snapshot_2)
            issue_types = [issue['type'] for issue in report['data_quality_issues']]
            self.assertIn('duplicate_sku', issue_types)
            self.assertIn('negative_quantity', issue_types)
            self.assertIn('conflicting_product_names', issue_types)


if __name__ == '__main__':
    unittest.main()
