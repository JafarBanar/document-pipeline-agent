"""Deterministic anomaly rules run against the SQLite store.

These checks are pure Python on already-extracted data — no model calls.
The AI reads the documents; arithmetic, deduplication, and outlier logic
stay in plain code so results are exact and reproducible.
"""

from __future__ import annotations

import sqlite3
import statistics

from .models import Anomaly, AnomalyKind, Severity

#: Maximum absolute difference tolerated when comparing stated amounts.
AMOUNT_TOLERANCE = 0.01

#: An invoice total this many times above the vendor's median is an outlier.
OUTLIER_MULTIPLIER = 3.0

#: Minimum number of *other* invoices from a vendor before outlier checks apply.
MIN_PRIOR_INVOICES = 3

#: Text columns that must be non-empty on every stored invoice.
REQUIRED_TEXT_FIELDS = ("invoice_number", "vendor_name", "issue_date", "currency")


def check_duplicate_invoice_numbers(conn: sqlite3.Connection) -> list[Anomaly]:
    """Flag an invoice number seen for the same vendor in multiple source files."""
    rows = conn.execute(
        """
        SELECT vendor_name, invoice_number,
               GROUP_CONCAT(source_file, ', ') AS sources,
               COUNT(DISTINCT source_file) AS file_count
        FROM ingestions
        GROUP BY vendor_name, invoice_number
        HAVING file_count > 1
        ORDER BY vendor_name, invoice_number
        """
    ).fetchall()
    return [
        Anomaly(
            invoice_number=row["invoice_number"],
            kind=AnomalyKind.DUPLICATE_INVOICE_NUMBER,
            detail=(
                f"Invoice {row['invoice_number']} from {row['vendor_name']} appears in "
                f"{row['file_count']} different source files ({row['sources']}) — "
                "possible duplicate billing."
            ),
            severity=Severity.CRITICAL,
        )
        for row in rows
    ]


def check_arithmetic(conn: sqlite3.Connection) -> list[Anomaly]:
    """Flag invoices whose stated amounts do not add up.

    Two independent checks per invoice: the line items must sum to the
    subtotal, and subtotal plus tax must equal the total, each within
    :data:`AMOUNT_TOLERANCE`.
    """
    rows = conn.execute(
        """
        SELECT i.invoice_number, i.vendor_name, i.subtotal, i.tax, i.total,
               COALESCE(SUM(li.amount), 0) AS items_sum,
               COUNT(li.id) AS item_count
        FROM invoices i
        LEFT JOIN line_items li ON li.invoice_id = i.id
        GROUP BY i.id
        ORDER BY i.vendor_name, i.invoice_number
        """
    ).fetchall()
    findings: list[Anomaly] = []
    for row in rows:
        if row["item_count"] > 0:
            diff = abs(row["items_sum"] - row["subtotal"])
            if diff > AMOUNT_TOLERANCE:
                findings.append(
                    Anomaly(
                        invoice_number=row["invoice_number"],
                        kind=AnomalyKind.ARITHMETIC_MISMATCH,
                        detail=(
                            f"Line items sum to {row['items_sum']:.2f} but the stated "
                            f"subtotal is {row['subtotal']:.2f} "
                            f"(off by {diff:.2f}, vendor: {row['vendor_name']})."
                        ),
                        severity=Severity.CRITICAL,
                    )
                )
        expected_total = row["subtotal"] + (row["tax"] or 0.0)
        diff = abs(expected_total - row["total"])
        if diff > AMOUNT_TOLERANCE:
            findings.append(
                Anomaly(
                    invoice_number=row["invoice_number"],
                    kind=AnomalyKind.ARITHMETIC_MISMATCH,
                    detail=(
                        f"Subtotal + tax is {expected_total:.2f} but the stated total "
                        f"is {row['total']:.2f} "
                        f"(off by {diff:.2f}, vendor: {row['vendor_name']})."
                    ),
                    severity=Severity.CRITICAL,
                )
            )
    return findings


def check_date_consistency(conn: sqlite3.Connection) -> list[Anomaly]:
    """Flag invoices whose due date falls before their issue date.

    Dates are stored as ISO 8601 strings, so lexicographic comparison is
    chronological comparison.
    """
    rows = conn.execute(
        """
        SELECT invoice_number, vendor_name, issue_date, due_date
        FROM invoices
        WHERE due_date IS NOT NULL AND due_date < issue_date
        ORDER BY vendor_name, invoice_number
        """
    ).fetchall()
    return [
        Anomaly(
            invoice_number=row["invoice_number"],
            kind=AnomalyKind.DATE_INCONSISTENCY,
            detail=(
                f"Due date {row['due_date']} is earlier than issue date "
                f"{row['issue_date']} (vendor: {row['vendor_name']})."
            ),
            severity=Severity.WARNING,
        )
        for row in rows
    ]


def check_total_outliers(conn: sqlite3.Connection) -> list[Anomaly]:
    """Flag invoices far above a vendor's historical norm.

    An invoice is an outlier when its total exceeds
    :data:`OUTLIER_MULTIPLIER` times the median of the vendor's *other*
    invoices — and only once the vendor has at least
    :data:`MIN_PRIOR_INVOICES` other invoices on record, so a small sample
    can't produce noise.
    """
    rows = conn.execute(
        "SELECT invoice_number, vendor_name, total FROM invoices ORDER BY vendor_name, invoice_number"
    ).fetchall()
    by_vendor: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        by_vendor.setdefault(row["vendor_name"], []).append(row)

    findings: list[Anomaly] = []
    for vendor, vendor_rows in by_vendor.items():
        for row in vendor_rows:
            priors = [r["total"] for r in vendor_rows if r is not row]
            if len(priors) < MIN_PRIOR_INVOICES:
                continue
            median_total = statistics.median(priors)
            if median_total > 0 and row["total"] > OUTLIER_MULTIPLIER * median_total:
                findings.append(
                    Anomaly(
                        invoice_number=row["invoice_number"],
                        kind=AnomalyKind.TOTAL_OUTLIER,
                        detail=(
                            f"Total {row['total']:.2f} is more than {OUTLIER_MULTIPLIER:g}x "
                            f"the median ({median_total:.2f}) of {len(priors)} other "
                            f"invoices from {vendor}."
                        ),
                        severity=Severity.WARNING,
                    )
                )
    return findings


def check_missing_fields(conn: sqlite3.Connection) -> list[Anomaly]:
    """Flag invoices with empty required fields or a non-positive total."""
    rows = conn.execute(
        "SELECT invoice_number, vendor_name, issue_date, currency, total FROM invoices"
    ).fetchall()
    findings: list[Anomaly] = []
    for row in rows:
        missing = [
            field for field in REQUIRED_TEXT_FIELDS if not (row[field] or "").strip()
        ]
        if missing:
            findings.append(
                Anomaly(
                    invoice_number=row["invoice_number"] or "(unknown)",
                    kind=AnomalyKind.MISSING_FIELD,
                    detail=(
                        f"Required field(s) missing or empty: {', '.join(missing)} "
                        f"(vendor: {row['vendor_name'] or '(unknown)'})."
                    ),
                    severity=Severity.WARNING,
                )
            )
        if row["total"] is None or row["total"] <= 0:
            findings.append(
                Anomaly(
                    invoice_number=row["invoice_number"] or "(unknown)",
                    kind=AnomalyKind.MISSING_FIELD,
                    detail=(
                        f"Total is missing or non-positive ({row['total']!r}, "
                        f"vendor: {row['vendor_name'] or '(unknown)'})."
                    ),
                    severity=Severity.WARNING,
                )
            )
    return findings


def run_all_checks(conn: sqlite3.Connection) -> list[Anomaly]:
    """Run every rule against the database and return all findings."""
    findings: list[Anomaly] = []
    findings.extend(check_duplicate_invoice_numbers(conn))
    findings.extend(check_arithmetic(conn))
    findings.extend(check_date_consistency(conn))
    findings.extend(check_total_outliers(conn))
    findings.extend(check_missing_fields(conn))
    return findings
