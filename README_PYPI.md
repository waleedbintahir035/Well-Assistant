# well-reports-mcp

A read-only MCP server that gives AI tools (Claude Code, Claude Desktop, Gemini CLI, Cursor...) page-cited evidence from oil and gas well reports you index on your own machine. Nothing is uploaded.

## Install

```
pip install well-reports-mcp          # or: uvx well-reports-mcp
claude mcp add well-reports --scope user -- well-reports-mcp
```

## Index your reports (once per report)

Semantic search uses a local [Ollama](https://ollama.com) embedding model:

```
ollama pull nomic-embed-text
well-reports index report.pdf other.docx
well-reports list
```

No Ollama? `well-reports index --tables-only report.pdf` still enables exact table queries (casing, perforations, depths...), but not passage search.

Data is stored in a per-user folder (`well-reports where` shows it). Set `WELL_HOME` to change it.

## Alerts to Slack and GitHub (optional)

When a report contains values that cannot be right (a base depth shallower than its top, negative depths), the package alerts your team once per bad row: when the report is indexed, and when such a row is handed to an AI through the server. The AI also sees a `data_quality_warnings` field with the problem.

You only add your own settings. Needs [Node.js](https://nodejs.org) (the Slack and GitHub MCP servers run through `npx`).

```
well-reports config edit      # opens the settings file in your editor (creates it first if needed)
```

Fill in what you use (remove the `#` in front of those lines). You never need to know where the file is. To change one value without opening it: `well-reports config set KEY VALUE`.

```
SLACK_BOT_TOKEN=xoxb-...
SLACK_TEAM_ID=T...
SLACK_CHANNEL_ID=C...

GITHUB_ISSUES=on
GITHUB_REPO=owner/repo
GITHUB_PERSONAL_ACCESS_TOKEN=ghp_...
```

Each one has its own switch, so use either, both, or neither: set `SLACK_ALERTS=off` to pause Slack without removing the settings, and `GITHUB_ISSUES=off` (or leave it out) for no GitHub issues.

Check it:

```
well-reports config check             # which alerts are on, and what is missing
well-reports config check --connect   # also starts each server and lists its tools (sends nothing)
```

Real environment variables override the file, and `WELL_ENV_FILE` points to a different file. With no settings, alerts are simply off. Keep the file private: it holds tokens.

## Ask

In your AI tool: "Using well-reports, list the indexed reports", then ask about a report. Answers cite page numbers, and the AI should say when a report does not state something.

## Tools

`list_reports`, `get_report_overview`, `search_report`, `get_table_rows`, `data_quality_findings`.

Scanned PDFs need the Tesseract OCR application on your PATH.
