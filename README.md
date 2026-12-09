# Local Llama Chat and Well Report Search

This app keeps chat, report extraction, embeddings, and document storage on the local machine. It uses Ollama with `llama3.2`, ChromaDB for semantic retrieval, and SQLite for exact well-record lookups.

## Project layout

```text
agent/          planning loop, tool validation, execution, and answer formatting
tools/          calculator, weather, and well-report search adapters
rag/            PDF/DOCX reading, parsing, indexing, embeddings, and search
documents/      local reports (PDF and DOCX); scanned by search tools
extracted_data/ structured SQLite records and extraction metadata
chroma_db/      persistent local vector database
web/            FastAPI-served browser chat and report-upload UI
tests/          agent, API, extraction, indexing, and search tests
```

The root `calculator.py` and `weather.py` are compatibility imports for existing code. Agent modules can be imported with `from agent import run_agent`.

## Install

Requirements: Python 3.10+, Ollama, and the Llama model. Install the models and Python dependencies:

```powershell
ollama pull llama3.2
ollama pull nomic-embed-text
python -m pip install -r requirements.txt
```

The embedding model is used only for local Chroma indexing and search. Set `OLLAMA_URL`, `OLLAMA_EMBEDDING_MODEL`, `WELL_DOCUMENTS_DIR`, `WELL_DATA_DIR`, or `WELL_CHROMA_DIR` to use different local endpoints or storage folders.

### Scanned PDFs

Selectable-text PDFs are extracted directly. For scanned pages, install the Tesseract OCR application and make sure `tesseract.exe` is on `PATH`; the Python OCR dependencies are installed from `requirements.txt`. If Tesseract is unavailable, indexing skips OCR and records a warning while preserving selectable text and tables. Parsed document blocks are cached by file content so a later “Extract the well data” request can reuse the work from indexing.

## Run

Start Ollama, then launch either interface.

Streamlit:

```powershell
python -m streamlit run app.py --server.address 127.0.0.1
```

FastAPI browser interface:

```powershell
python -m uvicorn server:app --host 127.0.0.1 --port 8765
```

Before indexing reports for semantic search, start Ollama and install the embedding model once:

```powershell
ollama pull nomic-embed-text
```

The web upload panel reports indexing stage and percent while parsing pages and embedding chunks. PDF size, layout, and local hardware affect total time; the progress is live work completed, not a guaranteed 8-10 minute estimate. Re-indexing an unchanged report is skipped when its vector index is complete.

The browser app is at `http://localhost:8765`; the API docs are at `/docs`. Both interfaces accept PDF and DOCX reports. A conflicting same-name upload is rejected; identical uploads are recognized. Alternatively, place reports in `documents/` and ask a report question. Newly added files are scanned on the next relevant search.

## How report search works

The most recently uploaded report is the active report, and chat searches default to that file only. Uploading another report changes the active source. Ask to compare all reports when you want a cross-document search. The planner selects `search_well_data` for exact fields, counts, and values. This searches structured SQLite records without needing embeddings. It selects `search_knowledge` for explanations and semantic questions; this indexes report chunks in Chroma using local Ollama embeddings. Sections are discovered from each report; without a supplied template, the app cannot claim which expected sections are missing. Results carry document names and page citations when available. Word documents do not have reliable page references, so their page is reported as unavailable.

The system preserves source values and flags uncertain table extraction for review; it does not silently correct report data. OCR and table extraction depend on document quality. Review flagged rows before using them as authoritative data.

## Extract a complete report as JSON

Upload a PDF or DOCX with the sidebar control, wait for indexing to finish, then send `Extract the well data`. The `extract_well_data` tool reuses parsed blocks saved during indexing (or parses the file if no cache exists) and returns discovered headings, table rows, and extracted text in JSON. Section and field names are taken from the document; original table headers and cell values are preserved alongside normalized values, units, and page/table references. Unknown sections and fields are included rather than rejected. PDF headings use numbering, capitalization, or visible font emphasis so title-case field/value lines are not each promoted to a section.

The JSON has one `document` object and a list of `sections`. A section contains ordered `content` items: text blocks or tables. Tables list their original `columns`; each row keeps original `values`, interpreted `normalized` fields, and a page/row `source`. For example:

```json
{
  "document": {"name": "well.pdf", "type": "pdf"},
  "sections": [{
    "name": "Drilling Parameters",
    "content": [{
      "type": "table",
      "columns": ["MD Top (ft)", "Operation"],
      "rows": [{
        "values": {"MD Top (ft)": "6200", "Operation": "Set plug"},
        "normalized": {"md_top_ft": 6200, "operation": "Set plug"},
        "source": {"row_number": 1, "record_name": "Set plug"}
      }]
    }]
  }],
  "warnings": []
}
```

Adjacent text lines are grouped to reduce repetition. Small extractions appear as copyable JSON in chat; large extractions are saved under `extracted_data/exports/` and shown with a download button. The full export retains report text, tables, and original values, so it can still be large. For a single field such as the well name, ask for that field in chat instead of requesting the complete export. Scanned-page and embedded-image OCR output is marked for review; OCR can read labels but does not reconstruct schematic geometry or connections. DOCX page numbers are unavailable when the source format does not expose them.

## Agent loop

1. The planner reads only the newest user request and chooses tool steps.
2. Python validates each tool's arguments, executes steps in order, and passes earlier results into later steps.
3. Ollama answers using the original question and tool results.
4. A self-check verifies the planned work and reports tool failures.

The Streamlit interface exposes the plan and self-check in a details panel. The browser chat displays only the answer.

## Checks

Run the automated suite from the project folder:

```powershell
python -m unittest discover -s tests -v
```

There is no sample well report in the current project files, so the tests use generated PDF/DOCX fixtures. Provide the intended sample report to compare extraction and answers against that source.

## Use the reports from Claude Code (MCP server)

A read-only MCP server exposes indexed reports (page-cited passages, exact table rows, data-quality findings) to Claude Code and other MCP clients. Full user guide: [README_PYPI.md](README_PYPI.md).

From PyPI (once published):

```
pip install well-reports-mcp          # or: uvx well-reports-mcp
claude mcp add well-reports --scope user -- well-reports-mcp
well-reports index report.pdf         # needs Ollama; add --tables-only to skip embeddings
```

From a clone of this repo:

```
pip install -e .
claude mcp add well-reports --scope user -- well-reports-mcp
```

Opening a cloned folder in Claude Code also works without `claude mcp add`, because `.mcp.json` is committed. In a clone the server and the web app share this folder's `extracted_data/` and `chroma_db/`; an installed copy uses a per-user data folder (`well-reports where`). Set `WELL_HOME` to override either.

## Sign-in with an authenticator app (web app)

The web app asks for **email + password + 6-digit code**. Install the two extra packages (`pip install -r requirements.txt`) and start the server.

1. Open the app. While no account exists, it asks for the first admin's email, shows a QR code, and you choose a password.
2. Admin: gear > **Users** > enter an email > **Invite**. The person gets an email with a QR code and a one-time link (valid 72 hours). They scan it, choose a password and type the first code.
3. To email invites, set `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` (and `SMTP_SECURITY=ssl` for port 465) in `.env`. Without them the Users panel shows the link to send yourself. Set `APP_URL` if the app is reached by a different address than the admin's browser uses.
4. `WELL_AUTH=off` turns sign-in off (single-user local use). If codes keep failing because the server clock is off and cannot be synced, set `TOTP_WINDOW=2` (accepts codes up to about 75 seconds off); fixing the clock is better.

Passwords are scrypt-hashed, codes work once, five wrong tries lock an email for 5 minutes, sessions last 12 hours and end on restart. The QR code in the email contains the account's secret, so treat the email as sensitive. Use HTTPS if the app is reachable over a network.
