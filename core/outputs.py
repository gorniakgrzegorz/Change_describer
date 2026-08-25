# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Turning change records into things you can actually use: a report table,
a map layer of the changed features, a CSV file and an HTML summary.

Copyright (C) 2026 Grzegorz Gorniak <gorniakgrzegorz@gmail.com>
"""
from __future__ import annotations

import csv
import html
import os
from contextlib import suppress
from datetime import datetime
from typing import Dict, Optional, Sequence

from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsFeature,
    QgsFeatureRequest,
    QgsFillSymbol,
    QgsLineSymbol,
    QgsMarkerSymbol,
    QgsProject,
    QgsRendererCategory,
    QgsVectorLayer,
)

from .comparer import ADDED, DELETED, MODIFIED, ChangeRecord, summarise
from .compat import make_field

# Colours used for the change layer — kept colour-blind friendly.
CHANGE_COLOURS = {
    ADDED: "#2e9e4f",        # green  — new feature
    DELETED: "#d1495b",      # red    — feature gone
    MODIFIED: "#00bde7",     # cyan   — feature edited
}

REPORT_FIELDS = (
    ("key", "string", 255),
    ("change_type", "string", 20),
    ("description", "string", 10000),
    ("attribute_changes", "string", 10000),
    ("geometry_change", "string", 2000),
    ("changed_fields", "string", 2000),
    ("changed_field_count", "int", 0),
    ("geometry_delta", "double", 0),
)


def _replace_existing(name: str) -> None:
    """Remove a layer of the same name so repeated runs stay tidy."""
    project = QgsProject.instance()
    for layer in project.mapLayersByName(name):
        project.removeMapLayer(layer.id())


def build_report_table(records: Sequence[ChangeRecord],
                       table_name: str,
                       key_field_label: str = "key") -> QgsVectorLayer:
    """Create the attribute-only report table."""
    _replace_existing(table_name)

    table = QgsVectorLayer("None", table_name, "memory")
    provider = table.dataProvider()

    fields = []
    for name, kind, length in REPORT_FIELDS:
        label = key_field_label if name == "key" else name
        fields.append(make_field(label, kind, length))
    provider.addAttributes(fields)
    table.updateFields()

    rows = []
    for record in records:
        feature = QgsFeature(table.fields())
        feature.setAttributes([
            record.key,
            record.change_type,
            record.description,
            record.attribute_description,
            record.geometry_phrase,
            ", ".join(record.changed_fields),
            record.changed_field_count,
            record.geometry_delta,
        ])
        rows.append(feature)

    provider.addFeatures(rows)
    table.updateExtents()
    return table


def build_change_layer(records: Sequence[ChangeRecord],
                       old_layer: QgsVectorLayer,
                       new_layer: QgsVectorLayer,
                       layer_name: str) -> Optional[QgsVectorLayer]:
    """Create a map layer holding only the features that changed.

    Added and modified features keep the geometry of the new version;
    deleted features keep the geometry they had in the old version, so
    that what disappeared is still visible on the map.
    """
    if new_layer is None or not new_layer.isSpatial():
        return None

    _replace_existing(layer_name)

    geometry_name = new_layer.wkbType()
    from qgis.core import QgsWkbTypes
    uri = (f"{QgsWkbTypes.displayString(geometry_name)}"
           f"?crs={new_layer.crs().authid()}")
    layer = QgsVectorLayer(uri, layer_name, "memory")
    if not layer.isValid():
        return None

    provider = layer.dataProvider()
    provider.addAttributes([
        make_field("key", "string", 255),
        make_field("change_type", "string", 20),
        make_field("description", "string", 10000),
        make_field("changed_fields", "string", 2000),
        make_field("geometry_delta", "double"),
    ])
    layer.updateFields()

    def fetch(source: QgsVectorLayer, feature_id: Optional[int]):
        if source is None or feature_id is None:
            return None
        request = QgsFeatureRequest().setFilterFid(feature_id)
        for found in source.getFeatures(request):
            return found
        return None

    rows = []
    for record in records:
        if record.change_type == DELETED:
            source_feature = fetch(old_layer, record.old_feature_id)
        else:
            source_feature = fetch(new_layer, record.new_feature_id)
        if source_feature is None:
            continue

        feature = QgsFeature(layer.fields())
        feature.setGeometry(source_feature.geometry())
        feature.setAttributes([
            record.key,
            record.change_type,
            record.description,
            ", ".join(record.changed_fields),
            record.geometry_delta,
        ])
        rows.append(feature)

    provider.addFeatures(rows)
    layer.updateExtents()
    _style_change_layer(layer)
    return layer


def _style_change_layer(layer: QgsVectorLayer) -> None:
    """Colour the change layer by change type, with a readable legend."""
    from qgis.core import QgsWkbTypes

    labels = {
        ADDED: "Added",
        DELETED: "Deleted",
        MODIFIED: "Modified",
    }
    geometry_type = layer.geometryType()
    categories = []

    for value, colour in CHANGE_COLOURS.items():
        if geometry_type == QgsWkbTypes.GeometryType.PolygonGeometry:
            symbol = QgsFillSymbol.createSimple({
                "color": f"{colour}66",
                "outline_color": colour,
                "outline_width": "0.6",
            })
        elif geometry_type == QgsWkbTypes.GeometryType.LineGeometry:
            symbol = QgsLineSymbol.createSimple({
                "color": colour,
                "width": "0.8",
            })
        else:
            symbol = QgsMarkerSymbol.createSimple({
                "name": "circle",
                "color": colour,
                "outline_color": "#ffffff",
                "size": "3.0",
            })
        categories.append(
            QgsRendererCategory(value, symbol, labels.get(value, value)))

    with suppress(Exception):
        layer.setRenderer(
            QgsCategorizedSymbolRenderer("change_type", categories))
        layer.triggerRepaint()


def export_csv(records: Sequence[ChangeRecord], path: str,
               key_field_label: str = "key") -> str:
    """Write the report to a UTF-8 CSV file that Excel opens correctly."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        raise ValueError(f"The target folder does not exist: {folder}")

    # utf-8-sig keeps Excel from mangling non-ASCII characters
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle, delimiter=";",
                            quoting=csv.QUOTE_MINIMAL)
        writer.writerow([
            key_field_label, "change_type", "description",
            "attribute_changes", "geometry_change", "changed_fields",
            "changed_field_count", "geometry_delta",
        ])
        for record in records:
            writer.writerow([
                record.key,
                record.change_type,
                record.description,
                record.attribute_description,
                record.geometry_phrase,
                ", ".join(record.changed_fields),
                record.changed_field_count,
                "" if record.geometry_delta is None
                else f"{record.geometry_delta:.4f}",
            ])
    return path


def build_html_summary(records: Sequence[ChangeRecord],
                       old_layer_name: str,
                       new_layer_name: str,
                       key_field: str,
                       compare_fields: Sequence[str]) -> str:
    """A short, printable summary of the comparison."""
    stats = summarise(records)
    esc = html.escape
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    per_field_rows = "".join(
        f"<tr><td>{esc(name)}</td><td class='num'>{count}</td></tr>"
        for name, count in stats["per_field"].items()
    ) or "<tr><td colspan='2'>No attribute changes.</td></tr>"

    examples = "".join(
        f"<li><b>{esc(r.key)}</b> — {esc(r.description)}</li>"
        for r in records[:15]
    ) or "<li>No differences found.</li>"

    more = (f"<p class='muted'>… and {len(records) - 15} more "
            f"change(s) in the report table.</p>"
            if len(records) > 15 else "")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Change report — {esc(new_layer_name)}</title>
<style>
 body {{ font-family: Segoe UI, Arial, sans-serif; color:#1a1a1a;
         margin: 24px; line-height: 1.5; }}
 h1 {{ font-size: 20px; margin: 0 0 4px 0; }}
 h2 {{ font-size: 15px; margin: 22px 0 6px 0; color:#00799a; }}
 .muted {{ color:#607d8b; font-size: 12px; }}
 table {{ border-collapse: collapse; margin-top: 6px; }}
 th, td {{ border: 1px solid #d7e3e8; padding: 4px 10px;
           font-size: 13px; text-align: left; }}
 th {{ background: #e8f8fc; }}
 td.num {{ text-align: right; }}
 .cards {{ display: flex; gap: 10px; margin-top: 10px; }}
 .card {{ border: 1px solid #d7e3e8; border-radius: 6px;
          padding: 8px 14px; min-width: 96px; }}
 .card b {{ display:block; font-size: 22px; }}
 ul {{ padding-left: 20px; font-size: 13px; }}
 footer {{ margin-top: 26px; font-size: 11px; color:#607d8b; }}
 a {{ color:#000; text-decoration:none; }}
</style></head><body>
<h1>Change report</h1>
<p class="muted">
  Previous version: <b>{esc(old_layer_name)}</b> &nbsp;→&nbsp;
  current version: <b>{esc(new_layer_name)}</b><br>
  Features matched on <b>{esc(key_field)}</b> ·
  {len(compare_fields)} field(s) compared · generated {stamp}
</p>

<div class="cards">
  <div class="card"><b>{stats['added']}</b>added</div>
  <div class="card"><b>{stats['deleted']}</b>deleted</div>
  <div class="card"><b>{stats['modified']}</b>modified</div>
  <div class="card"><b>{stats['geometry_edits']}</b>geometry edits</div>
</div>

<h2>Changes per field</h2>
<table><tr><th>Field</th><th>Features changed</th></tr>
{per_field_rows}</table>

<h2>Examples</h2>
<ul>{examples}</ul>
{more}

<footer>Generated by Change Describer ·
<a href="mailto:gorniakgrzegorz@gmail.com">© Grzegorz Górniak</a></footer>
</body></html>"""


def save_html_summary(content: str, path: str) -> str:
    """Write the HTML summary next to wherever the user asked."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        raise ValueError(f"The target folder does not exist: {folder}")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    return path


def field_statistics(records: Sequence[ChangeRecord]) -> Dict[str, int]:
    """Convenience wrapper used by the dialog's log."""
    return summarise(records)["per_field"]
