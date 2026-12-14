"""Drilling engineer mode: engineering equations that run in code, never in the model.

The equations (the three built-in ones and any an admin adds) live in equations.py and are managed in
Settings > Equations. This module formats answers and routes a chat question to them. Each answer shows
the formula, every input with its unit and where it came from, and the working. A missing input is asked
for, never guessed.
"""
import re
import time



def _answer(title, result, formula, inputs, working, notes=()):
    lines = [f"**{title}: {result}**", "", f"Formula: {formula}", "Inputs:"]
    lines += [f"- {label} = {value} ({source})" for label, value, source in inputs]
    lines += ["", f"Working: {working}"]
    if notes:
        lines += [""] + [f"Note: {n}" for n in notes]
    return "\n".join(lines)


def _ask(name, missing):
    return f"To calculate {name} I still need: {', '.join(missing)}. I don't guess these values; tell me and I'll run it."


def reply_payload(question):
    """A chat-shaped answer when the question is one of the calculators, else None (normal agent)."""
    started = time.monotonic()
    try:
        import equations
        custom = equations.answer(question or "")
    except Exception:
        custom = None
    if custom is not None:  # an equation an admin added in Settings
        message, name, done = custom
        return {
            "message": message,
            "plan": [{"task": "Run the engineering calculator", "tool": "drilling_calculator",
                      "arguments": {"calculator": name}}],
            "confidence": {"level": "high" if done else "medium",
                           "reason": "Calculated in code from the values you gave; no model was used."
                           if done else "A required input is missing, so nothing was calculated."},
            "elapsed_seconds": round(time.monotonic() - started, 1), "followups": [], "provider_used": "code",
        }
    return None


DRILLING_SOURCE = "Drilling engineer"  # the chat opened from the Drilling engineer toggle (no report)

HELP = ("Drilling engineer mode runs engineering equations only; it has no report. Ask for one by name and give "
        "the values, for example: \"hydrostatic pressure at 10,000 ft with 12 ppg mud\".\n"
        "For questions about a report, open that report from the Files page.")


def help_payload():
    extra = ""
    try:
        import equations
        names = [item["name"] for item in equations.list_equations(enabled_only=True)]
        if names:
            extra = "\nAvailable equations: " + ", ".join(names)
    except Exception:
        pass
    return {"message": HELP + extra, "plan": [], "followups": [], "elapsed_seconds": 0.0, "provider_used": "code",
            "confidence": {"level": "high", "reason": "No calculator matched, so no model or report was used."}}
