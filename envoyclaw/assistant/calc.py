"""Exact arithmetic: the model is never trusted to do the sums.

A percentage, a total, a per-unit price or a conversion is computed here
in Decimal, from an expression built out of the numbers in the message,
and the answer is told to use those numbers. Nothing here calls eval():
only numbers, brackets and arithmetic operators are accepted.
"""

import ast
import json
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

BN_DIGITS = str.maketrans(
    "\u09e6\u09e7\u09e8\u09e9\u09ea\u09eb\u09ec\u09ed\u09ee\u09ef",
    "0123456789")

PERCENT = re.compile(r"(?i)%|percent|shotangsho|\u09b6\u09a4\u09be\u0982\u09b6"
                     r"|parshent|\u09aa\u09cd\u09b0\u09a4\u09bf\u09b6\u09a4")
TOTAL = re.compile(r"(?i)\btotal\b|\bmot\b|\u09ae\u09cb\u09a1\u09bc|sum\b"
                   r"|jogfol|\u09af\u09cb\u0997\u09ab\u09b2")
PER = re.compile(r"(?i)\bper\b|\beach\b|protita|\u09aa\u09cd\u09b0\u09a4\u09bf\u099f"
                 r"i|per unit|ekok|\u098f\u0995\u0995")


class CalcError(ValueError):
    pass


_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return Decimal(str(node.value))
        raise CalcError("only numbers")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _eval(node.operand)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(b) > 1000:
            raise CalcError("too big to calculate")
        try:
            return _OPS[type(node.op)](a, b)
        except (ZeroDivisionError, InvalidOperation, OverflowError):
            raise CalcError("cannot divide by zero")
    raise CalcError("only + - * / % ** and brackets")


def evaluate(expr):
    """'12000*3/100*499' -> Decimal('179640'). Raises CalcError."""
    text = str(expr or "").translate(BN_DIGITS)
    text = re.sub(r"(\d[\d,]*(?:\.\d+)?)\s*%", r"(\1/100)", text)
    text = text.replace(",", "").replace("\u00d7", "*").replace("\u00f7", "/")
    text = text.replace("\u2212", "-").strip()
    if not text:
        raise CalcError("nothing to calculate")
    if not re.fullmatch(r"[0-9.+\-*/%()\s]+", text):
        raise CalcError("only + - * / % ** and brackets")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        raise CalcError("that is not an expression I can read")
    with localcontext() as ctx:
        ctx.prec = 28
        try:
            value = _eval(tree)
        except (MemoryError, OverflowError, ArithmeticError,
                RecursionError):
            raise CalcError("too big to calculate")
    if value != value or value in (Decimal("Infinity"), Decimal("-Infinity")):
        raise CalcError("not a finite number")
    return value


def fmt(value, places=2):
    """179640 -> '179,640'; 0.04 -> '0.04'."""
    d = Decimal(value)
    if d == d.to_integral_value():
        d = d.quantize(Decimal(1))
    else:
        d = d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        d = d.normalize()
    sign = "-" if d < 0 else ""
    whole, _, frac = ("%f" % abs(d)).partition(".")
    whole = "{:,}".format(int(whole))
    return sign + whole + ("." + frac.rstrip("0") if frac.strip("0") else "")


def numbers_in(text):
    t = str(text or "").translate(BN_DIGITS)
    out = []
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", t):
        try:
            out.append(Decimal(m.replace(",", "")))
        except InvalidOperation:
            continue
    return out


def steps_for(text):
    """The arithmetic in a message, computed. [] when there is none.

    Each step: {"expr": str, "value": Decimal, "line": Bengali line}.
    """
    text = str(text or "")
    steps = []
    nums = numbers_in(text)
    has_pct = bool(PERCENT.search(text))
    if len(nums) >= 3 and has_pct:
        base, pct, unit = nums[0], nums[1], nums[2]
        part = evaluate("%s*%s/100" % (base, pct))
        steps.append({"expr": "%s*%s/100" % (base, pct), "value": part,
                      "line": "%s-\u098f\u09b0 %s%% = %s"
                              % (fmt(base), fmt(pct), fmt(part))})
        total = evaluate("%s*%s" % (part, unit))
        steps.append({"expr": "%s*%s" % (part, unit), "value": total,
                      "line": "%s \u00d7 %s = %s"
                              % (fmt(part), fmt(unit), fmt(total))})
        return steps
    if len(nums) == 2 and has_pct:
        base, pct = nums
        part = evaluate("%s*%s/100" % (base, pct))
        steps.append({"expr": "%s*%s/100" % (base, pct), "value": part,
                      "line": "%s-\u098f\u09b0 %s%% = %s"
                              % (fmt(base), fmt(pct), fmt(part))})
        return steps
    if len(nums) >= 2 and TOTAL.search(text):
        expr = "+".join(str(n) for n in nums)
        total = evaluate(expr)
        steps.append({"expr": expr, "value": total,
                      "line": "%s = %s" % (" + ".join(fmt(n) for n in nums),
                                           fmt(total))})
        return steps
    if len(nums) == 2 and PER.search(text):
        a, b = nums
        # per-unit is the bigger number split by the smaller one
        total, count = (a, b) if a > b else (b, a)
        try:
            unit = evaluate("%s/%s" % (total, count))
        except CalcError:
            return []
        steps.append({"expr": "%s/%s" % (total, count), "value": unit,
                      "line": "%s ÷ %s = %s"
                              % (fmt(total), fmt(count), fmt(unit))})
        return steps
    return steps


def block(text):
    """What the answer is told: numbers it must not recompute."""
    steps = steps_for(text)
    if not steps:
        return ""
    return ("\u09b9\u09bf\u09b8\u09be\u09ac \u0995\u09cb\u09a1\u09c7 \u0995\u09b0\u09be "
            "\u09b9\u09df\u09c7\u099b\u09c7, \u098f\u0987 \u09b8\u0982\u0996\u09cd"
            "\u09af\u09be\u0997\u09c1\u09b2\u09cb \u09b9\u09c1\u09ac\u09b9\u09c1 "
            "\u09ac\u09cd\u09af\u09ac\u09b9\u09be\u09b0 \u0995\u09b0\u09cb, \u09a8"
            "\u09bf\u099c\u09c7 \u09b9\u09bf\u09b8\u09be\u09ac \u0995\u09b0\u09cb "
            "\u09a8\u09be:\n" + "\n".join("- " + s["line"] for s in steps))


def _has_number(answer, value):
    """Is this exact number in the answer, not as part of a longer one?

    "২৫৫৫২" must not pass for 2,552, and 360 must not pass for 3,600.
    """
    a = str(answer or "").translate(BN_DIGITS).replace(",", "")
    for form in (fmt(value).replace(",", ""), str(Decimal(value).normalize())):
        if not form:
            continue
        if re.search(r"(?<![\d.])" + re.escape(form) + r"(?![\d])", a):
            return True
    return False


def verify(answer, text):
    """A correction line when the answer's number is not the computed one."""
    steps = steps_for(text)
    if not steps:
        return None
    if _has_number(answer, steps[-1]["value"]):
        return None
    return ("\u0995\u09cb\u09a1\u09c7 \u09b9\u09bf\u09b8\u09be\u09ac "
            "\u0995\u09b0\u09b2\u09c7: " + "; ".join(s["line"] for s in steps)
            + "\u0964")


def capability(arg):
    """calc <expression> - the exact answer, in one line."""
    expr = (arg or "").strip()
    if not expr:
        return "\u09ac\u09cd\u09af\u09ac\u09b9\u09be\u09b0: calc 12000*3/100*499"
    try:
        return "%s = %s" % (expr, fmt(evaluate(expr)))
    except CalcError as e:
        return "\u09b9\u09bf\u09b8\u09be\u09ac\u099f\u09be \u09aa\u09be\u09b0\u09b2\u09be\u09ae \u09a8\u09be: %s" % e


PLAN_PROMPT = """Turn the sums in this message into arithmetic expressions.
Message: %(message)s

Reply with JSON only: {"steps": [{"expr": "24+5", "label": "<what it is, in Bengali>"}]}
One step per line of the calculation, in the order they are needed, at most
five. Only numbers and + - * / %% ( ) in expr, no words, no units, no commas.
If there is no arithmetic, reply {"steps": []}."""


def looks_like_math(text):
    """Enough numbers and a question that asks for a figure."""
    t = str(text or "")
    if len(numbers_in(t)) < 2:
        return False
    return bool(re.search(r"(?i)\bkoto\b|\bkitna\b|how much|how many|total"
                          r"|\bmot\b|per month|per person|percent|%|taka"
                          r"|dollar|\u099f\u09be\u0995\u09be|\u0995\u09a4", t))


def plan_steps(chain, text, max_steps=5):
    """Let the model name the expressions, let the code do the sums."""
    try:
        raw = chain.chat([{"role": "user", "content": PLAN_PROMPT % {
            "message": str(text or "")[:800]}}], max_tokens=300, kind="router")
        m = re.search(r"\{.*\}", str(raw), re.S)
        data = json.loads(m.group(0)) if m else {}
    except Exception:
        return []
    steps = []
    for st in (data.get("steps") or [])[:max_steps]:
        if not isinstance(st, dict):
            continue
        expr = str(st.get("expr") or "").strip()
        if not expr:
            continue
        try:
            value = evaluate(expr)
        except CalcError:
            continue
        label = str(st.get("label") or "").strip()[:60]
        steps.append({"expr": expr, "value": value,
                      "line": ("%s: %s = %s" % (label, expr, fmt(value))
                               if label else "%s = %s" % (expr, fmt(value)))})
    return steps


def verify_with(steps, answer):
    """The computed numbers must be in the answer; append them if not."""
    if not steps:
        return None
    if _has_number(answer, steps[-1]["value"]):
        return None
    return ("\u0995\u09cb\u09a1\u09c7 \u09b9\u09bf\u09b8\u09be\u09ac \u0995\u09b0\u09b2"
            "\u09c7: " + "; ".join(s["line"] for s in steps) + "\u0964")


def unformatted(value, answer):
    """True when the number is there but without its thousands separator."""
    a = str(answer or "").translate(BN_DIGITS)
    plain = fmt(value).replace(",", "")
    grouped = fmt(value)
    if grouped == plain:
        return False
    return (re.search(r"(?<![\d,.])" + re.escape(plain) + r"(?![\d])", a)
            is not None and grouped not in a
            and grouped.translate(BN_DIGITS) not in a)


def lines_of(steps):
    """The calculator's working, in one line for the owner."""
    if not steps:
        return ""
    return "\u09b9\u09bf\u09b8\u09be\u09ac: " + "; ".join(s["line"] for s in steps)
