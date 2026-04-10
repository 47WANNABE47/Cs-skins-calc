"""Optional OCR placeholder kept isolated from the main flow."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class OCRPlaceholder:
    enabled: bool = False

    def parse_screenshot(self, image_path: str | Path) -> list[dict[str, str]]:
        if not self.enabled:
            raise RuntimeError(
                "OCR is intentionally optional and disabled by default. "
                "Enable a future OCR adapter here if you need screenshot parsing."
            )
        raise NotImplementedError("No OCR provider is bundled in the default safe build.")
