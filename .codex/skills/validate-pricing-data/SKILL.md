---
name: validate-pricing-data
description: Validate imported CS2 pricing data in this repo for stale rows, thin data, missing wear-specific prices, and unknown skins. Use when asked whether an import is trustworthy enough for scanning or before a daily report run.
---

# Validate Pricing Data

1. Run `python -m cs_tradeup.cli.main validate-data`.
2. If needed, tighten or relax thresholds with `--stale-after-hours` and `--thin-quantity-threshold`.
3. Treat warnings as confidence signals, not hard failures, unless the user asks for strict gating.
4. Highlight:
   - unknown skins
   - stale prices
   - thin observations or quantity
   - missing wear-specific prices
5. Recommend re-importing fresh data instead of editing stored JSON manually.
