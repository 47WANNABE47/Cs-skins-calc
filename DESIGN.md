# Design Notes

## Extension points

The project is structured so a future live or semi-live provider can be added without changing the trade-up math.

- `cs_tradeup.pricing.provider.PriceProvider` is the main pricing abstraction.
- `InMemoryPriceProvider` is the bundled implementation for imported CSV/JSON data.
- A future provider can fetch cached API responses, marketplace exports, or manually refreshed snapshots and expose the same `get_price()` and `list_input_prices()` methods.

## Why this design

- Domain models are simple dataclasses for minimal dependencies and predictable typing.
- Trade-up validation and float logic live in `tradeups/` and do not know about file formats.
- EV logic depends only on outcomes and fee configuration, which keeps fee presets easy to extend.
- Parsers are isolated so CSV/JSON/HTML/OCR concerns stay outside the core engine.
- The CLI and Streamlit UI both go through `TradeUpApp`, which reduces duplicated application logic.

## Safe future live provider guidance

If you later add a live data source:

- Keep refreshes manual or low-frequency by default.
- Cache responses on disk.
- Respect marketplace terms and rate limits.
- Avoid background polling and anything resembling market abuse.
- Make the provider swappable through configuration rather than hardwiring it into the engine.
