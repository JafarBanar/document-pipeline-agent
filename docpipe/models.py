"""Pydantic models shared across the pipeline.

``Invoice`` doubles as the extraction schema handed to Claude's structured
output API, so its field names and descriptions are written for the model
as much as for human readers.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class LineItem(BaseModel):
    """A single billed line on an invoice."""

    description: str = Field(description="What was billed, as written on the document.")
    quantity: float = Field(description="Number of units billed.")
    unit_price: float = Field(description="Price per unit.")
    amount: float = Field(description="Line total as stated on the document.")


class Invoice(BaseModel):
    """Structured representation of one invoice or receipt."""

    invoice_number: str = Field(description="The invoice or receipt number exactly as printed.")
    vendor_name: str = Field(description="Name of the business issuing the invoice.")
    vendor_email: Optional[str] = Field(
        default=None, description="Vendor contact email, if present on the document."
    )
    issue_date: str = Field(description="Date the invoice was issued, as an ISO 8601 date (YYYY-MM-DD).")
    due_date: Optional[str] = Field(
        default=None, description="Payment due date as an ISO 8601 date, if stated."
    )
    currency: str = Field(description="ISO 4217 currency code, e.g. USD or EUR.")
    line_items: list[LineItem] = Field(description="Every billed line on the document.")
    subtotal: float = Field(description="Subtotal before tax, as stated on the document.")
    tax: Optional[float] = Field(default=None, description="Tax amount, if stated.")
    total: float = Field(description="Grand total as stated on the document.")
    extraction_notes: Optional[str] = Field(
        default=None,
        description=(
            "Anything ambiguous, illegible, or assumed during extraction. "
            "Leave unset when the document was unambiguous."
        ),
    )


class AnomalyKind(str, Enum):
    """Categories of problems the rule engine can flag."""

    DUPLICATE_INVOICE_NUMBER = "duplicate_invoice_number"
    ARITHMETIC_MISMATCH = "arithmetic_mismatch"
    DATE_INCONSISTENCY = "date_inconsistency"
    TOTAL_OUTLIER = "total_outlier"
    MISSING_FIELD = "missing_field"


class Severity(str, Enum):
    """How urgently a flagged anomaly should be reviewed."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class Anomaly(BaseModel):
    """One finding produced by the rule engine for a stored invoice."""

    invoice_number: str
    kind: AnomalyKind
    detail: str
    severity: Severity
