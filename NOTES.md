# Inventory Reconciliation Notes

## Key Decisions / Assumptions

I normalized both snapshots into a shared structure before comparing them, because the column names do not match between files. I matched records on a normalized SKU key that removes punctuation and standardizes case. That means values like `SKU-005`, `SKU005`, and `sku-008` can still reconcile to the same underlying item, while the raw-format mismatch is preserved as a flagged issue. I also chose to aggregate duplicate rows within the same snapshot rather than fail the reconciliation entirely. That keeps the report usable for a business review, but still surfaces the duplicate as a quality concern.

For quantities, I treated numeric strings such as `70.0` and `80.00` as valid values, since they clearly represent whole-number counts stored in a non-standard format. Invalid or missing quantities would be flagged instead of silently coerced. In the main report, I kept a single business-facing `location` column and used note fields to call out SKU, item-name, or location changes where relevant.

## Data Quality Issues Found

The largest structural issue is schema drift between snapshots: snapshot 1 uses `name`, `quantity`, `location`, and `last_counted`, while snapshot 2 uses `product_name`, `qty`, `warehouse`, and `updated_at`. I also found several row-level issues. Some item names contain leading or trailing whitespace. Three SKUs change raw formatting across snapshots: `SKU-005`/`SKU005`, `SKU-018`/`SKU018`, and `SKU-008`/`sku-008`. Snapshot 2 contains a duplicate `SKU-045`, and one of those duplicate rows has a negative quantity of `-5`. That same SKU also has inconsistent item names (`Multimeter Pro` and `Multimeter Professional`). Finally, snapshot 2 includes decimal-formatted quantity strings for items that appear to be whole-number inventory counts.

At the report level, the reconciliation found 73 matched items, 71 quantity decreases, 2 unchanged items, 2 removed items (`SKU-025`, `SKU-026`), and 5 new items (`SKU-076` through `SKU-080`). The unchanged matched items are `SKU-006` and `SKU-007`.

The category and warehouse cuts add a little more context. `Cables & Connectivity` had the largest net quantity decrease at `-200` units, while `Audio & Streaming` accounted for the most newly added items with 3 new SKUs. `Warehouse C` showed the largest net quantity decrease at `-567` units and also had the highest concentration of data quality issues in this sample. The clearest manual-review candidate is `SKU-045`, which combines duplicate rows, a negative quantity, multiple warehouses, and conflicting item names.

## How I Approached The Problem

I built the solution as a small standard-library Python script so it is easy to review and run. The workflow is: load each CSV, normalize the schema, clean the fields that need light standardization, group rows by normalized SKU, compare the grouped records, then write the results into three CSV outputs. The main file is a stakeholder-friendly reconciliation report, the summary file captures approach, decisions, assumptions, and headline findings, and the issue log isolates the data quality concerns in one place. I also added unit tests to cover SKU normalization, change detection, added and removed items, duplicate handling, and CSV output generation. The full deliverables can be regenerated with `python3 reconcile.py`.
