"""Bounded four-operation arithmetic. No code interpreter or floating-point inputs."""

import re
from decimal import Decimal, localcontext
from fractions import Fraction

from fastapi import HTTPException

_SYMBOLS = str.maketrans("×÷＋－−（）", "*/+--()")


def calculate(expression: str) -> dict:
    tokens = iter(re.findall(r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+|\S", expression.translate(_SYMBOLS)))
    token = next(tokens, None)

    def take() -> str | None:
        nonlocal token
        value, token = token, next(tokens, None)
        return value

    def factor() -> Fraction:
        value = take()
        if value in ("+", "-"):
            return factor() * (-1 if value == "-" else 1)
        if value == "(":
            inside = addition()
            if take() != ")":
                raise ValueError
            return inside
        if not value or not re.fullmatch(r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+", value):
            raise ValueError
        return Fraction(value)

    def product() -> Fraction:
        value = factor()
        while token in ("*", "/"):
            value = value * factor() if take() == "*" else value / factor()
        return value

    def addition() -> Fraction:
        value = product()
        while token in ("+", "-"):
            value = value + product() if take() == "+" else value - product()
        return value

    try:
        result = addition()
        if token is not None:
            raise ValueError
    except ValueError:
        raise HTTPException(422, "算式无效，仅支持十进制数、括号和加减乘除") from None
    except ZeroDivisionError:
        raise HTTPException(422, "除数不能为零") from None

    # Only round once, at display time. Keep terminating decimals and large integers exact.
    with localcontext() as context:
        context.prec = max(28, len(str(abs(result.numerator))))
        decimal = Decimal(result.numerator) / Decimal(result.denominator)
    return {"result": format(decimal, "f"), "approximate": Fraction(decimal) != result}
