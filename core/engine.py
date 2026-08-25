# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The part that talks to QGIS: reads two versions of a layer, measures
geometry changes and hands the result to :mod:`comparer`.

Geometry is measured with ``QgsDistanceArea`` using the project
ellipsoid, so areas and lengths come out in metres regardless of the
layer's coordinate reference system.

Copyright (C) 2026 Grzegorz Gorniak <gorniakgrzegorz@gmail.com>
"""
from __future__ import annotations

from contextlib import suppress
from typing import Callable, Dict, List, Optional, Sequence

from qgis.core import (
    QgsDistanceArea,
    QgsProject,
    QgsUnitTypes,
    QgsVectorLayer,
    QgsWkbTypes,
)

from .comparer import (
    ADDED,
    DELETED,
    MODIFIED,
    ChangeRecord,
    build_key,
    compare_attributes,
    describe_geometry_change,
)


class DuplicateKeyError(ValueError):
    """Raised when a matching key is not unique inside one layer."""


class MissingKeyError(ValueError):
    """Raised when a feature has no value in the matching field."""


def geometry_kind(layer: QgsVectorLayer) -> str:
    """``"point"``, ``"line"``, ``"polygon"`` or ``"none"``."""
    if layer is None or not layer.isSpatial():
        return "none"
    geom_type = layer.geometryType()
    if geom_type == QgsWkbTypes.GeometryType.PointGeometry:
        return "point"
    if geom_type == QgsWkbTypes.GeometryType.LineGeometry:
        return "line"
    if geom_type == QgsWkbTypes.GeometryType.PolygonGeometry:
        return "polygon"
    return "none"


def common_fields(old_layer: QgsVectorLayer,
                  new_layer: QgsVectorLayer) -> List[str]:
    """Field names present in both layers, in the new layer's order."""
    if old_layer is None or new_layer is None:
        return []
    old_names = set(old_layer.fields().names())
    return [name for name in new_layer.fields().names()
            if name in old_names]


def _measurer(layer: QgsVectorLayer) -> QgsDistanceArea:
    """A distance/area calculator set up for *layer*."""
    measurer = QgsDistanceArea()
    project = QgsProject.instance()
    with suppress(Exception):
        measurer.setSourceCrs(layer.crs(), project.transformContext())
    with suppress(Exception):
        ellipsoid = project.ellipsoid()
        measurer.setEllipsoid(ellipsoid if ellipsoid else "WGS84")
    return measurer


def _unit_labels(measurer: QgsDistanceArea) -> tuple[str, str]:
    """Short unit names to use in the sentences, e.g. ``("m2", "m")``."""
    area_unit, length_unit = "m2", "m"
    with suppress(Exception):
        length_unit = QgsUnitTypes.toAbbreviatedString(
            measurer.lengthUnits())
    with suppress(Exception):
        area_unit = QgsUnitTypes.toAbbreviatedString(measurer.areaUnits())
    return area_unit or "m2", length_unit or "m"


class LayerComparer:
    """Compares two versions of one layer and returns change records."""

    def __init__(self,
                 old_layer: QgsVectorLayer,
                 new_layer: QgsVectorLayer,
                 key_field: str,
                 compare_fields: Sequence[str],
                 multi_value_fields: Sequence[str] = (),
                 separator: str = ",",
                 compare_geometry: bool = True,
                 case_sensitive_values: bool = True,
                 case_sensitive_keys: bool = True,
                 numeric_tolerance: float = 0.0,
                 report_unchanged: bool = False):
        self.old_layer = old_layer
        self.new_layer = new_layer
        self.key_field = key_field
        self.compare_fields = list(compare_fields)
        self.multi_value_fields = list(multi_value_fields)
        self.separator = separator or ","
        self.compare_geometry = compare_geometry
        self.case_sensitive_values = case_sensitive_values
        self.case_sensitive_keys = case_sensitive_keys
        self.numeric_tolerance = numeric_tolerance
        self.report_unchanged = report_unchanged

        self.warnings: List[str] = []
        self.geometry_kind = geometry_kind(new_layer)

    # ── reading ──────────────────────────────────────────────────────

    def _index_layer(self, layer: QgsVectorLayer) -> Dict[str, object]:
        """Build a ``{key: feature}`` index and reject ambiguous keys."""
        index: Dict[str, object] = {}
        missing = 0

        for feature in layer.getFeatures():
            key = build_key(feature[self.key_field],
                            self.case_sensitive_keys)
            if key is None:
                missing += 1
                continue
            if key in index:
                raise DuplicateKeyError(
                    f"Layer '{layer.name()}' uses the value '{key}' in "
                    f"field '{self.key_field}' more than once. The "
                    f"matching field has to identify each feature "
                    f"uniquely — pick another field, or make the values "
                    f"unique before comparing.")
            index[key] = feature

        if missing:
            self.warnings.append(
                f"{missing} feature(s) in '{layer.name()}' have no value "
                f"in '{self.key_field}' and were skipped — they cannot be "
                f"matched to anything.")
        return index

    # ── geometry ─────────────────────────────────────────────────────

    def _geometry_change(self, old_feature, new_feature):
        """Return ``(phrase, delta)`` describing the geometry edit."""
        if not self.compare_geometry or self.geometry_kind == "none":
            return "", None

        old_geom = old_feature.geometry()
        new_geom = new_feature.geometry()

        old_empty = old_geom is None or old_geom.isEmpty()
        new_empty = new_geom is None or new_geom.isEmpty()

        if old_empty and new_empty:
            return "", None
        if old_empty:
            return "geometry added", None
        if new_empty:
            return "geometry removed", None
        if new_geom.equals(old_geom):
            return "", None

        measurer = _measurer(self.new_layer)
        area_unit, length_unit = _unit_labels(measurer)
        old_measure = new_measure = difference = None

        try:
            if self.geometry_kind == "polygon":
                old_measure = measurer.measureArea(old_geom)
                new_measure = measurer.measureArea(new_geom)
                with suppress(Exception):
                    difference = measurer.measureArea(
                        new_geom.symDifference(old_geom))
            elif self.geometry_kind == "line":
                old_measure = measurer.measureLength(old_geom)
                new_measure = measurer.measureLength(new_geom)
            else:                       # point
                with suppress(Exception):
                    difference = measurer.measureLine(
                        old_geom.centroid().asPoint(),
                        new_geom.centroid().asPoint())
        except Exception as exc:        # pragma: no cover - defensive
            self.warnings.append(
                f"Could not measure a geometry change: {exc}")

        phrase = describe_geometry_change(
            self.geometry_kind, old_measure, new_measure, difference,
            area_unit, length_unit)

        delta = difference
        if delta is None and old_measure is not None \
                and new_measure is not None:
            delta = round(new_measure - old_measure, 4)
        return phrase, (round(delta, 4) if delta is not None else None)

    # ── main entry point ─────────────────────────────────────────────

    def run(self, progress_cb: Optional[Callable[[int, str], None]] = None
            ) -> List[ChangeRecord]:
        """Compare the two layers and return one record per change."""
        def report(percent: int, message: str) -> None:
            if progress_cb is not None:
                progress_cb(percent, message)

        report(5, "Reading the previous version...")
        old_index = self._index_layer(self.old_layer)
        report(25, "Reading the current version...")
        new_index = self._index_layer(self.new_layer)

        records: List[ChangeRecord] = []
        total = max(len(new_index), 1)

        report(40, "Comparing features...")
        for position, key in enumerate(sorted(new_index.keys()), start=1):
            new_feature = new_index[key]

            if key not in old_index:
                records.append(ChangeRecord(
                    key=key, change_type=ADDED,
                    new_feature_id=new_feature.id()))
                continue

            old_feature = old_index[key]
            geometry_phrase, delta = self._geometry_change(
                old_feature, new_feature)

            old_values = {name: old_feature[name]
                          for name in self.compare_fields}
            new_values = {name: new_feature[name]
                          for name in self.compare_fields}

            phrases, changed = compare_attributes(
                old_values, new_values, self.compare_fields,
                self.multi_value_fields, self.separator,
                self.case_sensitive_values, self.numeric_tolerance)

            if phrases or geometry_phrase or self.report_unchanged:
                records.append(ChangeRecord(
                    key=key,
                    change_type=(MODIFIED if (phrases or geometry_phrase)
                                 else "unchanged"),
                    attribute_phrases=phrases,
                    geometry_phrase=geometry_phrase,
                    changed_fields=changed,
                    geometry_delta=delta,
                    old_feature_id=old_feature.id(),
                    new_feature_id=new_feature.id()))

            if position % 200 == 0:
                report(40 + int(45 * position / total),
                       f"Comparing features... ({position}/{total})")

        report(88, "Looking for deleted features...")
        for key in sorted(old_index.keys()):
            if key not in new_index:
                records.append(ChangeRecord(
                    key=key, change_type=DELETED,
                    old_feature_id=old_index[key].id()))

        report(92, f"{len(records)} change(s) found.")
        return records
