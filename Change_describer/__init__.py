# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""Change Describer — QGIS plugin loader."""


def classFactory(iface):        # noqa: N802 (name required by QGIS)
    from .main_plugin import ChangeDescriber
    return ChangeDescriber(iface)
