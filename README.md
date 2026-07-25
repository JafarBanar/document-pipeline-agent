# document-pipeline-agent

Turn a folder of messy supplier invoices into a clean SQLite database, CSV exports, and an anomaly report — with Claude doing the reading and plain Python doing the checking.

## The problem

Small businesses receive supplier invoices as PDFs, plain-text emails, forwarded threads, and till receipts — every vendor with its own layout. Keying them into a spreadsheet by hand is slow, and the errors that matter (a duplicate invoice paid twice, a total that doesn't match its line items) are exactly the ones a tired human misses. This pipeline does the data entry and runs the checks a careful bookkeeper would.

## What it does

- **Extracts** structured data (vendor, dates, currency, line items, totals) from `.pdf`, `.txt`, and `.md` documents using Claude with a schema-enforced output — including awkward inputs like email forwards and receipt-style layouts.
- **Stores** everything in SQLite with idempotent upserts keyed on `(vendor, invoice number)`, so re-running an ingest never creates duplicates.
- **Exports** the `invoices` and `line_items` tables to CSV for your spreadsheet or accounting tool.
- **Flags anomalies** with deterministic rule checks:
  - the same invoice number arriving from two different files (possible double billing)
  - line items that don't sum to the stated subtotal, or subtotal + tax ≠ total
  - a due date earlier than the issue date
  - a total more than 3x the vendor's historical median (once enough history exists)
  - missing required fields
- **Reports** each run as Markdown, grouped by severity:

```markdown
# docpipe run report

Generated: 2026-07-24 14:02 UTC

## Files processed (6)

- `brightline_bl-1042.txt`
- `brightline_bl-1042_forwarded.txt`
- `northgate_inv-2481.txt`
- `northgate_inv-2515.txt`
- `verdant_vo-0339.txt`
- `verdant_vo-0351.txt`

## Extraction summary (5 invoices)

| Vendor | Invoice # | Issued | Due | Total | Source file |
|---|---|---|---|---:|---|
| Brightline Logistics LLC | BL-1042 | 2026-06-10 | 2026-06-24 | USD 392.00 | `brightline_bl-1042_forwarded.txt` |
| Northgate Paper Supply Co. | INV-2481 | 2026-06-02 | 2026-07-02 | USD 408.00 | `northgate_inv-2481.txt` |
| Northgate Paper Supply Co. | INV-2515 | 2026-06-20 | 2026-07-20 | USD 434.00 | `northgate_inv-2515.txt` |
| Verdant Office Interiors | VO-0339 | 2026-06-18 | 2026-05-18 | USD 181.74 | `verdant_vo-0339.txt` |
| Verdant Office Interiors | VO-0351 | 2026-07-01 | 2026-07-31 | USD 462.21 | `verdant_vo-0351.txt` |

## Anomalies (3)

### Critical (2)

- **duplicate_invoice_number** — `BL-1042`: Invoice BL-1042 from Brightline Logistics LLC appears in 2 different source files (brightline_bl-1042.txt, brightline_bl-1042_forwarded.txt) — possible duplicate billing.
- **arithmetic_mismatch** — `INV-2515`: Line items sum to 464.00 but the stated subtotal is 434.00 (off by 30.00, vendor: Northgate Paper Supply Co.).

### Warning (1)

- **date_inconsistency** — `VO-0339`: Due date 2026-05-18 is earlier than issue date 2026-06-18 (vendor: Verdant Office Interiors).
```

## Quickstart

Requires Python 3.10+ and an [Anthropic API key](https://platform.claude.com/).

```bash
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...            # or copy .env.example to .env and source it
python -m docpipe ingest examples/ --report-out reports/run.md
```

Then export the structured data:

```bash
python -m docpipe export --csv-dir exports/
```

Re-run the anomaly scan any time without touching the API:

```bash
python -m docpipe report
```

The bundled `examples/` folder contains six fictional invoices from three vendors, with three problems planted on purpose so the demo exercises the anomaly engine: the Brightline invoice `BL-1042` appears twice (once as a plain invoice, once inside a forwarded email), Northgate's `INV-2515` has line items that sum to 464.00 against a stated total of 434.00, and Verdant's receipt `VO-0339` is due a month before it was issued.

## How extraction works

Each document goes to Claude (`claude-opus-4-8`) in a single request — PDFs as a native document block (no OCR step, no layout heuristics), text files inline — and the response is constrained to a Pydantic schema via the SDK's structured-output parse helper, so what comes back is always a validated `Invoice` object, never free text to post-process. The prompt instructs the model to transcribe exactly what the document says, record dates as ISO strings, and note anything ambiguous in an `extraction_notes` field rather than guessing. Everything after that is deterministic Python: arithmetic verification, deduplication, date logic, and outlier detection run as SQL and stdlib code against the database. That split is deliberate — a language model is the right tool for reading a receipt with a crooked layout, and the wrong tool for deciding whether 329.00 + 88.50 + 46.50 equals 434.00. AI for perception, plain code for judgment, and every flag in the report is reproducible.

## Architecture

```mermaid
flowchart LR
    A[Input files\n.pdf / .txt / .md] --> B[Extract\nClaude structured output]
    B --> C[(SQLite\ninvoices + line_items)]
    C --> D[Anomaly rules\npure Python]
    D --> E[Markdown report]
    C --> F[CSV export]
```

## Project structure

```
document-pipeline-agent/
├── docpipe/
│   ├── __init__.py      # package exports
│   ├── __main__.py      # python -m docpipe
│   ├── models.py        # Pydantic schemas (Invoice, LineItem, Anomaly)
│   ├── extract.py       # content-block building + Claude structured extraction
│   ├── store.py         # SQLite schema, idempotent upserts, CSV export
│   ├── anomalies.py     # deterministic rule checks
│   ├── report.py        # Markdown run reports
│   └── cli.py           # argparse CLI (ingest / export / report)
├── examples/            # 6 sample invoices, 3 planted anomalies
├── requirements.txt
├── .env.example
└── LICENSE
```

## License

MIT — see [LICENSE](LICENSE).
