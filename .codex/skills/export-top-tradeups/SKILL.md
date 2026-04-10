---
name: export-top-tradeups
description: Export ranked CS2 trade-up results from this repo as CSV and detailed JSON reports. Use when asked to save the top opportunities, produce a repeatable daily report, or hand results off for spreadsheet review.
---

# Export Top Tradeups

1. Run `python -m cs_tradeup.cli.main scan-tradeups` with the user’s filters and ranking metric.
2. Use `--export-csv <file>.csv` for ranked spreadsheet output.
3. Use `--export-json <file>.json` for the detailed per-scan report.
4. Keep file names date-stamped when the user is building a daily workflow.
5. Mention any warnings printed by the scan so exported reports are interpreted correctly.
