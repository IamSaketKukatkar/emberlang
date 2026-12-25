"""What the operators mean, written as plainly as possible.

The tree-walking interpreter and the constant folder call these functions.
The bytecode VM does not: it has its own inlined versions for speed, and the
differential fuzzer checks that the two always agree.
"""

from __future__ import annotations

from .errors import (
    E_ADD,
    E_COMPARE,
    E_DIV_ZERO,
    E_INT_PRINT,
    E_NEGATE,
    E_NUM_RANGE,
    E_NUMBERS,
    E_STR_LONG,
    MAX_STRING,
    EmberRuntimeError,
)


def is_number(value: object) -> bool:
    """True for int and float. ``bool`` is a separate type in Ember, so it is excluded."""
    kind = type(value)
    return kind is int or kind is float


def truthy(value: object) -> bool:
    """Only ``nil`` and ``false`` count as false. 0 and "" are true."""
    return value is not None and value is not False


def equal(a: object, b: object) -> bool:
    """Numbers compare by value (1 == 1.0), strings by content, objects by identity."""
    if type(a) is bool or type(b) is bool:
        return a is b  # Python thinks True == 1; Ember does not
    return a == b


def format_number(value: int | float) -> str:
    if type(value) is float:
        return repr(value)
    try:
        return str(value)
    except ValueError:  # Python refuses to print integers with thousands of digits
        raise EmberRuntimeError(E_INT_PRINT) from None


def negate(value: object) -> object:
    if not is_number(value):
        raise EmberRuntimeError(E_NEGATE)
    return -value


def binary(op: str, a: object, b: object) -> object:
    """Apply a binary operator to two values that are already evaluated."""
    if op == "==":
        return equal(a, b)
    if op == "!=":
        return not equal(a, b)
    both_numbers = is_number(a) and is_number(b)
    both_strings = type(a) is str and type(b) is str
    try:
        if op == "+":
            if both_numbers:
                return a + b
            if both_strings:
                if len(a) + len(b) > MAX_STRING:
                    raise EmberRuntimeError(E_STR_LONG)
                return a + b
            raise EmberRuntimeError(E_ADD)
        if op in ("<", "<=", ">", ">="):
            if not (both_numbers or both_strings):
                raise EmberRuntimeError(E_COMPARE.format(op=op))
            if op == "<":
                return a < b
            if op == "<=":
                return a <= b
            if op == ">":
                return a > b
            return a >= b
        if not both_numbers:
            raise EmberRuntimeError(E_NUMBERS.format(op=op))
        if op == "-":
            return a - b
        if op == "*":
            return a * b
        if op == "/":
            return a / b  # always a float, like Python 3
        if op == "%":
            return a % b
    except ZeroDivisionError:
        raise EmberRuntimeError(E_DIV_ZERO) from None
    except OverflowError:  # for example a huge integer turned into a float
        raise EmberRuntimeError(E_NUM_RANGE) from None
    raise AssertionError(f"unknown operator {op}")  # pragma: no cover
