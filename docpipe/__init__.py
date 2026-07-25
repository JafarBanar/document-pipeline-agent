"""docpipe — an AI document pipeline for supplier invoices.

Extracts structured data from messy invoice documents (PDF or plain text)
with Claude, stores it in SQLite, exports CSV, and flags anomalies with
deterministic rule checks.
"""

from .models import Anomaly, AnomalyKind, Invoice, LineItem, Severity

__version__ = "0.1.0"

__all__ = [
    "Anomaly",
    "AnomalyKind",
    "Invoice",
    "LineItem",
    "Severity",
    "__version__",
]
