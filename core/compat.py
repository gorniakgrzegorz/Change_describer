# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Compatibility helpers that keep the plugin working across QGIS 3.22 - 4.x.

QGIS changed the way vector fields are declared: older releases take a
``QVariant.Type``, newer ones take a ``QMetaType.Type``. Instead of
picking one and breaking on the other, we try the modern call first and
fall back to the legacy one.
"""
from __future__ import annotations

from qgis.core import QgsField

_MODERN_TYPES = None
_LEGACY_TYPES = None

try:                                    # QGIS 3.38+ / Qt6
    from qgis.PyQt.QtCore import QMetaType
    _MODERN_TYPES = {
        "string": QMetaType.Type.QString,
        "int": QMetaType.Type.Int,
        "double": QMetaType.Type.Double,
    }
except Exception:                       # pragma: no cover - very old builds
    _MODERN_TYPES = None

try:                                    # QGIS 3.x / Qt5
    from qgis.PyQt.QtCore import QVariant
    _LEGACY_TYPES = {
        "string": QVariant.String,
        "int": QVariant.Int,
        "double": QVariant.Double,
    }
except Exception:                       # pragma: no cover
    _LEGACY_TYPES = None


def make_field(name: str, kind: str = "string", length: int = 0,
               precision: int = 0) -> QgsField:
    """Create a ``QgsField`` regardless of the QGIS/Qt generation in use.

    ``kind`` is one of ``"string"``, ``"int"``, ``"double"``.
    """
    errors = []

    if _MODERN_TYPES is not None:
        try:
            if length or precision:
                return QgsField(name, _MODERN_TYPES[kind],
                                len=length, prec=precision)
            return QgsField(name, _MODERN_TYPES[kind])
        except Exception as exc:        # pragma: no cover - fallback path
            errors.append(str(exc))

    if _LEGACY_TYPES is not None:
        try:
            if length or precision:
                return QgsField(name, _LEGACY_TYPES[kind],
                                len=length, prec=precision)
            return QgsField(name, _LEGACY_TYPES[kind])
        except Exception as exc:        # pragma: no cover
            errors.append(str(exc))

    raise RuntimeError(
        f"Could not create field '{name}' on this QGIS build: "
        + "; ".join(errors))
