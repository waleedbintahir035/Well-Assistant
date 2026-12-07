"""Index well reports from the command line, so the MCP server works without the web app.

    well-reports index report.pdf other.docx     index (or re-index) reports
    well-reports index --tables-only report.pdf  skip embeddings (no Ollama needed; tables only)
    well-reports list                            show what is indexed
    well-reports where                           show where the data is stored
    well-reports config init                     write a settings template (Slack / GitHub alerts)
    well-reports config path                     show which settings file is used
    well-reports config check [--connect]        show whether Slack and GitHub alerts are on
    well-reports config edit                     open the settings file in your editor (creates it if missing)
    well-reports config show                     print the settings file (tokens hidden)
    well-reports config set KEY VALUE            change one setting, e.g. SLACK_ALERTS off
    well-reports alerts list                     alerts waiting for approval (ALERT_APPROVAL=ask)
    well-reports alerts send|dismiss <id|all>    approve or drop waiting alerts
    well-reports alerts ask on|off               ask before sending, or send straight away
"""

import argparse
import sys
from pathlib import Path


def _index(args):
    from rag.indexer import ingest_document

    failures = 0
    for name in args.files:
        path = Path(name)
        if not path.is_file():
            print(f"{name}: file not found", file=sys.stderr)
            failures += 1
            continue
        print(f"Indexing {path.name} ...", flush=True)
        try:
            result = ingest_document(
                path,
                structured_only=args.tables_only,
                progress_callback=lambda percent, stage, detail=None: print(f"  {percent:>3}% {stage}", flush=True),
            )
        except Exception as error:  # report and keep going with the other files
            print(f"{path.name}: {error}", file=sys.stderr)
            failures += 1
            continue
        print(f"Done: {result.get('source_name', path.name)}")
    from alerts import dispatch

    dispatch.flush(timeout=60)  # let queued Slack/GitHub alerts finish before the process exits
    return 1 if failures else 0


def _list(_args):
    from rag import structured_store

    documents = structured_store.list_documents()
    if not documents:
        print("No reports indexed yet. Run: well-reports index <file.pdf>")
    for item in documents:
        search = "searchable" if item.get("vector_indexed") else "tables only (no embeddings)"
        print(f"{item['source_name']}  [{search}]")
    return 0


def _where(_args):
    from rag import settings

    print(f"Structured data: {settings.EXTRACTED_DATA_DIR}")
    print(f"Vector index:    {settings.CHROMA_DIR}")
    print("Change with WELL_HOME, WELL_DATA_DIR or WELL_CHROMA_DIR.")
    return 0


TEMPLATE = """# well-reports settings. Lines starting with # are ignored; real environment variables win.

# --- Slack alerts (needs Node.js; uses the @modelcontextprotocol/server-slack MCP server) ---
# SLACK_BOT_TOKEN=xoxb-...
# SLACK_TEAM_ID=T...
# SLACK_CHANNEL_ID=C...
# SLACK_ALERTS=off          (optional: pause Slack alerts without removing the settings above)

# --- GitHub issues (needs Node.js; uses the @modelcontextprotocol/server-github MCP server) ---
# GITHUB_ISSUES=on         (off or unset: no GitHub issues)
# GITHUB_REPO=owner/repo
# GITHUB_PERSONAL_ACCESS_TOKEN=ghp_...

# --- Approval ---
# ALERT_APPROVAL=ask       (ask = hold each alert until you approve it with: well-reports alerts send all; auto = send straight away)
"""


def _set_setting(target, key, value):
    """Set KEY=value in the settings file: replace its line (even a commented-out one) or append."""
    import re

    target.parent.mkdir(parents=True, exist_ok=True)
    lines = target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
    pattern = re.compile(rf"^\s*#?\s*{re.escape(key)}\s*=")
    new_line = f"{key}={value}"
    for index, line in enumerate(lines):
        if pattern.match(line):
            lines[index] = new_line
            break
    else:
        lines.append(new_line)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _alerts(args):
    from integrations import approvals

    if args.action == "ask":
        if args.target not in ("on", "off"):
            print("Usage: well-reports alerts ask on|off", file=sys.stderr)
            return 2
        approvals.set_required(args.target == "on")
        print("Alerts now wait for approval." if args.target == "on" else "Alerts are now sent straight away.")
        return 0
    waiting = approvals.pending()
    if args.action == "list":
        if not waiting:
            print("Nothing is waiting." + ("" if approvals.required() else " (Ask before sending is off.)"))
        for item in waiting:
            count = len(item["findings"])
            print(f"{item['id']}  {item['service']}  {item['report']}  {count} issue{'' if count == 1 else 's'}")
            for finding in item["findings"][:3]:
                print(f"    - {finding['message']}")
        return 0
    if not args.target:
        print(f"Usage: well-reports alerts {args.action} <id|all>", file=sys.stderr)
        return 2
    chosen = [item["id"] for item in waiting] if args.target == "all" else [args.target]
    act = approvals.approve if args.action == "send" else approvals.dismiss
    for alert_id in chosen:
        print(f"{alert_id}: {'done' if act(alert_id) else 'not found'}")
    if args.action == "send":
        from alerts import dispatch

        dispatch.flush(timeout=60)
    return 0


def _editor_command(path):
    """The command that opens `path` in the user's editor on this system."""
    import os
    import shutil

    chosen = os.environ.get("VISUAL") or os.environ.get("EDITOR")
    if chosen:
        import shlex
        return [*shlex.split(chosen, posix=(os.name != "nt")), str(path)]
    if sys.platform.startswith("win"):
        return ["notepad", str(path)]
    if sys.platform == "darwin":
        return ["open", "-t", str(path)]
    for name in ("xdg-open", "nano", "vi"):
        if shutil.which(name):
            return [name, str(path)]
    return None


def _edit_settings(target):
    import subprocess

    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(TEMPLATE, encoding="utf-8")
        print(f"Created {target}")
    command = _editor_command(target)
    try:
        if command is None:
            raise OSError("no editor found")
        subprocess.Popen(command)
    except OSError:
        print(f"Could not open an editor. Edit this file yourself: {target}")
        return 1
    print(f"Opened {target}. Save it, then run: well-reports config check")
    return 0


def _config(args):
    import envfile

    paths = envfile.env_paths()
    target = paths[0]  # $WELL_ENV_FILE if set, otherwise the data folder
    if args.action == "path":
        for path in paths:
            print(f"{path}  {'(exists)' if path.is_file() else ''}".rstrip())
        print(f"Write your settings to: {target}")
        return 0
    if args.action == "init":
        if target.exists():
            print(f"{target} already exists; edit it directly.")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(TEMPLATE, encoding="utf-8")
            print(f"Created {target}")
            print("Uncomment and fill in the Slack and/or GitHub lines, then run: well-reports config check")
        return 0
    if args.action == "edit":
        return _edit_settings(target)
    if args.action == "show":
        if not target.is_file():
            print(f"No settings file yet. Run: well-reports config init  ({target})")
            return 0
        for line in target.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            secret = any(word in key.upper() for word in ("TOKEN", "SECRET", "PASSWORD"))
            print(f"{key}=<hidden>" if sep and secret and value.strip() and not line.lstrip().startswith("#") else line)
        return 0
    if args.action == "set":
        if not args.key or args.value is None:
            print("Usage: well-reports config set KEY VALUE", file=sys.stderr)
            return 2
        _set_setting(target, args.key.strip().upper(), args.value)
        print(f"Saved {args.key.strip().upper()} in {target}")
        return 0
    from integrations import registry

    for item in (registry.overview() if not args.connect else [registry.check(s) for s in registry.SERVICES]):
        print(f"{item['name']}: {item['status']}")
        if args.connect and item["active"]:
            print("   connected, tools: " + (", ".join(t["name"] for t in item["tools"][:6]) or "none")
                  if item.get("connected") else f"   could not connect: {item.get('error')}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="well-reports", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)

    index = commands.add_parser("index", help="index one or more PDF/DOCX reports")
    index.add_argument("files", nargs="+")
    index.add_argument("--tables-only", action="store_true", help="skip embeddings (no Ollama needed)")
    index.set_defaults(run=_index)

    commands.add_parser("list", help="list indexed reports").set_defaults(run=_list)
    commands.add_parser("where", help="show where data is stored").set_defaults(run=_where)

    config = commands.add_parser("config", help="Slack / GitHub alert settings")
    config.add_argument("action", choices=["init", "edit", "path", "check", "show", "set"])
    config.add_argument("key", nargs="?", help="with set: the setting name")
    config.add_argument("value", nargs="?", help="with set: the new value")
    config.add_argument("--connect", action="store_true", help="with check: start each MCP server and list its tools")
    config.set_defaults(run=_config)

    alerts = commands.add_parser("alerts", help="approve or drop alerts waiting to be sent")
    alerts.add_argument("action", choices=["list", "send", "dismiss", "ask"])
    alerts.add_argument("target", nargs="?", help="an alert id, 'all', or on/off for 'ask'")
    alerts.set_defaults(run=_alerts)

    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
