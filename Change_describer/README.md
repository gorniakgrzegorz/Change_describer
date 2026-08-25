# Change Describer — QGIS plugin

**Compare two versions of any vector layer and get the differences
written out in plain English.**

Instead of a raw diff, Change Describer produces readable sentences you
can paste straight into a change log, a permit file, a QA report or an
email:

> `'height' changed from 12 to 15; 'zoning' gained: RES; geometry edited (area 1200.00 m2 -> 1350.00 m2, +150.00 m2)`

**Author:** Grzegorz Górniak (gorniakgrzegorz@gmail.com)
**Licence:** GPL-2.0-or-later
**Requires:** QGIS 3.22 or newer — nothing else

---

## Why two layers?

This is the part that trips people up. QGIS has no memory of what your
data looked like last month, so **you provide both versions yourself**:

| Box in the plugin | What to put there |
|---|---|
| Previous version (before) | last year's export, the approved document, a copy made before editing |
| Current version (after) | today's working copy, the new submission, the file you just edited |

The two may be in different formats — a GeoPackage compared against a
Shapefile is fine — as long as both are loaded in the project.

**A good habit:** before you start editing, right-click the layer →
*Export* → *Save features as…* and name the copy something like
`parcels_2025_baseline`. That copy is your "before".

## Matching: features are paired by a field, not by position

Feature order and internal IDs change every time a file is re-saved, so
the plugin pairs features by a field you choose — a parcel number, an
asset ID, a designation code.

That field must be **unique and filled in across both layers**. The
plugin checks this the moment you pick it and reports the offending
values if there are any. Without a reliable identifier there is no way
to tell an edited feature from a deletion plus an addition.

## Choosing what counts as a change

Only fields present in **both** layers are listed. Tick the ones that
matter — leaving out `last_edited` or `gml_id` keeps the report clean.

- **Multi-value** — for fields holding a list of codes such as
  `"RES, COM, IND"`. Compared as sets, so reordering is not reported
  while an added or removed code is.
- **Numeric tolerance** — numbers closer than this count as equal.
- **Geometry** — described in fitting terms: area for polygons, length
  for lines, distance moved for points. Measured with the project
  ellipsoid, so figures are correct in any CRS.

## What you get

| Output | Description |
|---|---|
| Report table | One row per change: key, change type, English description, changed fields, measured geometry difference |
| Change layer | Only the changed features, on the map, colour-coded — green added, red deleted, cyan modified. Deleted features keep their old geometry |
| CSV | UTF-8 with BOM, opens correctly in Excel |
| HTML summary | Counts, most edited fields, examples — ready to print or attach |

## Installation

1. QGIS → Plugins → Manage and Install Plugins…
2. **Install from ZIP** tab
3. Pick `Change_describer.zip` → **Install Plugin**
4. A **Change Describer** button appears on the toolbar

## Typical uses

- change detection and data versioning
- quality control after a bulk edit or a data migration
- verifying what a contractor actually delivered
- documenting revisions of a plan or a permit drawing
- building a change log for a regularly published dataset
- audit trails for regulated data

## Structure

```
Change_describer/
├── metadata.txt              plugin metadata for QGIS
├── main_plugin.py            toolbar button, window handling
├── dialogs/main_dialog.py    the plugin window and the built-in guide
└── core/
    ├── comparer.py           comparison logic and English phrasing
    ├── engine.py             reads QGIS layers, measures geometry
    ├── outputs.py            report table, change layer, CSV, HTML
    └── compat.py             QGIS 3.22 - 4.x field compatibility
```

## Notes

- Attribute-only tables (no geometry) are supported — geometry
  comparison is simply skipped.
- NULL, an empty string and whitespace are treated as the same absent
  value, so switching between them is not reported as a change.
- Running the plugin again replaces the previous report of the same
  name instead of piling up duplicates.
