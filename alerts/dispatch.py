"""Connects the anomaly rules to the places data is produced.

Two triggers share one set of rules and one once-per-row memory:
  * upload: every row of a freshly indexed report is checked and a single
    summary is sent;
  * answer: rows that are about to be shown to a user are checked, so the user
    sees a warning and the team is alerted that bad data reached someone.
"""

import logging

from integrations import github, slack

from . import rules

log = logging.getLogger("llama_chat.alerts")


def check_upload(source_name, records):
    """Scan a newly indexed report; alert once. Returns the findings (also used by the UI)."""
    try:
        findings = rules.check_records(records, source_name)
        if findings:
            log.info("Upload check: %d data issue(s) in %s", len(findings), source_name)
            slack.submit(source_name, findings, "upload")
            github.submit(source_name, findings, "upload")
        return findings
    except Exception:
        # A check must never make an upload fail.
        log.exception("Upload anomaly check failed for %s", source_name)
        return []


def check_shown_records(report, records):
    """Check table rows that are about to reach a user or an AI; alert once per bad row.

    Used by the MCP server, whose tools hand rows straight to an AI client. Returns the findings so the
    caller can attach a warning to what it returns.
    """
    try:
        findings = rules.check_records(records, report)
        if findings:
            slack.submit(report or "a report", findings, "answer")
            github.submit(report or "a report", findings, "answer")
        return findings
    except Exception:
        log.exception("Anomaly check failed for %s", report)
        return []


def flush(timeout=30):
    """Wait for queued Slack/GitHub alerts to be sent (call before a short-lived process exits)."""
    slack.flush(timeout)
    github.flush(timeout)


def check_answer(results):
    """Check the table rows inside an agent answer's tool results.

    Returns the findings so the answer can carry a warning. Alerts are queued
    per report in the background.
    """
    try:
        by_report = {}
        for record in results:
            if record.get("tool") != "search_well_data" or record.get("status") != "completed":
                continue
            for payload in record.get("results", []):
                if not isinstance(payload, dict):
                    continue
                for match in payload.get("matches", []):
                    if isinstance(match, dict):
                        by_report.setdefault(match.get("source_document"), []).append(match)
        all_findings = []
        for report, matches in by_report.items():
            all_findings.extend(check_shown_records(report, matches))
        return all_findings
    except Exception:
        log.exception("Answer anomaly check failed")
        return []
