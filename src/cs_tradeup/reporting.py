"""Structured reporting for scans."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from cs_tradeup.cli.formatting import result_to_dict
from cs_tradeup.diagnostics import ScanDiagnostics
from cs_tradeup.models.tradeup import TradeUpResult
from cs_tradeup.validation import PriceDataValidationReport, ScanQualitySummary, ScanValidationReport


@dataclass(slots=True, frozen=True)
class ScanReport:
    generated_at: str
    options: dict[str, object]
    quality_summary: dict[str, int]
    price_validation_warnings: tuple[str, ...]
    scan_validation_warnings: tuple[str, ...]
    scan_validation_summary: dict[str, int]
    scan_validation_issues: tuple[dict[str, object], ...]
    diagnostics: dict[str, object] | None
    result_count: int
    results: list[dict[str, object]]


def build_scan_report(
    *,
    generated_at: str,
    options: dict[str, object],
    quality_summary: ScanQualitySummary,
    price_validation: PriceDataValidationReport,
    scan_validation: ScanValidationReport,
    diagnostics: ScanDiagnostics | None = None,
    results: list[TradeUpResult],
) -> ScanReport:
    return ScanReport(
        generated_at=generated_at,
        options=options,
        quality_summary=asdict(quality_summary),
        price_validation_warnings=price_validation.warnings,
        scan_validation_warnings=scan_validation.warnings,
        scan_validation_summary={
            "verified_results": int(getattr(scan_validation, "verified_results", 0)),
            "flagged_results": int(getattr(scan_validation, "flagged_results", 0)),
            "warning_count": len(scan_validation.warnings),
        },
        scan_validation_issues=tuple(asdict(issue) for issue in getattr(scan_validation, "issues", ())),
        diagnostics=None if diagnostics is None else asdict(diagnostics),
        result_count=len(results),
        results=[result_to_dict(result, index + 1) for index, result in enumerate(results)],
    )


def export_scan_report(path: str | Path, report: ScanReport) -> None:
    Path(path).write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
