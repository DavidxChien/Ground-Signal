# Inventory Reconciliation Notes

## Key Decisions / Assumptions

I normalized both snapshots into a shared structure before comparing them because the column names do not match between files. I matched rows on a normalized SKU key that removes punctuation and standardizes case, which lets values like `SKU-005` and `SKU005` reconcile to the same underlying item. I also chose to aggregate duplicate rows within a snapshot rather than fail the reconciliation entirely, while still flagging those duplicates as quality issues.

## Data Quality Issues Found

The snapshots use different column names, so schema normalization is required. I also found leading and trailing whitespace in some item names, several raw SKU formatting differences across snapshots, one duplicate SKU in snapshot 2, one negative quantity, and a few decimal-formatted quantity strings for whole-number inventory counts. The duplicate `SKU-045` record is the clearest item to review manually because it combines a duplicate row, a negative quantity, and conflicting item names.

## How I Approached The Problem

I built the solution as a small Python script using the standard library so it is easy to run and review. The workflow is: load each CSV, normalize the schema, group rows by normalized SKU, compare the grouped records, and then write the reconciliation results plus the quality issues into CSV outputs. I also added unit tests for the matching logic, quantity changes, and duplicate handling.
