# PLANS.md

## Milestone 1

Deliver the smallest complete CLI milestone:

1. Import sample skin metadata from CSV
2. Import sample price data from CSV
3. Scan valid trade-ups
4. Rank by EV, ROI, and chance to profit
5. Export results to CSV

Success criteria:

- A fresh checkout can run the sample CSV flow from the README
- The scanner returns valid ranked trade-ups from imported local data
- Results can be opened in spreadsheet tools via CSV export
- Unit tests cover trade-up validity, mixed-collection odds, float math, and EV plus fee handling
