"""SQLite persistence for extracted invoices, line items, and anomalies.

Uses only the standard library. Upserts are keyed on
``(vendor_name, invoice_number)`` so re-ingesting the same document is
idempotent, while the ``ingestions`` log keeps track of every source file
that produced a given invoice — which is what lets the anomaly engine
catch the same invoice number arriving from two different files.
"""

from __future__ import annotations

import csv
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from .models import Anomaly, Invoice

_SCHEMA = """
CREATE TABLE IF NOT EXISTS invoices (
    id              INTEGER PRIMARY KEY,
    vendor_name     TEXT NOT NULL,
    invoice_number  TEXT NOT NULL,
    vendor_email    TEXT,
    issue_date      TEXT NOT NULL,
    due_date        TEXT,
    currency        TEXT NOT NULL,
    subtotal        REAL NOT NULL,
    tax             REAL,
    total           REAL NOT NULL,
    extraction_notes TEXT,
    source_file     TEXT NOT NULL,
    ingested_at     TEXT NOT NULL,
    UNIQUE (vendor_name, invoice_number)
);

CREATE TABLE IF NOT EXISTS line_items (
    id          INTEGER PRIMARY KEY,
    invoice_id  INTEGER NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    quantity    REAL NOT NULL,
    unit_price  REAL NOT NULL,
    amount      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS ingestions (
    id              INTEGER PRIMARY KEY,
    vendor_name     TEXT NOT NULL,
    invoice_number  TEXT NOT NULL,
    source_file     TEXT NOT NULL,
    ingested_at     TEXT NOT NULL,
    UNIQUE (vendor_name, invoice_number, source_file)
);

CREATE TABLE IF NOT EXISTS anomalies (
    id              INTEGER PRIMARY KEY,
    invoice_number  TEXT NOT NULL,
    kind            TEXT NOT NULL,
    detail          TEXT NOT NULL,
    severity        TEXT NOT NULL,
    detected_at     TEXT NOT NULL
);
"""

EXPORTED_TABLES = ("invoices", "line_items")


def _utcnow() -> str:
    """Current UTC time as an ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Open (and if needed initialize) the pipeline database."""
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(_SCHEMA)
    return conn


def upsert_invoice(conn: sqlite3.Connection, invoice: Invoice, source_file: str) -> int:
    """Insert or update one invoice keyed on (vendor_name, invoice_number).

    Line items are replaced wholesale, and the ingestion is logged so the
    anomaly engine can later detect the same invoice number arriving from
    multiple distinct source files. Returns the invoice row id.
    """
    now = _utcnow()
    conn.execute(
        """
        INSERT INTO invoices (
            vendor_name, invoice_number, vendor_email, issue_date, due_date,
            currency, subtotal, tax, total, extraction_notes, source_file, ingested_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (vendor_name, invoice_number) DO UPDATE SET
            vendor_email = excluded.vendor_email,
            issue_date = excluded.issue_date,
            due_date = excluded.due_date,
            currency = excluded.currency,
            subtotal = excluded.subtotal,
            tax = excluded.tax,
            total = excluded.total,
            extraction_notes = excluded.extraction_notes,
            source_file = excluded.source_file,
            ingested_at = excluded.ingested_at
        """,
        (
            invoice.vendor_name,
            invoice.invoice_number,
            invoice.vendor_email,
            invoice.issue_date,
            invoice.due_date,
            invoice.currency,
            invoice.subtotal,
            invoice.tax,
            invoice.total,
            invoice.extraction_notes,
            source_file,
            now,
        ),
    )
    row = conn.execute(
        "SELECT id FROM invoices WHERE vendor_name = ? AND invoice_number = ?",
        (invoice.vendor_name, invoice.invoice_number),
    ).fetchone()
    invoice_id = int(row["id"])

    conn.execute("DELETE FROM line_items WHERE invoice_id = ?", (invoice_id,))
    conn.executemany(
        """
        INSERT INTO line_items (invoice_id, description, quantity, unit_price, amount)
        VALUES (?, ?, ?, ?, ?)
        """,
        [
            (invoice_id, item.description, item.quantity, item.unit_price, item.amount)
            for item in invoice.line_items
        ],
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO ingestions (vendor_name, invoice_number, source_file, ingested_at)
        VALUES (?, ?, ?, ?)
        """,
        (invoice.vendor_name, invoice.invoice_number, source_file, now),
    )
    conn.commit()
    return invoice_id


def replace_anomalies(conn: sqlite3.Connection, anomalies: Iterable[Anomaly]) -> None:
    """Replace the stored anomaly set with the results of a fresh scan."""
    now = _utcnow()
    conn.execute("DELETE FROM anomalies")
    conn.executemany(
        """
        INSERT INTO anomalies (invoice_number, kind, detail, severity, detected_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        [(a.invoice_number, a.kind.value, a.detail, a.severity.value, now) for a in anomalies],
    )
    conn.commit()


def export_csv(conn: sqlite3.Connection, csv_dir: str | Path) -> list[Path]:
    """Export the invoices and line_items tables to CSV files.

    Returns the paths of the files written.
    """
    out_dir = Path(csv_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for table in EXPORTED_TABLES:
        cursor = conn.execute(f"SELECT * FROM {table}")  # noqa: S608 — fixed table names
        header = [col[0] for col in cursor.description]
        out_path = out_dir / f"{table}.csv"
        with out_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(header)
            writer.writerows(cursor)
        written.append(out_path)
    return written
