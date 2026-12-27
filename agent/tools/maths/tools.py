"""`calculate` and `dates`: exact arithmetic and date counting for the agent.

A 2B model adds five amounts in its head and is off by 60; it counts days
between dates worse. These take what the model writes well -- the sum as an
expression, `3940 + 824.82 + 1895.5` -- and do the part it does badly.

Both take one string, so the model never chooses between operations or
counts arguments. It is parsed with Python's own parser and only an allow-list
of nodes is evaluated (numbers, strings, + - * / // ** and the functions
below): nothing is executed. Money stays exact: numbers are `Decimal`, so
0.1 + 0.2 is 0.3.
"""

from __future__ import annotations

from typing import Any

from strands import tool

from agent.tools.maths.dates import DATE_FUNCTIONS
from agent.tools.maths.expression import NUMBER_FUNCTIONS, _result

# ------------------------------------------------------------------ tools --

@tool(name="calculate")
def calculate(expression: str) -> dict[str, Any]:
    """Exact arithmetic. Use it for EVERY sum, difference, percentage, average or tax; never work one out yourself.

    One expression, numbers copied as they appear:
      "3940 + 824.82 + 1895.5" -> 6660.32
      "2750 + percent(18, 2750)" -> 3245 (2750 with 18% tax added)
      "as_percent(495, 2750)" -> 18 (495 is what % of 2750)
    Also sum, min, max, average, round(x, places), abs, sqrt. Not SQL: total a file's rows with read_file's sql.
    """
    return _result(expression, NUMBER_FUNCTIONS)


@tool(name="dates")
def dates(expression: str) -> dict[str, Any]:
    """Exact dates. Use it for every weekday, number of days or working days, or date to come; never count yourself.

    One expression, every date quoted: days_between("2 Oct 2026", "15 Nov 2026"), days_until(date),
    add_days(date, 45), weekday(date), today(), and workdays(start, end, [holidays]) or
    days_off(start, end, [holidays]), both ends included; weekend=["Sun"] where Saturday is worked.
    """
    return _result(expression, DATE_FUNCTIONS)


def maths_tools() -> list[Any]:
    return [calculate, dates]


#: The tools this module provides, by the name the agent sees.


__all__ = ["calculate", "dates", "maths_tools"]
