"""Travel months and the filter facts of a country's tour list (browse Lambda, read-only).

`months_from_text` reads the months a free-text `best_time_to_go` names (moved from catalog.py, which re-exports it:
the tour list's `month` filter, the tenant tour list and the tests use it). AA-1342 (S300 UI audit T4): `tour_facets` /
`add_tour_facets` give every tour of a country page's full list (`tour_list`) the facts its filter chips need, from
the rows the page already read (no extra read).
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")

_MONTH_RE = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
             r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
_TOKEN_RE = re.compile(rf"\b({_MONTH_RE})\b|(\bto\b|\btill\b|\buntil\b|\bthrough\b|[-–—])", re.I)
_ALL_YEAR_RE = re.compile(r"all[\s-]*year|year[\s-]*round|any\s*time|all\s+seasons", re.I)
# Clause breaks; a negating word also starts a new clause ("October to April but avoid Tet").
_CLAUSE_RE = re.compile(r"[.;,()\n]+|\s+(?=(?:but|except|excluding|avoid|avoiding|not)\b)", re.I)
_NEGATED_RE = re.compile(r"^\s*(?:but\s+)?(?:avoid|avoiding|not|except|excluding)\b", re.I)


def _clause_months(clause: str) -> set[int]:
    """Months a clause names: single months and ranges (a range wraps the year end)."""
    seq: list[Any] = []
    for m in _TOKEN_RE.finditer(clause):
        name, sep = m.group(1), m.group(2)
        if name:
            # "may" is a month only when written "May" (not the verb: "rain may fall").
            if name.lower() == "may" and not name[0].isupper():
                continue
            seq.append(MONTHS.index(name[:3].lower()) + 1)
        elif sep and seq and isinstance(seq[-1], int):
            seq.append("-")
    months: set[int] = set()
    i = 0
    while i < len(seq):
        m = seq[i]
        if isinstance(m, int) and i + 2 < len(seq) and seq[i + 1] == "-" and isinstance(seq[i + 2], int):
            k, b = m, seq[i + 2]
            while True:
                months.add(k)
                if k == b:
                    break
                k = k % 12 + 1
            i += 3
        else:
            if isinstance(m, int):
                months.add(m)
            i += 1
    return months


def months_from_text(text: Optional[str]) -> Optional[set[int]]:
    """Months (1-12) a free-text `best_time_to_go` covers, or None when it names no month.

    Handles "October to April", "Oct - Mar", "Nov–Feb and Jul–Aug", "March, April and May",
    "all year" / "year-round". A range wraps the year end (Nov to Feb = 11, 12, 1, 2). Clauses
    that start with "avoid" / "not" / "except" / "excluding" remove their months instead
    ("All year except July", "October to April, avoid June to August").
    """
    if not text:
        return None
    good: set[int] = set()
    bad: set[int] = set()
    all_year = False
    for clause in _CLAUSE_RE.split(text):
        if not clause or not clause.strip():
            continue
        if _NEGATED_RE.match(clause):
            bad |= _clause_months(clause)
        else:
            all_year = all_year or bool(_ALL_YEAR_RE.search(clause))
            good |= _clause_months(clause)
    if all_year or (bad and not good):
        good = set(range(1, 13))
    months = good - bad
    return months or None


def tour_facets(card: dict, place_rows: Iterable[Any]) -> dict:
    """AA-1342: the filter facts of one tour of a country page's full list (no extra read).

    `activity_types`: the place activity types of its days (catalog.v_tour_place rows the page already read), most
    frequent first then by name; `months`: the travel months its best_time_to_go names (months_from_text), sorted, or
    None when it names no month (the list then keeps the tour under every month: unknown is not "wrong season")."""
    acts: dict[str, int] = {}
    for r in place_rows:
        if r["tour_id"] != card["tour_id"]:
            continue
        for a in r["activity_types"] or []:
            acts[a] = acts.get(a, 0) + 1
    months = months_from_text(card.get("best_time_to_go"))
    return {
        "activity_types": [a for a, _ in sorted(acts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "months": sorted(months) if months else None,
    }


def add_tour_facets(cards: list[dict], place_rows: Iterable[Any]) -> None:
    """Every card gets its facts (`tour_facets`), in place; the place rows are grouped by tour once."""
    by_tour: dict[str, list] = {}
    for r in place_rows:
        by_tour.setdefault(r["tour_id"], []).append(r)
    for c in cards:
        c.update(tour_facets(c, by_tour.get(c["tour_id"], [])))
