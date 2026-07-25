"""Markdown run reports summarizing the pipeline state."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from .models import Anomaly, Severity

_SEVERITY_ORDER = (Severity.CRITICAL, Severity.WARNING, Severity.INFO)
_SEVERITY_HEADINGS = {
    Severity.CRITICAL: "Critical",
    Severity.WARNING: "Warning",
    Severity.INFO: "Info",
}


def build_report(conn: sqlite3.Connection, anomalies: list[Anomaly]) -> str:
    """Render a Markdown report of stored invoices and anomaly findings."""
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = ["# docpipe run report", "", f"Generated: {generated}", ""]

    source_files = [
        row["source_file"]
        for row in conn.execute(
            "SELECT DISTINCT source_file FROM ingestions ORDER BY source_file"
        )
    ]
    lines.append(f"## Files processed ({len(source_files)})")
    lines.append("")
    lines.extend(f"- `{name}`" for name in source_files)
    lines.append("")

    invoices = conn.execute(
        """
        SELECT vendor_name, invoice_number, issue_date, due_date, currency, total, source_file
        FROM invoices
        ORDER BY vendor_name, invoice_number
        """
    ).fetchall()
    lines.append(f"## Extraction summary ({len(invoices)} invoices)")
    lines.append("")
    lines.append("| Vendor | Invoice # | Issued | Due | Total | Source file |")
    lines.append("|---|---|---|---|---:|---|")
    for row in invoices:
        lines.append(
            f"| {row['vendor_name']} | {row['invoice_number']} | {row['issue_date']} "
            f"| {row['due_date'] or '—'} | {row['currency']} {row['total']:.2f} "
            f"| `{row['source_file']}` |"
        )
    lines.append("")

    lines.append(f"## Anomalies ({len(anomalies)})")
    lines.append("")
    if not anomalies:
        lines.append("No anomalies detected.")
        lines.append("")
    else:
        for severity in _SEVERITY_ORDER:
            group = [a for a in anomalies if a.severity is severity]
            if not group:
                continue
            lines.append(f"### {_SEVERITY_HEADINGS[severity]} ({len(group)})")
            lines.append("")
            for anomaly in group:
                lines.append(
                    f"- **{anomaly.kind.value}** — `{anomaly.invoice_number}`: {anomaly.detail}"
                )
            lines.append("")

    return "\n".join(lines)
