---
name: scan-pink-to-red
description: Scan Restricted to Classified and Classified to Covert CS2 trade-ups in this repo. Use when asked to look for pink-to-red style opportunities, run a daily scan, or compare EV and ROI on higher-tier contracts.
---

# Scan Pink To Red

Use the repo root as the working directory.

1. Make sure skins and prices are already imported.
2. For Restricted to Classified, run `python -m cs_tradeup.cli.main scan-tradeups --rarity Restricted`.
3. For Classified to Covert, run `python -m cs_tradeup.cli.main scan-tradeups --rarity Classified`.
4. Prefer `--steam-fee` for realistic daily-use scans unless the user asks for raw market math.
5. Export CSV and JSON together when the user wants a repeatable report set.
6. Call out stale-price, thin-data, and missing-output warnings in the summary.
