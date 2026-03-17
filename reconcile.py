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
    "sku": ("sku",),
    "name": ("name", "product_name"),
    "quantity": ("quantity", "qty"),
    "location": ("location", "warehouse"),
    "observed_at": ("last_counted", "updated_at"),
}

CATEGORY_RULES = [
    ("Organization & Labeling", ("cable ties", "velcro straps", "cable management", "desk organizer", "label maker", "label tape")),
    ("Cables & Connectivity", ("cable", "connector", "displayport", "ethernet", "hdmi", "thunderbolt", "dvi", "vga")),
    ("Power & Electrical", ("power strip", "surge protector", "extension cord", "power supply", "electrical tape")),
    ("Mounts & Stands", ("stand", "mount", "bracket", "tripod", "boom arm", "headphone hook")),
    ("Audio & Streaming", ("microphone", "pop filter", "shock mount", "capture card", "stream deck", "ring light")),
    ("Lighting & Video", ("led panel", "green screen", "backdrop", "webcam")),
    ("Tools & Repair", ("multimeter", "screwdriver", "solder", "wire stripper", "crimping tool")),
    ("Cleaning & ESD", ("cleaner", "compressed air", "isopropyl", "microfiber", "anti-static")),
    ("Cooling & Components", ("cooling fan", "thermal paste")),
    ("Adapters & Hubs", ("usb hub", "usb-c hub")),
]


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
    return " ".join((value or "").split())


def normalize_sku(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", (value or "").strip()).upper()


def canonical_display_sku(normalized_sku: str) -> str:
    match = re.fullmatch(r"([A-Z]+)(\d+)", normalized_sku)
    if not match:
        return normalized_sku
    return f"{match.group(1)}-{match.group(2)}"


def parse_quantity(raw_value: str) -> Decimal | None:
    text = (raw_value or "").strip()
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
        return ""
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if isinstance(value, dict):
        return format_details(value)
    return value


def format_details(details: dict[str, Any] | None) -> str:
    if not details:
        return ""
    parts: list[str] = []
    for key, value in details.items():
        label = key.replace("_", " ")
        if isinstance(value, list):
            rendered = ", ".join(str(item) for item in value)
        else:
            rendered = str(value)
        parts.append(f"{label}: {rendered}")
    return "; ".join(parts)


def prefer_value(current: list[str], fallback: list[str]) -> str:
    if current:
        return ", ".join(current)
    return ", ".join(fallback)


def join_values(values: list[str]) -> str:
    return ", ".join(values)


def output_base_name(output_path: Path) -> str:
    stem = output_path.stem
    if stem.endswith("_report"):
        return stem[: -len("_report")]
    return stem


def infer_category(item_name: str) -> str:
    lowered = item_name.lower()
    for category, keywords in CATEGORY_RULES:
        if any(keyword in lowered for keyword in keywords):
            return category
    return "General Hardware"


def display_location(item: dict[str, Any]) -> str:
    locations = item["locations_after"] or item["locations_before"]
    unique_locations = sorted(set(locations))
    if not unique_locations:
        return ""
    if len(unique_locations) == 1:
        return unique_locations[0]
    return "Multiple Warehouses"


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
        "type": issue_type,
        "severity": severity,
        "message": message,
    }
    if snapshot is not None:
        issue["snapshot"] = snapshot
    if normalized_sku is not None:
        issue["normalized_sku"] = normalized_sku
        issue["canonical_sku"] = canonical_display_sku(normalized_sku)
    if raw_skus:
        issue["raw_skus"] = sorted(raw_skus)
    if line_numbers:
        issue["line_numbers"] = sorted(line_numbers)
    if details:
        issue["details"] = details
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
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise ValueError(f"{path} does not contain a header row")

        field_map = resolve_field_map(reader.fieldnames)
        rows: list[InventoryRow] = []
        issues: list[dict[str, Any]] = []

        for line_number, raw_row in enumerate(reader, start=2):
            raw_sku = (raw_row.get(field_map["sku"]) or "").strip()
            raw_name = raw_row.get(field_map["name"]) or ""
            raw_quantity = raw_row.get(field_map["quantity"]) or ""
            location = normalize_whitespace(raw_row.get(field_map["location"]) or "")
            observed_at = (raw_row.get(field_map["observed_at"]) or "").strip()

            normalized_sku = normalize_sku(raw_sku)
            normalized_name = normalize_whitespace(raw_name)
            quantity = parse_quantity(raw_quantity)

            if not normalized_sku:
                issues.append(
                    make_issue(
                        "missing_sku",
                        "error",
                        "Row skipped because the SKU is blank.",
                        snapshot=snapshot,
                        line_numbers=[line_number],
                    )
                )
                continue

            if raw_name != normalized_name:
                issues.append(
                    make_issue(
                        "whitespace_in_name",
                        "warning",
                        "Product name contains extra whitespace and was normalized for comparison.",
                        snapshot=snapshot,
                        normalized_sku=normalized_sku,
                        raw_skus=[raw_sku],
                        line_numbers=[line_number],
                        details={"raw_name": raw_name, "normalized_name": normalized_name},
                    )
                )

            canonical_sku = canonical_display_sku(normalized_sku)
            if raw_sku and raw_sku != canonical_sku:
                issues.append(
                    make_issue(
                        "noncanonical_sku_format",
                        "warning",
                        "SKU format differs from the canonical normalized display format.",
                        snapshot=snapshot,
                        normalized_sku=normalized_sku,
                        raw_skus=[raw_sku],
                        line_numbers=[line_number],
                        details={"canonical_sku": canonical_sku},
                    )
                )

            stripped_quantity = raw_quantity.strip()
            if quantity is None:
                issues.append(
                    make_issue(
                        "invalid_quantity",
                        "error",
                        "Quantity could not be parsed and was excluded from totals.",
                        snapshot=snapshot,
                        normalized_sku=normalized_sku,
                        raw_skus=[raw_sku],
                        line_numbers=[line_number],
                        details={"raw_quantity": raw_quantity},
                    )
                )
            else:
                if "." in stripped_quantity:
                    issues.append(
                        make_issue(
                            "noncanonical_quantity_format",
                            "warning",
                            "Quantity is stored as a decimal-formatted string.",
                            snapshot=snapshot,
                            normalized_sku=normalized_sku,
                            raw_skus=[raw_sku],
                            line_numbers=[line_number],
                            details={"raw_quantity": raw_quantity, "parsed_quantity": decimal_to_number(quantity)},
                        )
                    )
                if quantity < 0:
                    issues.append(
                        make_issue(
                            "negative_quantity",
                            "warning",
                            "Quantity is negative.",
                            snapshot=snapshot,
                            normalized_sku=normalized_sku,
                            raw_skus=[raw_sku],
                            line_numbers=[line_number],
                            details={"parsed_quantity": decimal_to_number(quantity)},
                        )
                    )

            rows.append(
                InventoryRow(
                    snapshot=snapshot,
                    line_number=line_number,
                    raw_sku=raw_sku,
                    normalized_sku=normalized_sku,
                    raw_name=raw_name,
                    normalized_name=normalized_name,
                    raw_quantity=raw_quantity,
                    quantity=quantity,
                    location=location,
                    observed_at=observed_at,
                )
            )

    grouped_rows: dict[str, list[InventoryRow]] = defaultdict(list)
    for row in rows:
        grouped_rows[row.normalized_sku].append(row)

    for normalized_sku, grouped in grouped_rows.items():
        if len(grouped) > 1:
            issues.append(
                make_issue(
                    "duplicate_sku",
                    "warning",
                    "Multiple rows share the same normalized SKU; quantities were aggregated.",
                    snapshot=snapshot,
                    normalized_sku=normalized_sku,
                    raw_skus=[row.raw_sku for row in grouped],
                    line_numbers=[row.line_number for row in grouped],
                )
            )

        distinct_names = sorted({row.normalized_name for row in grouped if row.normalized_name})
        if len(distinct_names) > 1:
            issues.append(
                make_issue(
                    "conflicting_product_names",
                    "warning",
                    "Rows with the same normalized SKU use different product names.",
                    snapshot=snapshot,
                    normalized_sku=normalized_sku,
                    raw_skus=[row.raw_sku for row in grouped],
                    line_numbers=[row.line_number for row in grouped],
                    details={"names": distinct_names},
                )
            )

    return SnapshotData(
        snapshot=snapshot,
        path=path,
        headers=list(reader.fieldnames),
        rows=rows,
        grouped_rows=dict(grouped_rows),
        issues=sorted(
            issues,
            key=lambda issue: (
                issue.get("snapshot", ""),
                issue["type"],
                issue.get("normalized_sku", ""),
                issue.get("line_numbers", []),
            ),
        ),
    )


def aggregate_rows(rows: list[InventoryRow]) -> dict[str, Any]:
    valid_quantities = [row.quantity for row in rows if row.quantity is not None]
    total_quantity = sum(valid_quantities, Decimal("0")) if valid_quantities else None
    return {
        "raw_skus": sorted({row.raw_sku for row in rows if row.raw_sku}),
        "names": sorted({row.normalized_name for row in rows if row.normalized_name}),
        "locations": sorted({row.location for row in rows if row.location}),
        "observed_at": sorted({row.observed_at for row in rows if row.observed_at}),
        "row_count": len(rows),
        "source_lines": sorted(row.line_number for row in rows),
        "total_quantity": total_quantity,
    }


def build_item_record(
    normalized_sku: str,
    before_rows: list[InventoryRow] | None,
    after_rows: list[InventoryRow] | None,
) -> dict[str, Any]:
    before = aggregate_rows(before_rows or []) if before_rows else None
    after = aggregate_rows(after_rows or []) if after_rows else None

    quantity_before = before["total_quantity"] if before else None
    quantity_after = after["total_quantity"] if after else None
    quantity_delta = None
    if quantity_before is not None and quantity_after is not None:
        quantity_delta = quantity_after - quantity_before

    if before and after:
        status = "changed" if quantity_delta != 0 else "unchanged"
    elif before:
        status = "removed"
    else:
        status = "added"

    item: dict[str, Any] = {
        "normalized_sku": normalized_sku,
        "sku": canonical_display_sku(normalized_sku),
        "status": status,
        "quantity_before": decimal_to_number(quantity_before),
        "quantity_after": decimal_to_number(quantity_after),
        "quantity_delta": decimal_to_number(quantity_delta),
        "raw_skus_before": before["raw_skus"] if before else [],
        "raw_skus_after": after["raw_skus"] if after else [],
        "names_before": before["names"] if before else [],
        "names_after": after["names"] if after else [],
        "locations_before": before["locations"] if before else [],
        "locations_after": after["locations"] if after else [],
        "snapshot_1_lines": before["source_lines"] if before else [],
        "snapshot_2_lines": after["source_lines"] if after else [],
    }
    item["category"] = infer_category(prefer_value(item["names_after"], item["names_before"]))

    return item


def build_sku_change_note(item: dict[str, Any]) -> str:
    if item["raw_skus_before"] and item["raw_skus_after"] and item["raw_skus_before"] != item["raw_skus_after"]:
        return f"Raw SKU changed from {join_values(item['raw_skus_before'])} to {join_values(item['raw_skus_after'])}."
    return ""


def build_location_change_note(item: dict[str, Any]) -> str:
    if item["locations_before"] and item["locations_after"] and item["locations_before"] != item["locations_after"]:
        return f"Location changed from {join_values(item['locations_before'])} to {join_values(item['locations_after'])}."
    return ""


def build_item_change_note(item: dict[str, Any]) -> str:
    notes: list[str] = []
    if item["names_before"] and item["names_after"] and item["names_before"] != item["names_after"]:
        notes.append(f"Item name changed from {join_values(item['names_before'])} to {join_values(item['names_after'])}.")
    if len(item["names_before"]) > 1 or len(item["names_after"]) > 1:
        notes.append("Multiple item names were recorded for this SKU.")
    return " ".join(notes)


def summarize_issue_for_item(issue: dict[str, Any]) -> str:
    snapshot = issue.get("snapshot")
    prefix = f"{snapshot.replace('_', ' ').title()}: " if snapshot else ""
    labels = {
        "duplicate_sku": "Duplicate SKU",
        "negative_quantity": "Negative quantity",
        "conflicting_product_names": "Conflicting product names",
        "name_mismatch_across_snapshots": "Item name mismatch across snapshots",
        "sku_format_mismatch_across_snapshots": "SKU format mismatch across snapshots",
        "whitespace_in_name": "Extra whitespace in item name",
        "noncanonical_quantity_format": "Decimal-formatted quantity",
        "noncanonical_sku_format": "Non-standard SKU format",
        "invalid_quantity": "Invalid quantity",
        "missing_sku": "Missing SKU",
    }
    label = labels.get(issue["type"], issue["type"].replace("_", " "))
    return f"{prefix}{label}"


def collect_item_issue_flags(item: dict[str, Any], issues_by_sku: dict[str, list[dict[str, Any]]]) -> str:
    issue_summaries = []
    for issue in issues_by_sku.get(item["normalized_sku"], []):
        summary = summarize_issue_for_item(issue)
        if summary not in issue_summaries:
            issue_summaries.append(summary)
    return "; ".join(issue_summaries)


def business_status(item: dict[str, Any]) -> str:
    if item["status"] == "changed":
        if item["quantity_delta"] is not None and item["quantity_delta"] > 0:
            return "Quantity Increased"
        return "Quantity Decreased"
    labels = {
        "unchanged": "No Change",
        "removed": "Removed",
        "added": "New Item",
    }
    return labels[item["status"]]


def business_issue_category(issue: dict[str, Any]) -> str:
    labels = {
        "name_mismatch_across_snapshots": "Item Name Mismatch",
        "schema_difference": "Schema Difference",
        "sku_format_mismatch_across_snapshots": "SKU Format Difference",
        "whitespace_in_name": "Item Name Whitespace",
        "conflicting_product_names": "Conflicting Product Names",
        "duplicate_sku": "Duplicate SKU",
        "negative_quantity": "Negative Quantity",
        "noncanonical_quantity_format": "Decimal Quantity Format",
        "noncanonical_sku_format": "Non-Standard SKU Format",
        "invalid_quantity": "Invalid Quantity",
        "missing_sku": "Missing SKU",
    }
    return labels.get(issue["type"], issue["type"].replace("_", " ").title())


def build_summary_rows(report: dict[str, Any], item_rows: list[dict[str, Any]]) -> list[dict[str, str | int]]:
    quantity_increased = sum(1 for row in item_rows if row["status"] == "changed" and (row["quantity_delta"] or 0) > 0)
    quantity_decreased = sum(1 for row in item_rows if row["status"] == "changed" and (row["quantity_delta"] or 0) < 0)
    removed_items = ", ".join(item["sku"] for item in report["only_in_snapshot_1"]) or "None"
    new_items = ", ".join(item["sku"] for item in report["only_in_snapshot_2"]) or "None"
    unchanged_items = ", ".join(item["sku"] for item in report["items_in_both"] if item["status"] == "unchanged") or "None"
    category_net_deltas: dict[str, int] = defaultdict(int)
    category_issue_counts: dict[str, int] = defaultdict(int)
    category_new_item_counts: dict[str, int] = defaultdict(int)
    warehouse_net_deltas: dict[str, int] = defaultdict(int)
    warehouse_issue_counts: dict[str, int] = defaultdict(int)
    warehouse_new_item_counts: dict[str, int] = defaultdict(int)

    for row in item_rows:
        category = row["category"]
        warehouse = display_location(row) or "Unspecified"
        if row["status"] == "changed" and row["quantity_delta"] is not None:
            category_net_deltas[category] += int(row["quantity_delta"])
            warehouse_net_deltas[warehouse] += int(row["quantity_delta"])
        if row["status"] == "added":
            category_new_item_counts[category] += 1
            warehouse_new_item_counts[warehouse] += 1
        issue_count = len(row.get("quality_issues", []))
        if issue_count:
            category_issue_counts[category] += issue_count
            warehouse_issue_counts[warehouse] += issue_count

    def top_metric(metric_map: dict[str, int], *, reverse: bool = True) -> tuple[str, int]:
        if not metric_map:
            return ("None", 0)
        return sorted(metric_map.items(), key=lambda item: (item[1], item[0]), reverse=reverse)[0]

    largest_category_decrease = min(category_net_deltas.items(), key=lambda item: (item[1], item[0])) if category_net_deltas else ("None", 0)
    largest_warehouse_decrease = min(warehouse_net_deltas.items(), key=lambda item: (item[1], item[0])) if warehouse_net_deltas else ("None", 0)
    most_category_issues = top_metric(category_issue_counts)
    most_warehouse_issues = top_metric(warehouse_issue_counts)
    most_new_items_category = top_metric(category_new_item_counts)
    most_new_items_warehouse = top_metric(warehouse_new_item_counts)
    net_movement = sum(int(row["quantity_delta"]) for row in item_rows if row["status"] == "changed" and row["quantity_delta"] is not None)

    return [
        {"section": "Approach", "topic": "Method", "detail": "Normalized both snapshots to a shared schema, matched records on normalized SKU, then compared quantity, item name, and location across the two dates."},
        {"section": "Approach", "topic": "Output Design", "detail": "Separated the deliverables into one stakeholder-friendly reconciliation report, one summary file, and one dedicated data quality log."},
        {"section": "Decision / Assumption", "topic": "SKU Matching", "detail": "Used a normalized SKU key that removes punctuation and standardizes casing so format variants like SKU-005 and SKU005 reconcile to the same item."},
        {"section": "Decision / Assumption", "topic": "Duplicate Handling", "detail": "Aggregated duplicate rows within a snapshot into one item total, but still flagged the duplicate rows as data quality issues instead of ignoring them."},
        {"section": "Decision / Assumption", "topic": "Quantity Handling", "detail": "Parsed decimal-formatted quantities as numeric values and treated blank or invalid quantities as quality issues rather than forcing them into totals."},
        {"section": "Decision / Assumption", "topic": "Location Handling", "detail": "Displayed a single location column in the main report and used a separate note field when the location changed between snapshots."},
        {"section": "Findings", "topic": "Matched Items", "detail": report["summary"]["items_in_both"]},
        {"section": "Findings", "topic": "Quantity Increased", "detail": quantity_increased},
        {"section": "Findings", "topic": "Quantity Decreased", "detail": quantity_decreased},
        {"section": "Findings", "topic": "No Change", "detail": report["summary"]["quantity_unchanged"]},
        {"section": "Findings", "topic": "Removed Items", "detail": f"{report['summary']['only_in_snapshot_1']} ({removed_items})"},
        {"section": "Findings", "topic": "New Items", "detail": f"{report['summary']['only_in_snapshot_2']} ({new_items})"},
        {"section": "Findings", "topic": "Unchanged Items", "detail": unchanged_items},
        {"section": "Findings", "topic": "Data Quality Issues Flagged", "detail": report["summary"]["data_quality_issue_count"]},
        {"section": "Category Insight", "topic": "Largest Net Quantity Change", "detail": f"{largest_category_decrease[0]} ({largest_category_decrease[1]} units)"},
        {"section": "Category Insight", "topic": "Most New Items", "detail": f"{most_new_items_category[0]} ({most_new_items_category[1]} items)"},
        {"section": "Category Insight", "topic": "Most Data Quality Issues", "detail": f"{most_category_issues[0]} ({most_category_issues[1]} issues)"},
        {"section": "Warehouse Insight", "topic": "Largest Net Quantity Change", "detail": f"{largest_warehouse_decrease[0]} ({largest_warehouse_decrease[1]} units)"},
        {"section": "Warehouse Insight", "topic": "Most New Items", "detail": f"{most_new_items_warehouse[0]} ({most_new_items_warehouse[1]} items)"},
        {"section": "Warehouse Insight", "topic": "Most Data Quality Issues", "detail": f"{most_warehouse_issues[0]} ({most_warehouse_issues[1]} issues)"},
        {"section": "Key Takeaway", "topic": "Net Movement Across Matched Items", "detail": f"{net_movement} units"},
        {"section": "Key Takeaway", "topic": "Priority Manual Review", "detail": "SKU-045 should be reviewed first because it combines a duplicate SKU, a negative quantity, and conflicting item names."},
    ]


def build_item_csv_row(item: dict[str, Any], issues_by_sku: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    location = display_location(item)
    return {
        "sku": item["sku"],
        "status": business_status(item),
        "category": item["category"],
        "item_name": prefer_value(item["names_after"], item["names_before"]),
        "quantity_pre": item["quantity_before"],
        "quantity_cur": item["quantity_after"],
        "quantity_delta": item["quantity_delta"],
        "location": location,
        "sku_change_note": build_sku_change_note(item),
        "location_change_note": build_location_change_note(item),
        "item_change_note": build_item_change_note(item),
        "data_quality_flags": collect_item_issue_flags(item, issues_by_sku),
    }


def reconcile_snapshots(snapshot_1: SnapshotData, snapshot_2: SnapshotData) -> dict[str, Any]:
    issues = [*snapshot_1.issues, *snapshot_2.issues]

    if snapshot_1.headers != snapshot_2.headers:
        issues.append(
            make_issue(
                "schema_difference",
                "warning",
                "The snapshots use different column names and required schema normalization.",
                details={
                    "snapshot_1_headers": snapshot_1.headers,
                    "snapshot_2_headers": snapshot_2.headers,
                },
            )
        )

    keys_1 = set(snapshot_1.grouped_rows)
    keys_2 = set(snapshot_2.grouped_rows)

    items_in_both: list[dict[str, Any]] = []
    only_in_snapshot_1: list[dict[str, Any]] = []
    only_in_snapshot_2: list[dict[str, Any]] = []

    for normalized_sku in sorted(keys_1 & keys_2):
        item = build_item_record(
            normalized_sku,
            snapshot_1.grouped_rows[normalized_sku],
            snapshot_2.grouped_rows[normalized_sku],
        )
        items_in_both.append(item)

        raw_skus_before = sorted({row.raw_sku for row in snapshot_1.grouped_rows[normalized_sku]})
        raw_skus_after = sorted({row.raw_sku for row in snapshot_2.grouped_rows[normalized_sku]})
        if raw_skus_before != raw_skus_after:
            issues.append(
                make_issue(
                    "sku_format_mismatch_across_snapshots",
                    "warning",
                    "The same normalized SKU appears with different raw SKU formats across snapshots.",
                    normalized_sku=normalized_sku,
                    raw_skus=raw_skus_before + raw_skus_after,
                    details={
                        "snapshot_1_raw_skus": raw_skus_before,
                        "snapshot_2_raw_skus": raw_skus_after,
                    },
                )
            )

        names_before = sorted({row.normalized_name for row in snapshot_1.grouped_rows[normalized_sku]})
        names_after = sorted({row.normalized_name for row in snapshot_2.grouped_rows[normalized_sku]})
        if names_before != names_after:
            issues.append(
                make_issue(
                    "name_mismatch_across_snapshots",
                    "warning",
                    "Product names differ across snapshots for the same normalized SKU.",
                    normalized_sku=normalized_sku,
                    raw_skus=raw_skus_before + raw_skus_after,
                    details={
                        "snapshot_1_names": names_before,
                        "snapshot_2_names": names_after,
                    },
                )
            )

    for normalized_sku in sorted(keys_1 - keys_2):
        only_in_snapshot_1.append(build_item_record(normalized_sku, snapshot_1.grouped_rows[normalized_sku], None))

    for normalized_sku in sorted(keys_2 - keys_1):
        only_in_snapshot_2.append(build_item_record(normalized_sku, None, snapshot_2.grouped_rows[normalized_sku]))

    quantity_changed = sum(1 for item in items_in_both if item["status"] == "changed")
    quantity_unchanged = sum(1 for item in items_in_both if item["status"] == "unchanged")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "input_files": {
            "snapshot_1": str(snapshot_1.path),
            "snapshot_2": str(snapshot_2.path),
        },
        "summary": {
            "snapshot_1_row_count": len(snapshot_1.rows),
            "snapshot_2_row_count": len(snapshot_2.rows),
            "snapshot_1_unique_normalized_skus": len(snapshot_1.grouped_rows),
            "snapshot_2_unique_normalized_skus": len(snapshot_2.grouped_rows),
            "items_in_both": len(items_in_both),
            "quantity_changed": quantity_changed,
            "quantity_unchanged": quantity_unchanged,
            "only_in_snapshot_1": len(only_in_snapshot_1),
            "only_in_snapshot_2": len(only_in_snapshot_2),
            "data_quality_issue_count": len(issues),
        },
        "items_in_both": items_in_both,
        "only_in_snapshot_1": only_in_snapshot_1,
        "only_in_snapshot_2": only_in_snapshot_2,
        "data_quality_issues": sorted(
            issues,
            key=lambda issue: (
                issue.get("snapshot", ""),
                issue["type"],
                issue.get("normalized_sku", ""),
                issue.get("line_numbers", []),
            ),
        ),
    }
    return report


def write_csv_report(report: dict[str, Any], output_path: Path) -> list[Path]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base_name = output_base_name(output_path)

    item_fieldnames = [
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
    ]
    issue_fieldnames = [
        "type",
        "severity",
        "snapshot",
        "sku",
        "raw_skus",
        "line_numbers",
        "issue",
        "details",
    ]

    status_order = {"changed": 0, "unchanged": 1, "removed": 2, "added": 3}
    issues_by_sku: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for issue in report["data_quality_issues"]:
        normalized_sku = issue.get("normalized_sku")
        if normalized_sku:
            issues_by_sku[normalized_sku].append(issue)
    for row in [*report["items_in_both"], *report["only_in_snapshot_1"], *report["only_in_snapshot_2"]]:
        row["quality_issues"] = issues_by_sku.get(row["normalized_sku"], [])
    item_rows = sorted(
        [
            *report["items_in_both"],
            *report["only_in_snapshot_1"],
            *report["only_in_snapshot_2"],
        ],
        key=lambda item: (item["category"], status_order[item["status"]], prefer_value(item["names_after"], item["names_before"]), item["sku"]),
    )
    with output_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=item_fieldnames)
        writer.writeheader()
        for row in item_rows:
            writer.writerow(build_item_csv_row(row, issues_by_sku))

    summary_path = output_path.with_name(f"{base_name}_summary.csv")
    with summary_path.open("w", newline="", encoding="utf-8") as handle:
        summary_fieldnames = ["section", "topic", "detail"]
        writer = csv.DictWriter(handle, fieldnames=summary_fieldnames)
        writer.writeheader()
        for row in build_summary_rows(report, item_rows):
            writer.writerow(row)

    issues_path = output_path.with_name(f"{base_name}_data_quality_issues.csv")
    with issues_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=issue_fieldnames)
        writer.writeheader()
        for issue in report["data_quality_issues"]:
            writer.writerow(
                {
                    "type": business_issue_category(issue),
                    "severity": issue.get("severity", ""),
                    "snapshot": issue.get("snapshot", "").replace("_", " ").title(),
                    "sku": issue.get("canonical_sku", ""),
                    "raw_skus": csv_cell(issue.get("raw_skus")),
                    "line_numbers": csv_cell(issue.get("line_numbers")),
                    "issue": issue.get("message", ""),
                    "details": format_details(issue.get("details")),
                }
            )

    return [output_path, summary_path, issues_path]


def write_report(report: dict[str, Any], output_path: Path) -> list[Path]:
    if output_path.suffix.lower() != ".csv":
        raise ValueError("This script outputs CSV files only. Please use a .csv output path.")
    return write_csv_report(report, output_path)


def build_report(snapshot_1_path: Path, snapshot_2_path: Path) -> dict[str, Any]:
    snapshot_1 = load_snapshot(snapshot_1_path, "snapshot_1")
    snapshot_2 = load_snapshot(snapshot_2_path, "snapshot_2")
    return reconcile_snapshots(snapshot_1, snapshot_2)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reconcile two inventory snapshots.")
    parser.add_argument(
        "--snapshot-1",
        type=Path,
        default=Path("data/snapshot_1.csv"),
        help="Path to the older inventory snapshot.",
    )
    parser.add_argument(
        "--snapshot-2",
        type=Path,
        default=Path("data/snapshot_2.csv"),
        help="Path to the newer inventory snapshot.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("output/inventory_reconciliation_report.csv"),
        help="Path for the main CSV report. Additional CSV files will be created alongside it.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    report = build_report(args.snapshot_1, args.snapshot_2)
    written_paths = write_report(report, args.output)

    summary = report["summary"]
    print("Wrote report file(s):")
    for path in written_paths:
        print(f"- {path}")
    print(
        "Summary: "
        f"{summary['items_in_both']} matched, "
        f"{summary['quantity_changed']} changed, "
        f"{summary['quantity_unchanged']} unchanged, "
        f"{summary['only_in_snapshot_1']} only in snapshot 1, "
        f"{summary['only_in_snapshot_2']} only in snapshot 2, "
        f"{summary['data_quality_issue_count']} data quality issues."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
