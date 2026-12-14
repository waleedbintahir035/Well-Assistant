"""Equations that an admin adds in Settings > Equations, used by Drilling engineer mode.

An equation is plain data: a name, a formula such as ``Sw = sqrt((a*Rw)/(phi^2*Rt))``, the variables it
uses (symbol, label, unit, optional default) and the words that should trigger it. The formula is never
run with eval: it is parsed and checked against a short list of allowed operations and functions, so an
equation can do arithmetic and nothing else. Stored in the data folder next to the custom alert rules.
"""
import ast
import json
import math
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path

from rag import settings

_lock = threading.Lock()
MAX_EQUATIONS = 50
FUNCTIONS = {"sqrt": math.sqrt, "ln": math.log, "log10": math.log10, "exp": math.exp, "sin": math.sin,
             "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
             "radians": math.radians, "degrees": math.degrees, "abs": abs, "min": min, "max": max}
CONSTANTS = {"pi": math.pi, "e": math.e}
RESERVED = set(FUNCTIONS) | set(CONSTANTS)
NUM = r"(-?\d[\d,]*\.?\d*|\.\d+)"
_BINARY = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b,
           ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b, ast.Pow: lambda a, b: a ** b}


def _path():
    return Path(settings.EXTRACTED_DATA_DIR) / "custom_equations.json"


def _read():
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _write(items):
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(items, stream, indent=2)
    os.replace(temporary, path)


# ---------------------------------------------------------------- safe formula handling
def split_formula(text):
    """('Sw', 'sqrt((a*Rw)/(phi^2*Rt))') from 'Sw = sqrt(...)'; the left side is optional."""
    text = str(text or "").strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    if len(text) > 300:
        raise ValueError("The formula is too long (300 characters at most).")
    if text.count("=") > 1 or "==" in text:
        raise ValueError("Use a single = sign, for example: Sw = sqrt(a*Rw/(phi^2*Rt)).")
    result_name, expression = ("", text)
    if "=" in text:
        result_name, expression = [part.strip() for part in text.split("=")]
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_ ]{0,30}", result_name or ""):
            raise ValueError("The name left of = must be letters, digits or underscores.")
    if not expression:
        raise ValueError("Write the formula to calculate.")
    return result_name, expression


def _tree(expression):
    try:
        return ast.parse(expression, mode="eval")
    except SyntaxError:
        raise ValueError("The formula could not be read. Check brackets and operators.")


def names_in(expression):
    """The variable symbols a formula uses (functions and constants excluded)."""
    found = []
    for node in ast.walk(_tree(expression)):
        if isinstance(node, ast.Name) and node.id not in RESERVED and node.id not in found:
            found.append(node.id)
    return found


def check_allowed(expression):
    """Reject anything but arithmetic, variables and the allowed functions, before an equation is saved."""
    for node in ast.walk(_tree(expression)):
        ok = (isinstance(node, (ast.Expression, ast.Load, ast.Name, ast.UnaryOp, ast.USub, ast.UAdd, ast.BinOp))
              or type(node) in _BINARY
              or (isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool))
              or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords))
        if not ok:
            raise ValueError("Only numbers, variables, + - * / ^ %, brackets and these functions are allowed: "
                             + ", ".join(sorted(FUNCTIONS)) + ".")


def evaluate(expression, values):
    """Run an allowed formula with the given {symbol: number}; raises ValueError for anything else."""
    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in values:
                return float(values[node.id])
            if node.id in CONSTANTS:
                return CONSTANTS[node.id]
            raise ValueError(f"No value for {node.id}.")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = walk(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("An exponent that large is not allowed.")
            return _BINARY[type(node.op)](left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords:
            return float(FUNCTIONS[node.func.id](*[walk(argument) for argument in node.args]))
        raise ValueError("Only numbers, variables, + - * / ^ %, brackets and these functions are allowed: "
                         + ", ".join(sorted(FUNCTIONS)) + ".")
    try:
        result = walk(_tree(expression))
    except ZeroDivisionError:
        raise ValueError("The formula divides by zero with these values.")
    except OverflowError:
        raise ValueError("The result is too large to calculate.")
    except (TypeError, ArithmeticError) as error:
        raise ValueError(f"The formula cannot be calculated with these values ({error}).")
    if isinstance(result, complex) or not math.isfinite(result):
        raise ValueError("The formula has no real result with these values (for example a square root of a negative).")
    return result


def parse_alts(text):
    """Other ways to give a value. 'm*3.28084' converts a number in metres; 'sandstone=55.5' is a named value."""
    units, choices = [], []
    for part in [p.strip() for p in str(text or "").split(",") if p.strip()]:
        try:
            if "*" in part:
                name, factor = part.rsplit("*", 1)
                units.append((name.strip(), float(factor)))
            elif "=" in part:
                name, value = part.rsplit("=", 1)
                choices.append((name.strip().lower(), float(value)))
            else:
                raise ValueError
            if not part.split("*")[0].split("=")[0].strip():
                raise ValueError
        except ValueError:
            raise ValueError(f"'{part}' is not valid. Write a unit as m*3.28084 or a named value as sandstone=55.5.")
    return units, choices


def _v(symbol, label, unit, default=None, alts=""):
    return {"symbol": symbol, "label": label, "unit": unit, "default": default, "alts": alts}


# The three equations that ship with the app. Admins can edit or turn them off in Settings, not remove them.
BUILTIN = [
    {"id": "builtin_hydrostatic", "name": "Hydrostatic pressure", "formula": "P = 0.052*MW*TVD", "result_unit": "psi",
     "keywords": ["hydrostatic pressure", "hydrostatic"],
     "variables": [_v("MW", "mud weight", "ppg", None, "lb/gal*1"),
                   _v("TVD", "true vertical depth", "ft", None, "feet*1, foot*1, m*3.28084, meters*3.28084, metres*3.28084")],
     "notes": "0.052 is the oilfield unit constant. Use true vertical depth, not measured depth, in deviated wells.",
     "example": "What's the hydrostatic pressure at 10,000 ft with 12 ppg mud?"},
    {"id": "builtin_archie", "name": "Water saturation (Archie)", "formula": "Sw = ((a*Rw)/(phi^m*Rt))^(1/n)", "result_unit": "",
     "keywords": ["archie", "water saturation", "sw"],
     "variables": [_v("a", "tortuosity", "", 1), _v("Rw", "water resistivity", "ohm-m"), _v("phi", "porosity", "", None, "%*0.01"),
                   _v("m", "cementation exponent", "", 2), _v("Rt", "true resistivity", "ohm-m"), _v("n", "saturation exponent", "", 2)],
     "notes": "Archie's equation assumes a clean (shale-free) formation. Sw above 1 is not physical; check Rw, Rt and porosity. Give porosity as a fraction or with a % sign.",
     "example": "Archie Sw with Rw 0.05, Rt 20 and porosity 20%"},
    {"id": "builtin_sonic_porosity", "name": "Sonic porosity (Wyllie)", "formula": "phi = (DT - DTma)/(DTf - DTma)", "result_unit": "",
     "keywords": ["sonic porosity", "wyllie", "porosity from sonic"],
     "variables": [_v("DT", "sonic transit time", "us/ft", None, "\u00b5s/ft*1, usec/ft*1"),
                   _v("DTma", "matrix", "us/ft", None, "sandstone=55.5, limestone=47.5, dolomite=43.5"),
                   _v("DTf", "fluid", "us/ft", 189)],
     "notes": "Give the matrix as a lithology (sandstone, limestone, dolomite) or a number. Fluid defaults to 189 us/ft (fresh-water filtrate). Wyllie assumes clean, consolidated rock and overstates porosity in unconsolidated sands.",
     "example": "Porosity from sonic DT 90 us/ft in sandstone"},
]


def _with_builtins(items):
    have = {item.get("id") for item in items}
    out = list(items)
    for spec in BUILTIN:
        if spec["id"] not in have:
            clean = _clean(spec["name"], spec["formula"], spec["variables"], ", ".join(spec["keywords"]), spec["result_unit"], spec["notes"])
            clean.update(id=spec["id"], enabled=True, builtin=True, example=spec["example"])
            out.insert(BUILTIN.index(spec), clean)
    return out


# ---------------------------------------------------------------- storage
def _clean(name, formula, variables, keywords, result_unit="", notes=""):
    name = str(name or "").strip()
    if not 2 <= len(name) <= 80:
        raise ValueError("Give the equation a name (2 to 80 characters).")
    result_name, expression = split_formula(formula)
    check_allowed(expression)
    used = names_in(expression)
    if not used:
        raise ValueError("The formula needs at least one variable.")
    clean_vars, seen = [], set()
    for item in variables or []:
        symbol = str(item.get("symbol", "")).strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,20}", symbol) or symbol in RESERVED:
            raise ValueError(f"'{symbol}' cannot be a variable name.")
        if symbol in seen:
            raise ValueError(f"{symbol} is listed twice.")
        seen.add(symbol)
        default = item.get("default")
        if default in ("", None):
            default = None
        else:
            try:
                default = float(str(default).replace(",", ""))
            except ValueError:
                raise ValueError(f"The default for {symbol} must be a number.")
        alts = str(item.get("alts", "") or "").strip()[:200]
        parse_alts(alts)  # raises a clear error if it is not written correctly
        clean_vars.append({"symbol": symbol, "label": str(item.get("label", "")).strip()[:60] or symbol,
                           "unit": str(item.get("unit", "")).strip()[:20], "default": default, "alts": alts})
    missing = [symbol for symbol in used if symbol not in seen]
    if missing:
        raise ValueError("The formula uses " + ", ".join(missing) + " but it is not listed as a variable.")
    unused = [symbol for symbol in seen if symbol not in used]
    if unused:
        raise ValueError(", ".join(unused) + " is listed but the formula does not use it.")
    words = [w.strip().lower() for w in re.split(r"[,\n]", str(keywords or "")) if w.strip()]
    if not words:
        raise ValueError("Add at least one trigger word, for example: bottomhole pressure.")
    return {"name": name, "result_name": result_name or name, "formula": f"{result_name} = {expression}" if result_name else expression,
            "expression": expression, "variables": clean_vars, "keywords": words[:12],
            "result_unit": str(result_unit or "").strip()[:20], "notes": str(notes or "").strip()[:300]}


def list_equations(enabled_only=False):
    items = _with_builtins(_read())
    return [item for item in items if item.get("enabled", True)] if enabled_only else items


def add_equation(name, formula, variables, keywords, result_unit="", notes=""):
    clean = _clean(name, formula, variables, keywords, result_unit, notes)
    with _lock:
        items = _with_builtins(_read())
        if len(items) >= MAX_EQUATIONS:
            raise ValueError(f"You can keep up to {MAX_EQUATIONS} equations. Remove one first.")
        if any(item.get("name", "").lower() == clean["name"].lower() for item in items):
            raise ValueError("An equation with that name already exists.")
        clean.update(id="eq" + uuid.uuid4().hex[:10], enabled=True)
        items.append(clean)
        _write(items)
    return clean


def test_equation(name, formula, variables, keywords, test_values):
    """Check an equation and run it once with sample values, without saving."""
    clean = _clean(name, formula, variables, keywords)
    values = {}
    for item in clean["variables"]:
        raw = (test_values or {}).get(item["symbol"], item["default"])
        try:
            values[item["symbol"]] = float(str(raw).replace(",", ""))
        except (TypeError, ValueError):
            raise ValueError(f"Enter a test value for {item['symbol']}.")
    return {"result": evaluate(clean["expression"], values)}


def update_equation(equation_id, name, formula, variables, keywords, result_unit="", notes=""):
    clean = _clean(name, formula, variables, keywords, result_unit, notes)
    with _lock:
        items = _with_builtins(_read())
        for item in items:
            if item.get("id") != equation_id:
                if item.get("name", "").lower() == clean["name"].lower():
                    raise ValueError("An equation with that name already exists.")
        for item in items:
            if item.get("id") == equation_id:
                keep = {k: item[k] for k in ("id", "enabled", "builtin", "example") if k in item}
                item.clear()
                item.update(clean, **keep)
                _write(items)
                return item
    raise KeyError(equation_id)


def set_enabled(equation_id, on):
    with _lock:
        items = _with_builtins(_read())
        for item in items:
            if item.get("id") == equation_id:
                item["enabled"] = bool(on)
                _write(items)
                return True
    return False


def delete_equation(equation_id):
    with _lock:
        items = _with_builtins(_read())
        if any(item.get("id") == equation_id and item.get("builtin") for item in items):
            raise ValueError("The built-in equations can be edited or turned off, not removed.")
        kept = [item for item in items if item.get("id") != equation_id]
        if len(kept) == len(items):
            return False
        _write(kept)
        return True


# ---------------------------------------------------------------- answering a question
def _grab(equation, question):
    """{symbol: (number, where it came from)} for each variable found in the question.

    A variable is found by its symbol or meaning ("Rw 0.05", "porosity of 0.2"), by its unit ("12 ppg"),
    by an alternative unit ("3000 m", "20%") or by a named value ("sandstone").
    """
    found = {}
    taken = []  # spans of the question already used, so one number is not given to two variables

    def free(m):
        return not any(m.start() < b and a < m.end() for a, b in taken)

    def unit_names(item):
        return [item["unit"]] * bool(item["unit"]) + [name for name, _ in parse_alts(item.get("alts", ""))[0]]

    def belongs_to_other(m, item, question):
        """True when the number just matched is followed by another variable's unit ('... loss at 10,000 ft')."""
        rest = question[m.end():]
        for other in equation["variables"]:
            if other is item:
                continue
            for name in unit_names(other):
                if re.match(r"\s*" + re.escape(name) + r"(?![A-Za-z0-9_])", rest, re.I):
                    return True
        return False

    for item in equation["variables"]:
        symbol, label, unit = item["symbol"], item["label"], item["unit"]
        units, choices = parse_alts(item.get("alts", ""))
        for alt, factor in units:  # "20%" or "3000 m": checked first so the unit is not lost
            m = re.search(NUM + r"\s*" + re.escape(alt) + r"(?![A-Za-z0-9_])", question, re.I)
            if m and free(m):
                found[symbol] = (float(m.group(1).replace(",", "")) * factor, f"you gave {m.group(1)} {alt}; converted")
                taken.append(m.span())
                break
        if symbol in found:
            continue
        connector = r"\s*(?:=|:|of|is|at)\s*" if len(symbol) == 1 else r"\s*(?:=|:|of|is|at)?\s*"
        for name, connect in ((symbol, connector), (label, r"\s*(?:=|:|of|is|at)?\s*")):
            m = re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])" + connect + NUM, question, re.I)
            if m and free(m) and not belongs_to_other(m, item, question):
                found[symbol] = (float(m.group(1).replace(",", "")), "you gave this")
                taken.append(m.span())
                break
    for item in equation["variables"]:  # a number with this variable's unit, then named values
        symbol, unit = item["symbol"], item["unit"]
        if symbol in found:
            continue
        if unit:
            for m in re.finditer(NUM + r"\s*" + re.escape(unit) + r"(?![A-Za-z0-9_])", question, re.I):
                if free(m):
                    found[symbol] = (float(m.group(1).replace(",", "")), "you gave this")
                    taken.append(m.span())
                    break
        if symbol in found:
            continue
        for word, value in parse_alts(item.get("alts", ""))[1]:
            if re.search(r"(?<![A-Za-z0-9_])" + re.escape(word) + r"(?![A-Za-z0-9_])", question, re.I):
                found[symbol] = (value, f"standard value for {word}")
                break
    return found


def _sig(x):
    if x != 0 and (abs(x) >= 1e7 or abs(x) < 1e-3):
        return f"{x:.4g}"
    digits = 0 if abs(x) >= 1000 else 2 if abs(x) >= 10 else 4
    text = f"{x:,.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def answer(question):
    """(message, equation name, complete?) for the first enabled equation the question asks for, else None."""
    from drilling_calc import _answer, _ask  # shared answer layout

    low = question.lower()
    asked_to_calculate = bool(re.search(r"calculat|compute|solve", low))
    for equation in list_equations(enabled_only=True):
        if not any(re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", low) for word in equation["keywords"] + [equation["name"].lower()]):
            continue
        found = _grab(equation, question)
        if not found and not asked_to_calculate:
            continue  # a plain question that merely mentions the topic goes to the normal agent
        values, inputs, missing = {}, [], []
        for item in equation["variables"]:
            symbol = item["symbol"]
            unit = f" {item['unit']}" if item["unit"] else ""
            if symbol in found:
                values[symbol], source = found[symbol]
                inputs.append((f"{symbol} ({item['label']})" if item["label"] != symbol else symbol, f"{_sig(values[symbol])}{unit}", source))
            elif item["default"] is not None:
                values[symbol] = item["default"]
                inputs.append((symbol, f"{_sig(item['default'])}{unit}", "default set in Settings"))
            else:
                missing.append(f"{item['label']} ({symbol}{', ' + item['unit'] if item['unit'] else ''})")
        if missing:
            return _ask(equation["name"].lower(), missing), equation["name"], False
        try:
            result = evaluate(equation["expression"], values)
        except ValueError as error:
            return f"I could not calculate {equation['name']}: {error}", equation["name"], False
        worked = re.sub(r"[A-Za-z_][A-Za-z0-9_]*",
                        lambda m: _sig(values[m.group(0)]) if m.group(0) in values else m.group(0), equation["expression"]).replace("**", "^")
        unit = f" {equation['result_unit']}" if equation["result_unit"] else ""
        notes = [equation["notes"]] if equation["notes"] else []
        if not equation.get("builtin"):
            notes.append("This equation was added by an admin in Settings.")
        return _answer(equation["name"], f"{_sig(result)}{unit}", equation["formula"].replace("**", "^"),
                       inputs, f"{worked} = {_sig(result)}{unit}", notes), equation["name"], True
    return None
