# Inventory Reconciliation

This repository contains a Python solution for reconciling two warehouse inventory snapshots taken one week apart.

## What This Does

The reconciliation process:
- normalizes two snapshot files with different column names
- matches inventory records by normalized SKU
- identifies items present in both snapshots
- highlights quantity changes, removed items, and newly added items
- flags data quality issues such as duplicate SKUs, whitespace issues, negative quantities, and SKU formatting differences
- writes business-friendly CSV outputs for review

## Repository Contents

- `reconcile.py`  
  Main reconciliation script.
- `data/`  
  Source inventory snapshots.
- `tests/test_reconcile.py`  
  Unit tests for the reconciliation logic.
- `output/inventory_reconciliation_report.csv`  
  Main reconciliation output.
- `output/inventory_reconciliation_summary.csv`  
  Summary of approach, decisions, assumptions, and findings.
- `output/inventory_reconciliation_data_quality_issues.csv`  
  Detailed log of data quality issues found.
- `NOTES.md`  
  Brief write-up covering key decisions, assumptions, data quality findings, and approach.

## How To Run

From the repository root:

```bash
python3 reconcile.py
