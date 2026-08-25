# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Comparison engine — works out what changed between two versions of a
layer and writes it down in plain English.

The wording is deliberately human: a report reads like
``"'height' changed from 12 to 15; geometry edited (area 1200.00 m2 ->
1350.00 m2, +150.00 m2)"`` rather than a machine diff, so it can be
pasted straight into a change log, a permit file or an email.

Everything in this module is plain Python apart from the geometry
helpers, which keeps the logic testable outside QGIS.

Copyright (C) 2026 Grzegorz Gorniak <gorniakgrzegorz@gmail.com>
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# ── change classification ────────────────────────────────────────────
ADDED = "added"
DELETED = "deleted"
MODIFIED = "modified"
UNCHANGED = "unchanged"

NO_VALUE = "no value"


# ── value handling ───────────────────────────────────────────────────

def normalise_value(value: Any) -> Any:
    """Return ``None`` for anything that means "empty".

    NULL, None, an empty string and a string of spaces all describe the
    same thing — an absent value — and reporting a switch between them
    as a change would only produce noise.
    """
    if value is None:
        return None
    # QGIS NULL compares equal to None through its own __eq__, but it is
    # not None, so it has to be caught by name to keep this module free
    # of QGIS imports.
    if type(value).__name__ == "QVariant":
        try:
            if value.isNull():
                return None
            value = value.value()
        except Exception:
            return None
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return value


def values_equal(old: Any, new: Any, case_sensitive: bool = True,
                 tolerance: float = 0.0) -> bool:
    """Compare two attribute values the way a human would.

    Numbers may be compared with a tolerance (useful when one dataset
    has been through a format that rounds), and text may be compared
    ignoring letter case.
    """
    old = normalise_value(old)
    new = normalise_value(new)

    if old is None and new is None:
        return True
    if old is None or new is None:
        return False

    if isinstance(old, bool) or isinstance(new, bool):
        return bool(old) == bool(new)

    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        if tolerance > 0:
            return abs(float(old) - float(new)) <= tolerance
        return float(old) == float(new)

    old_text, new_text = str(old), str(new)
    if not case_sensitive:
        return old_text.casefold() == new_text.casefold()
    return old_text == new_text


def format_value(value: Any, decimals: int = 6) -> str:
    """Turn a value into something readable inside a sentence."""
    value = normalise_value(value)

    if value is None:
        return NO_VALUE
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        text = f"{value:.{decimals}f}".rstrip("0").rstrip(".")
        return text if text not in ("", "-") else "0"
    return str(value)


def format_measure(value: float, decimals: int = 2) -> str:
    """Format a measured quantity (area, length, distance)."""
    return f"{value:.{decimals}f}"


def split_multi_value(value: Any, separator: str = ",") -> set:
    """Split a multi-value field such as ``"A, B, C"`` into a set.

    Fields that hold a list of codes are common in planning, utilities
    and asset registers. Comparing them as plain text would report
    ``"A,B"`` -> ``"B,A"`` as a change, which is not one.
    """
    value = normalise_value(value)
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set)):
        parts = [str(item) for item in value]
    else:
        parts = str(value).split(separator)
    return {part.strip() for part in parts if part.strip()}


# ── English phrasing ─────────────────────────────────────────────────

def describe_value_change(field_name: str, old: Any, new: Any) -> str:
    """One attribute change, written out in English."""
    return (f"'{field_name}' changed from {format_value(old)} "
            f"to {format_value(new)}")


def describe_set_change(field_name: str, old: Any, new: Any,
                        separator: str = ",") -> List[str]:
    """Describe a multi-value field as gains and losses, not as text."""
    old_set = split_multi_value(old, separator)
    new_set = split_multi_value(new, separator)

    gained = sorted(new_set - old_set)
    lost = sorted(old_set - new_set)

    phrases = []
    if gained:
        phrases.append(f"'{field_name}' gained: " + ", ".join(gained))
    if lost:
        phrases.append(f"'{field_name}' lost: " + ", ".join(lost))
    return phrases


def describe_geometry_change(kind: str,
                             old_measure: Optional[float],
                             new_measure: Optional[float],
                             difference: Optional[float],
                             area_unit: str = "m2",
                             length_unit: str = "m") -> str:
    """Describe a geometry edit in the terms that suit its type.

    Polygons are described by area, lines by length and points by how
    far they moved — an area figure for a point would be meaningless.
    """
    if kind == "polygon":
        parts = []
        if old_measure is not None and new_measure is not None:
            delta = new_measure - old_measure
            sign = "+" if delta >= 0 else "-"
            parts.append(
                f"area {format_measure(old_measure)} {area_unit} -> "
                f"{format_measure(new_measure)} {area_unit}, "
                f"{sign}{format_measure(abs(delta))} {area_unit}")
        if difference is not None:
            if difference < 0.01:
                parts.append("shape adjusted by less than "
                             f"0.01 {area_unit}")
            else:
                parts.append(f"{format_measure(difference)} {area_unit} "
                             "of the shape differs")
        return ("geometry edited (" + "; ".join(parts) + ")"
                if parts else "geometry edited")

    if kind == "line":
        if old_measure is not None and new_measure is not None:
            delta = new_measure - old_measure
            sign = "+" if delta >= 0 else "-"
            return (f"geometry edited (length {format_measure(old_measure)} "
                    f"{length_unit} -> {format_measure(new_measure)} "
                    f"{length_unit}, {sign}{format_measure(abs(delta))} "
                    f"{length_unit})")
        return "geometry edited"

    if kind == "point":
        if difference is not None:
            if difference < 0.01:
                return (f"geometry edited (moved less than 0.01 "
                        f"{length_unit})")
            return (f"geometry edited (moved {format_measure(difference)} "
                    f"{length_unit})")
        return "geometry edited"

    return "geometry edited"


# ── one row of the report ────────────────────────────────────────────

@dataclass
class ChangeRecord:
    """Everything the report knows about a single feature."""

    key: str
    change_type: str                      # added / deleted / modified
    attribute_phrases: List[str] = dc_field(default_factory=list)
    geometry_phrase: str = ""
    changed_fields: List[str] = dc_field(default_factory=list)
    geometry_delta: Optional[float] = None
    old_feature_id: Optional[int] = None
    new_feature_id: Optional[int] = None

    @property
    def attribute_description(self) -> str:
        return "; ".join(self.attribute_phrases)

    @property
    def description(self) -> str:
        """The full sentence shown in the report."""
        if self.change_type == ADDED:
            base = "Feature added"
        elif self.change_type == DELETED:
            base = "Feature deleted"
        else:
            base = ""

        parts = [p for p in (base, self.geometry_phrase,
                             self.attribute_description) if p]
        text = "; ".join(parts)
        return (text[0].upper() + text[1:]) if text else ""

    @property
    def changed_field_count(self) -> int:
        return len(self.changed_fields)


# ── attribute comparison ─────────────────────────────────────────────

def compare_attributes(old_values: Dict[str, Any],
                       new_values: Dict[str, Any],
                       fields: Sequence[str],
                       multi_value_fields: Iterable[str] = (),
                       separator: str = ",",
                       case_sensitive: bool = True,
                       numeric_tolerance: float = 0.0
                       ) -> Tuple[List[str], List[str]]:
    """Compare the chosen fields of one feature.

    Returns the English phrases and the list of field names that
    actually changed.
    """
    multi = set(multi_value_fields)
    phrases: List[str] = []
    changed: List[str] = []

    for name in fields:
        old = old_values.get(name)
        new = new_values.get(name)

        if name in multi:
            set_phrases = describe_set_change(name, old, new, separator)
            if set_phrases:
                phrases.extend(set_phrases)
                changed.append(name)
            continue

        if not values_equal(old, new, case_sensitive, numeric_tolerance):
            phrases.append(describe_value_change(name, old, new))
            changed.append(name)

    return phrases, changed


def build_key(value: Any, case_sensitive: bool = True) -> Optional[str]:
    """Normalise a matching key so that ' A1 ' and 'a1' can be paired."""
    value = normalise_value(value)
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip()
    if not text:
        return None
    return text if case_sensitive else text.casefold()


def summarise(records: Sequence[ChangeRecord]) -> Dict[str, Any]:
    """Counts for the summary report."""
    counts = {ADDED: 0, DELETED: 0, MODIFIED: 0}
    per_field: Dict[str, int] = {}
    geometry_edits = 0

    for record in records:
        counts[record.change_type] = counts.get(record.change_type, 0) + 1
        if record.geometry_phrase:
            geometry_edits += 1
        for name in record.changed_fields:
            per_field[name] = per_field.get(name, 0) + 1

    return {
        "added": counts.get(ADDED, 0),
        "deleted": counts.get(DELETED, 0),
        "modified": counts.get(MODIFIED, 0),
        "total": len(records),
        "geometry_edits": geometry_edits,
        "per_field": dict(sorted(per_field.items(),
                                 key=lambda kv: (-kv[1], kv[0]))),
    }
