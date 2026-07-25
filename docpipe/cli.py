"""Command-line interface: ingest, export, report."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path
from typing import Optional, Sequence

import anthropic

from . import __version__, anomalies, report, store
from .extract import SUPPORTED_SUFFIXES, ExtractionError, extract_invoice

DEFAULT_DB = "docpipe.db"


def _collect_files(paths: Sequence[str]) -> list[Path]:
    """Expand file and directory arguments into a sorted list of input files.

    Directories are scanned (non-recursively) for supported file types;
    files given explicitly are validated against the supported set.
    """
    collected: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            collected.extend(
                child
                for child in sorted(path.iterdir())
                if child.is_file() and child.suffix.lower() in SUPPORTED_SUFFIXES
            )
        elif path.is_file():
            collected.append(path)
        else:
            raise FileNotFoundError(f"No such file or directory: {raw}")
    return collected


def _scan_and_report(conn: sqlite3.Connection, report_out: Optional[str]) -> None:
    """Run the anomaly rules, persist findings, and print/write the report."""
    findings = anomalies.run_all_checks(conn)
    store.replace_anomalies(conn, findings)
    rendered = report.build_report(conn, findings)
    print()
    print(rendered)
    if report_out:
        out_path = Path(report_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(f"Report written to {out_path}")


def cmd_ingest(args: argparse.Namespace) -> int:
    """Extract every input document, store results, then scan for anomalies."""
    try:
        files = _collect_files(args.paths)
    except FileNotFoundError as exc:
        print(f"error: {exc}")
        return 2
    if not files:
        print("No ingestible files found (supported: " + ", ".join(sorted(SUPPORTED_SUFFIXES)) + ").")
        return 2

    conn = store.connect(args.db)
    succeeded = 0
    failed = 0
    try:
        for index, path in enumerate(files, start=1):
            prefix = f"[{index}/{len(files)}] {path}"
            try:
                invoice = extract_invoice(path)
            except anthropic.RateLimitError as exc:
                retry_after = exc.response.headers.get("retry-after", "unknown")
                print(f"{prefix} -> rate limited (retry after {retry_after}s); stopping.")
                failed += len(files) - index + 1
                break
            except anthropic.APIConnectionError:
                print(f"{prefix} -> network error reaching the Claude API; stopping.")
                failed += len(files) - index + 1
                break
            except anthropic.APIStatusError as exc:
                print(f"{prefix} -> API error {exc.status_code}: {exc.message}")
                failed += 1
                continue
            except (ExtractionError, ValueError) as exc:
                print(f"{prefix} -> {exc}")
                failed += 1
                continue
            store.upsert_invoice(conn, invoice, source_file=path.name)
            print(
                f"{prefix} -> {invoice.vendor_name} {invoice.invoice_number} "
                f"({invoice.currency} {invoice.total:.2f})"
            )
            succeeded += 1

        print(f"\nIngested {succeeded} of {len(files)} file(s); {failed} failed.")
        if succeeded:
            _scan_and_report(conn, args.report_out)
    finally:
        conn.close()
    return 0 if failed == 0 else 1


def cmd_export(args: argparse.Namespace) -> int:
    """Export the invoices and line_items tables to CSV."""
    conn = store.connect(args.db)
    try:
        written = store.export_csv(conn, args.csv_dir)
    finally:
        conn.close()
    for path in written:
        print(f"Wrote {path}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """Re-run the anomaly scan against the database and print the report."""
    conn = store.connect(args.db)
    try:
        _scan_and_report(conn, args.report_out)
    finally:
        conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level argument parser."""
    parser = argparse.ArgumentParser(
        prog="docpipe",
        description=(
            "AI document pipeline: extract structured data from invoices with "
            "Claude, store it in SQLite, export CSV, and flag anomalies."
        ),
    )
    parser.add_argument("--version", action="version", version=f"docpipe {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser(
        "ingest", help="Extract and store invoices from files or directories."
    )
    ingest.add_argument("paths", nargs="+", metavar="PATH", help="Input files or directories.")
    ingest.add_argument("--db", default=DEFAULT_DB, help=f"SQLite database path (default: {DEFAULT_DB}).")
    ingest.add_argument("--report-out", metavar="PATH", help="Also write the run report to this file.")
    ingest.set_defaults(func=cmd_ingest)

    export = subparsers.add_parser("export", help="Export stored data to CSV files.")
    export.add_argument("--db", default=DEFAULT_DB, help=f"SQLite database path (default: {DEFAULT_DB}).")
    export.add_argument("--csv-dir", required=True, metavar="DIR", help="Directory to write CSV files into.")
    export.set_defaults(func=cmd_export)

    report_cmd = subparsers.add_parser(
        "report", help="Re-run the anomaly scan and print the run report."
    )
    report_cmd.add_argument("--db", default=DEFAULT_DB, help=f"SQLite database path (default: {DEFAULT_DB}).")
    report_cmd.add_argument("--report-out", metavar="PATH", help="Also write the report to this file.")
    report_cmd.set_defaults(func=cmd_report)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point; returns a process exit code."""
    args = build_parser().parse_args(argv)
    return int(args.func(args))
