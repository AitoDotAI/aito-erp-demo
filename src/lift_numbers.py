"""Lifts as numbers to send to a page.

A lift multiplies a probability, so 0.0052 and 0.5 are both ordinary: the first says "a word is
missing although its usual partner is there". Two or three decimals would make 0.0004 a 0, which
prints as "× 0". The same rule as in the e-commerce demo.
"""

from __future__ import annotations

SMALL = 0.05   # below this, digits are counted from the first one that isn't 0


def round_lift(lift: float, decimals: int = 3) -> float:
    """`decimals` decimals, or three significant digits for a small lift: 0.00043219 → 0.000432."""
    return float(f"{lift:.3g}") if abs(lift) < SMALL else round(lift, decimals)
