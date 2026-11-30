import math
import operator


CALCULATOR_TOOL = {
    "type": "function",
    "function": {
        "name": "calculate",
        "description": "Perform a basic arithmetic operation on two numbers.",
        "parameters": {
            "type": "object",
            "properties": {
                "a": {"type": "number", "description": "The first number."},
                "b": {"type": "number", "description": "The second number."},
                "operation": {
                    "type": "string",
                    "enum": ["add", "subtract", "multiply", "divide"],
                    "description": "The arithmetic operation to perform.",
                },
            },
            "required": ["a", "b", "operation"],
        },
    },
}

OPERATIONS = {
    "add": operator.add,
    "subtract": operator.sub,
    "multiply": operator.mul,
    "divide": operator.truediv,
}


def calculate(a, b, operation):
    """Validate and perform one basic arithmetic operation."""
    if (
        isinstance(a, bool) or not isinstance(a, (int, float))
        or isinstance(b, bool) or not isinstance(b, (int, float))
        or not math.isfinite(a) or not math.isfinite(b)
    ):
        raise ValueError("Both inputs must be finite numbers.")
    if operation not in OPERATIONS:
        raise ValueError(f"Unsupported operation: {operation}")
    if operation == "divide" and b == 0:
        raise ValueError("Cannot divide by zero.")

    result = OPERATIONS[operation](a, b)
    if not math.isfinite(result):
        raise ValueError("The result is outside the supported numeric range.")
    return {"a": a, "b": b, "operation": operation, "result": result}
