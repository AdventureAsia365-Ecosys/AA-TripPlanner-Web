"""AA-1223 (S300 UI audit B3-1) — Dev test data never reaches a traveller.

Test data on Dev is named by a workspace rule: its name starts with "SYNTHETIC" or "E2E", or carries the word
"synthetic". CIS 518 leaves such tours out of every catalog view (``catalog._live_tour``); this is the same rule for
what TripPlanner reads from views it does not own the rule of (Booking's ``booking.v_place_addons`` add-on offers),
so a test offer such as "SYNTHETIC S289 Cu Chi tunnels half day" is never listed on a trip.

Keep it equal to the CIS rule (AA-CIS-App api/migrations/518_*.sql: ``~* '\\msynthetic\\M|(^|\\n)\\s*e2e\\M'``).
"""
from __future__ import annotations

import re
from typing import Optional

_RULE = re.compile(r"\bsynthetic\b|(?:^|\n)\s*e2e\b", re.IGNORECASE)


def is_synthetic(name: Optional[str]) -> bool:
    """True for a Dev test item's name (the CIS 518 rule)."""
    return bool(name) and _RULE.search(str(name)) is not None
