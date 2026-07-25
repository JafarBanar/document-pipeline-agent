"""Claude-backed extraction of structured invoice data from documents.

The Anthropic client is constructed lazily so that importing this module
(and the rest of the package) never requires ``ANTHROPIC_API_KEY`` — the
key is only needed once :func:`extract_invoice` actually runs.
"""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any, Optional

import anthropic

from .models import Invoice

MODEL = "claude-opus-4-8"
MAX_TOKENS = 4096

PDF_SUFFIXES = {".pdf"}
TEXT_SUFFIXES = {".txt", ".md"}
SUPPORTED_SUFFIXES = PDF_SUFFIXES | TEXT_SUFFIXES

EXTRACTION_PROMPT = """\
Extract the invoice data from the attached document into the requested schema.

Rules:
- Extract exactly what is written on the document. Never invent, estimate, or
  "correct" values — if the document's arithmetic looks wrong, record the
  stated numbers anyway; downstream checks handle validation.
- Record all dates as ISO 8601 strings (YYYY-MM-DD).
- If the currency is shown as a symbol, map it to its ISO 4217 code.
- If anything is ambiguous, illegible, or required an assumption (e.g. an
  unlabeled date, a currency inferred from an address), describe it briefly
  in extraction_notes. Otherwise leave extraction_notes unset.
- If the document is an email forward or a receipt, extract the underlying
  invoice/receipt data, not the email metadata.
"""


class UnsupportedFileTypeError(ValueError):
    """Raised when a file's extension is not one the pipeline can ingest."""


class ExtractionError(RuntimeError):
    """Raised when the model returns no parsable structured output."""


_client: Optional[anthropic.Anthropic] = None


def _get_client() -> anthropic.Anthropic:
    """Return a shared Anthropic client, creating it on first use."""
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def build_content_blocks(path: Path) -> list[dict[str, Any]]:
    """Build the user-message content blocks for one input file.

    PDFs are passed as a base64 document block; plain-text formats are
    inlined as text. The document always precedes the instruction text.
    """
    suffix = path.suffix.lower()
    if suffix in PDF_SUFFIXES:
        pdf_b64 = base64.standard_b64encode(path.read_bytes()).decode()
        document_block: dict[str, Any] = {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": pdf_b64,
            },
        }
    elif suffix in TEXT_SUFFIXES:
        text = path.read_text(encoding="utf-8")
        document_block = {
            "type": "text",
            "text": f"<document filename={path.name!r}>\n{text}\n</document>",
        }
    else:
        supported = ", ".join(sorted(SUPPORTED_SUFFIXES))
        raise UnsupportedFileTypeError(
            f"Cannot ingest {path.name!r}: unsupported file type {suffix!r} "
            f"(supported: {supported})"
        )
    return [document_block, {"type": "text", "text": EXTRACTION_PROMPT}]


def extract_invoice(path: Path) -> Invoice:
    """Extract one :class:`Invoice` from a document file via Claude.

    Raises :class:`UnsupportedFileTypeError` for unknown file types,
    :class:`ExtractionError` when the model produces no parsable output,
    and the Anthropic SDK's typed exceptions on API failures.
    """
    content_blocks = build_content_blocks(path)
    response = _get_client().messages.parse(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": content_blocks}],
        output_format=Invoice,
    )
    invoice = response.parsed_output
    if invoice is None:
        raise ExtractionError(f"Model returned no parsable invoice for {path.name!r}")
    return invoice
