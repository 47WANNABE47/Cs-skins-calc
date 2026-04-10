---
name: import-latest-prices
description: Import the latest local CS2 price file into this repo using the canonical CSV or pasted-table workflow. Use when asked to refresh price data, ingest a new daily export, or validate a real market-data import before scanning.
---

# Import Latest Prices

Use the repo root as the working directory.

1. Inspect the input file path and choose `--format canonical-csv` for the documented CSV schema or `--format pasted-table` for tab-delimited pasted tables.
2. Run `python -m cs_tradeup.cli.main import-prices <path> --format <format>`.
3. If the import succeeds with warnings, surface them clearly.
4. Run `python -m cs_tradeup.cli.main validate-data` afterward when the user wants confidence checks.
5. Do not invent missing columns or silently coerce bad timestamps. Let the importer report row-level errors.
