# AGENTS.md

## Repo Layout

- `src/cs_tradeup/models/`: dataclasses and enums for skins, prices, contracts, and results
- `src/cs_tradeup/parsers/`: CSV and JSON import code
- `src/cs_tradeup/pricing/`: price provider abstraction and in-memory implementation
- `src/cs_tradeup/pricing/ingestion.py`: external price-ingestion provider interface
- `src/cs_tradeup/pricing/skinport_provider.py`: Skinport sales-history importer with batching, throttling, cache, and retries
- `src/cs_tradeup/pricing/site_provider.py`: narrow single-site provider with throttling, cache, and retries
- `src/cs_tradeup/tradeups/`: contract validation, mixed-collection odds, float math, scanner
- `src/cs_tradeup/ev/`: result ranking helpers
- `src/cs_tradeup/validation.py`: price-data and scan confidence checks
- `src/cs_tradeup/reporting.py`: detailed scan report generation
- `src/cs_tradeup/metadata.py`: canonical metadata loading, validation, and summary helpers
- `src/cs_tradeup/cli/`: CLI entrypoint and export formatting
- `data/skins_metadata.csv`: canonical trade-up metadata loaded automatically by the app and web UI
- `tests/`: unit tests for Milestone 1 behavior
- `sample_data/`: seed CSV files for quickstart
- `.codex/skills/`: repo-local skills for repeatable daily workflows

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .[dev]
```

## Run, Test, Lint

- Run CLI help: `python -m cs_tradeup.cli.main --help`
- Import skins: `python -m cs_tradeup.cli.main import-skins sample_data\skins.csv`
- Load canonical metadata: `python -m cs_tradeup.cli.main load-metadata sample_data\skins_complete.csv`
- Summarize metadata: `python -m cs_tradeup.cli.main summarize-metadata`
- Validate metadata: `python -m cs_tradeup.cli.main validate-metadata`
- Import prices: `python -m cs_tradeup.cli.main import-prices sample_data\prices.csv --format canonical-csv`
- Refresh automatic Skinport prices: `python -m cs_tradeup.cli.main refresh-skinport-prices --currency EUR --limit-market-hash-names 200`
- Fetch small explicit site list: `python -m cs_tradeup.cli.main fetch-site-prices --base-url https://example.test --market-name "AK-47 | Redline" --market-name "M4A4 | Temukau"`
- Validate pricing: `python -m cs_tradeup.cli.main validate-data --stale-after-hours 24 --thin-quantity-threshold 2`
- Scan and export reports: `python -m cs_tradeup.cli.main scan-tradeups --budget-cap 15 --rank-by ev --export-csv results.csv --export-json scan-report.json`
- Diagnose zero-result scans: `python -m cs_tradeup.cli.main diagnose-scan --debug`
- Run tests: `python -m pytest`
- Lint: no separate linter is configured yet; keep changes small, typed, and test-backed

## Coding Conventions

- Python 3.11+ compatible code only
- Prefer standard library over new dependencies
- Keep core logic typed and side-effect free where practical
- Use dataclasses for core entities
- Keep CLI behavior thin; business logic belongs in application or engine modules
- Prefer CSV/JSON local-file workflows over anything network-dependent
- Reuse the existing `PriceEntry` storage path for automatic providers so scans keep reading from one store
- Keep canonical metadata in `data/skins_metadata.csv` and keep it separate from imported prices
- Treat metadata validation failures or missing output mappings as real blockers, not soft warnings
- Keep price imports strict on schema and timestamps so repeated daily runs fail loudly instead of silently drifting
- Keep automatic provider refreshes on-demand, throttled, cached, and easy to replace with another source later
- Keep site-provider usage narrow: explicit market names only, no category scans, no pagination, no refresh loops

## Definition Of Done

- The documented daily workflow still works from local import through scan and exported reports
- The app and Streamlit UI can confirm metadata health before scanning
- Tests pass with `python -m pytest`
- README quickstart stays accurate
- New behavior is covered by focused unit tests
- Changes do not introduce scraping, background polling, or provider-specific coupling
