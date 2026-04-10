"""Very small HTML table extract helper for manual snapshots."""

from __future__ import annotations

from html.parser import HTMLParser


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_cell = False
        self._current_row: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"td", "th"}:
            self._in_cell = True
        elif tag == "tr":
            self._current_row = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"}:
            self._in_cell = False
        elif tag == "tr" and self._current_row:
            self.rows.append(self._current_row[:])

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            text = data.strip()
            if text:
                self._current_row.append(text)


def parse_html_price_table(html: str) -> list[dict[str, str]]:
    parser = _TableParser()
    parser.feed(html)
    if not parser.rows:
        return []
    header, *body = parser.rows
    normalized = [column.strip().lower().replace(" ", "_") for column in header]
    return [dict(zip(normalized, row)) for row in body if len(row) == len(normalized)]
