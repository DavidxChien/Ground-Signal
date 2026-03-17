from __future__ import annotations

import argparse
import csv
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

FIELD_ALIASES = {
    'sku': ('sku',),
    'name': ('name', 'product_name'),
    'quantity': ('quantity', 'qty'),
    'location': ('location', 'warehouse'),
    'observed_at': ('last_counted', 'updated_at'),
}


@dataclass(frozen=True)
class InventoryRow:
    snapshot: str
    line_number: int
    raw_sku: str
    normalized_sku: str
    raw_name: str
    normalized_name: str
    raw_quantity: str
    quantity: Decimal | None
    location: str
    observed_at: str


@dataclass
class SnapshotData:
    snapshot: str
    path: Path
    headers: list[str]
    rows: list[InventoryRow]
    grouped_rows: dict[str, list[InventoryRow]]
    issues: list[dict[str, Any]]


def normalize_whitespace(value: str) -> str:
    return ' '.join((value or '').split())


def normalize_sku(value: str) -> str:
    return re.sub(r'[^A-Za-z0-9]+', '', (value or '').strip()).upper()


def canonical_display_sku(normalized_sku: str) -> str:
    match = re.fullmatch(r'([A-Z]+)(\d+)', normalized_sku)
    if not match:
        return normalized_sku
    return f"{match.group(1)}-{match.group(2)}"


def parse_quantity(raw_value: str) -> Decimal | None:
    text = (raw_value or '').strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def decimal_to_number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def csv_cell(value: Any) -> str | int | float:
    if value is None:
        return ''
    if isinstance(value, list):
        return ' | '.join(str(item) for item in value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            label = key.replace('_', ' ')
            if isinstance(item, list):
                rendered = ', '.join(str(part) for part in item)
            else:
                rendered = str(item)
            parts.append(f'{label}: {rendered}')
        return '; '.join(parts)
    return value


def make_issue(
    issue_type: str,
    severity: str,
    message: str,
    *,
    snapshot: str | None = None,
    normalized_sku: str | None = None,
    raw_skus: list[str] | None = None,
    line_numbers: list[int] | None = None,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    issue: dict[str, Any] = {
        'type': issue_type,
        'severity': severity,
        'message': message,
    }
    if snapshot is not None:
        issue['snapshot'] = snapshot
    if normalized_sku is not None:
        issue['normalized_sku'] = normalized_sku
        issue['canonical_sku'] = canonical_display_sku(normalized_sku)
    if raw_skus:
        issue['raw_skus'] = sorted(raw_skus)
    if line_numbers:
        issue['line_numbers'] = sorted(line_numbers)
    if details:
        issue['details'] = details
    return issue


def resolve_field_map(headers: list[str]) -> dict[str, str]:
    lowered_headers = {header.strip().lower(): header for header in headers}
    field_map: dict[str, str] = {}
    missing: list[str] = []
    for canonical_name, aliases in FIELD_ALIASES.items():
        resolved = next((lowered_headers[alias] for alias in aliases if alias in lowered_headers), None)
        if resolved is None:
            missing.append(canonical_name)
        else:
            field_map[canonical_name] = resolved
    if missing:
        raise ValueError(f"Missing required columns: {', '.join(sorted(missing))}")
    return field_map


def load_snapshot(path: Path, snapshot: str) -> SnapshotData:
    with path.open(newline='', encoding='utf-8-sig') as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f'{path} does not contain a header row')
        field_map = resolve_field_map(reader.fieldnames)
        rows: list[InventoryRow] = []
        issues: list[dict[str, Any]] = []
        for line_number, raw_row in enumerate(reader, start=2):
            raw_sku = (raw_row.get(field_map['sku']) or '').strip()
            raw_name = raw_row.get(field_map['name']) or ''
            raw_quantity = raw_row.get(field_map['quantity']) or ''
            location = normalize_whitespace(raw_row.get(field_map['location']) or '')
            observed_at = (raw_row.get(field_map['observed_at']) or '').strip()

            normalized_sku = normalize_sku(raw_sku)
            normalized_name = normalize_whitespace(raw_name)
            quantity = parse_quantity(raw_quantity)

            if not normalized_sku:
                issues.append(make_issue('missing_sku', 'error', 'Row skipped because the SKU is blank.', snapshot=snapshot, line_numbers=[line_number]))
                continue
            if raw_name != normalized_name:
                issues.append(make_issue('whitespace_in_name', 'warning', 'Product name contains extra whitespace and was normalized for comparison.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[raw_sku], line_numbers=[line_number], details={'raw_name': raw_name, 'normalized_name': normalized_name}))
            canonical_sku = canonical_display_sku(normalized_sku)
            if raw_sku and raw_sku != canonical_sku:
                issues.append(make_issue('noncanonical_sku_format', 'warning', 'SKU format differs from the canonical normalized display format.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[raw_sku], line_numbers=[line_number], details={'canonical_sku': canonical_sku}))
            if quantity is None:
                issues.append(make_issue('invalid_quantity', 'error', 'Quantity could not be parsed and was excluded from totals.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[raw_sku], line_numbers=[line_number], details={'raw_quantity': raw_quantity}))
            else:
                stripped_quantity = raw_quantity.strip()
                if '.' in stripped_quantity:
                    issues.append(make_issue('noncanonical_quantity_format', 'warning', 'Quantity is stored as a decimal-formatted string.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[raw_sku], line_numbers=[line_number], details={'raw_quantity': raw_quantity, 'parsed_quantity': decimal_to_number(quantity)}))
                if quantity < 0:
                    issues.append(make_issue('negative_quantity', 'warning', 'Quantity is negative.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[raw_sku], line_numbers=[line_number], details={'parsed_quantity': decimal_to_number(quantity)}))

            rows.append(InventoryRow(snapshot=snapshot, line_number=line_number, raw_sku=raw_sku, normalized_sku=normalized_sku, raw_name=raw_name, normalized_name=normalized_name, raw_quantity=raw_quantity, quantity=quantity, location=location, observed_at=observed_at))

    grouped_rows: dict[str, list[InventoryRow]] = defaultdict(list)
    for row in rows:
        grouped_rows[row.normalized_sku].append(row)

    for normalized_sku, grouped in grouped_rows.items():
        if len(grouped) > 1:
            issues.append(make_issue('duplicate_sku', 'warning', 'Multiple rows share the same normalized SKU; quantities were aggregated.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[row.raw_sku for row in grouped], line_numbers=[row.line_number for row in grouped]))
        names = sorted({row.normalized_name for row in grouped if row.normalized_name})
        if len(names) > 1:
            issues.append(make_issue('conflicting_product_names', 'warning', 'Rows with the same normalized SKU use different product names.', snapshot=snapshot, normalized_sku=normalized_sku, raw_skus=[row.raw_sku for row in grouped], line_numbers=[row.line_number for row in grouped], details={'names': names}))

    return SnapshotData(snapshot=snapshot, path=path, headers=list(reader.fieldnames), rows=rows, grouped_rows=dict(grouped_rows), issues=sorted(issues, key=lambda issue: (issue.get('snapshot', ''), issue['type'], issue.get('normalized_sku', ''), issue.get('line_numbers', []))))


def aggregate_rows(rows: list[InventoryRow]) -> dict[str, Any]:
    valid_quantities = [row.quantity for row in rows if row.quantity is not None]
    total_quantity = sum(valid_quantities, Decimal('0')) if valid_quantities else None
    return {
        'raw_skus': sorted({row.raw_sku for row in rows if row.raw_sku}),
        'names': sorted({row.normalized_name for row in rows if row.normalized_name}),
        'locations': sorted({row.location for row in rows if row.location}),
        'source_lines': sorted(row.line_number for row in rows),
        'total_quantity': total_quantity,
    }


def build_item_record(normalized_sku: str, before_rows: list[InventoryRow] | None, after_rows: list[InventoryRow] | None) -> dict[str, Any]:
    before = aggregate_rows(before_rows or []) if before_rows else None
    after = aggregate_rows(after_rows or []) if after_rows else None
    quantity_before = before['total_quantity'] if before else None
    quantity_after = after['total_quantity'] if after else None
    quantity_delta = None
    if quantity_before is not None and quantity_after is not None:
        quantity_delta = quantity_after - quantity_before
    if before and after:
        status = 'changed' if quantity_delta != 0 else 'unchanged'
    elif before:
        status = 'removed'
    else:
        status = 'added'
    return {
        'normalized_sku': normalized_sku,
        'sku': canonical_display_sku(normalized_sku),
        'status': status,
        'quantity_before': decimal_to_number(quantity_before),
        'quantity_after': decimal_to_number(quantity_after),
        'quantity_delta': decimal_to_number(quantity_delta),
        'raw_skus_before': before['raw_skus'] if before else [],
        'raw_skus_after': after['raw_skus'] if after else [],
        'names_before': before['names'] if before else [],
        'names_after': after['names'] if after else [],
        'locations_before': before['locations'] if before else [],
        'locations_after': after['locations'] if after else [],
        'snapshot_1_lines': before['source_lines'] if before else [],
        'snapshot_2_lines': after['source_lines'] if after else [],
    }


def reconcile_snapshots(snapshot_1: SnapshotData, snapshot_2: SnapshotData) -> dict[str, Any]:
    issues = [*snapshot_1.issues, *snapshot_2.issues]
    if snapshot_1.headers != snapshot_2.headers:
        issues.append(make_issue('schema_difference', 'warning', 'The snapshots use different column names and required schema normalization.', details={'snapshot_1_headers': snapshot_1.headers, 'snapshot_2_headers': snapshot_2.headers}))

    keys_1 = set(snapshot_1.grouped_rows)
    keys_2 = set(snapshot_2.grouped_rows)
    items_in_both = []
    only_in_snapshot_1 = []
    only_in_snapshot_2 = []

    for normalized_sku in sorted(keys_1 & keys_2):
        item = build_item_record(normalized_sku, snapshot_1.grouped_rows[normalized_sku], snapshot_2.grouped_rows[normalized_sku])
        items_in_both.append(item)
        raw_skus_before = sorted({row.raw_sku for row in snapshot_1.grouped_rows[normalized_sku]})
        raw_skus_after = sorted({row.raw_sku for row in snapshot_2.grouped_rows[normalized_sku]})
        if raw_skus_before != raw_skus_after:
            issues.append(make_issue('sku_format_mismatch_across_snapshots', 'warning', 'The same normalized SKU appears with different raw SKU formats across snapshots.', normalized_sku=normalized_sku, raw_skus=raw_skus_before + raw_skus_after, details={'snapshot_1_raw_skus': raw_skus_before, 'snapshot_2_raw_skus': raw_skus_after}))
        names_before = sorted({row.normalized_name for row in snapshot_1.grouped_rows[normalized_sku]})
        names_after = sorted({row.normalized_name for row in snapshot_2.grouped_rows[normalized_sku]})
        if names_before != names_after:
            issues.append(make_issue('name_mismatch_across_snapshots', 'warning', 'Product names differ across snapshots for the same normalized SKU.', normalized_sku=normalized_sku, raw_skus=raw_skus_before + raw_skus_after, details={'snapshot_1_names': names_before, 'snapshot_2_names': names_after}))

    for normalized_sku in sorted(keys_1 - keys_2):
        only_in_snapshot_1.append(build_item_record(normalized_sku, snapshot_1.grouped_rows[normalized_sku], None))
    for normalized_sku in sorted(keys_2 - keys_1):
        only_in_snapshot_2.append(build_item_record(normalized_sku, None, snapshot_2.grouped_rows[normalized_sku]))

    quantity_changed = sum(1 for item in items_in_both if item['status'] == 'changed')
    quantity_unchanged = sum(1 for item in items_in_both if item['status'] == 'unchanged')
    return {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'input_files': {'snapshot_1': str(snapshot_1.path), 'snapshot_2': str(snapshot_2.path)},
        'summary': {
            'snapshot_1_row_count': len(snapshot_1.rows),
            'snapshot_2_row_count': len(snapshot_2.rows),
            'items_in_both': len(items_in_both),
            'quantity_changed': quantity_changed,
            'quantity_unchanged': quantity_unchanged,
            'only_in_snapshot_1': len(only_in_snapshot_1),
            'only_in_snapshot_2': len(only_in_snapshot_2),
            'data_quality_issue_count': len(issues),
        },
        'items_in_both': items_in_both,
        'only_in_snapshot_1': only_in_snapshot_1,
        'only_in_snapshot_2': only_in_snapshot_2,
        'data_quality_issues': sorted(issues, key=lambda issue: (issue.get('snapshot', ''), issue['type'], issue.get('normalized_sku', ''), issue.get('line_numbers', []))),
    }


def write_report(report: dict[str, Any], output_path: Path) -> list[Path]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    item_fieldnames = [
        'sku', 'normalized_sku', 'status', 'quantity_before', 'quantity_after', 'quantity_delta',
        'raw_skus_before', 'raw_skus_after', 'names_before', 'names_after', 'locations_before',
        'locations_after', 'snapshot_1_lines', 'snapshot_2_lines',
    ]
    issue_fieldnames = ['type', 'severity', 'snapshot', 'canonical_sku', 'normalized_sku', 'raw_skus', 'line_numbers', 'message', 'details']
    item_rows = [*report['items_in_both'], *report['only_in_snapshot_1'], *report['only_in_snapshot_2']]
    with output_path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=item_fieldnames)
        writer.writeheader()
        for row in item_rows:
            writer.writerow({field: csv_cell(row.get(field)) for field in item_fieldnames})

    summary_path = output_path.with_name(f'{output_path.stem}_summary.csv')
    with summary_path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(['metric', 'value'])
        for key, value in report['summary'].items():
            writer.writerow([key, value])

    issues_path = output_path.with_name(f'{output_path.stem}_issues.csv')
    with issues_path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=issue_fieldnames)
        writer.writeheader()
        for issue in report['data_quality_issues']:
            writer.writerow({field: csv_cell(issue.get(field)) for field in issue_fieldnames})

    return [output_path, summary_path, issues_path]


def build_report(snapshot_1_path: Path, snapshot_2_path: Path) -> dict[str, Any]:
    snapshot_1 = load_snapshot(snapshot_1_path, 'snapshot_1')
    snapshot_2 = load_snapshot(snapshot_2_path, 'snapshot_2')
    return reconcile_snapshots(snapshot_1, snapshot_2)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Reconcile two inventory snapshots.')
    parser.add_argument('--snapshot-1', type=Path, default=Path('data/snapshot_1.csv'))
    parser.add_argument('--snapshot-2', type=Path, default=Path('data/snapshot_2.csv'))
    parser.add_argument('--output', type=Path, default=Path('output/reconciliation_report.csv'))
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = build_report(args.snapshot_1, args.snapshot_2)
    written_paths = write_report(report, args.output)
    print('Wrote report file(s):')
    for path in written_paths:
        print(f'- {path}')
    summary = report['summary']
    print(
        'Summary: '
        f"{summary['items_in_both']} matched, "
        f"{summary['quantity_changed']} changed, "
        f"{summary['quantity_unchanged']} unchanged, "
        f"{summary['only_in_snapshot_1']} only in snapshot 1, "
        f"{summary['only_in_snapshot_2']} only in snapshot 2, "
        f"{summary['data_quality_issue_count']} data quality issues."
    )
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
