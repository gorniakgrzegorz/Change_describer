# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Change Describer — plugin entry point.

Adds one toolbar button (icon plus label) that opens the comparison
window.

Copyright (C) 2026 Grzegorz Gorniak <gorniakgrzegorz@gmail.com>
"""
from __future__ import annotations

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox, QToolBar, QToolButton

MENU = "&Change Describer"


class ChangeDescriber:
    """Wires the plugin into the QGIS interface."""

    TOOLBAR_NAME = "Change Describer"

    def __init__(self, iface):
        self.iface = iface
        self.plugin_dir = os.path.dirname(__file__)
        self.action = None
        self.toolbar: QToolBar | None = None
        self.dialog = None

    # ── QGIS life cycle ──────────────────────────────────────────────

    def initGui(self) -> None:
        """Called by QGIS on start-up."""
        icon = QIcon(os.path.join(self.plugin_dir, "icon.svg"))
        if icon.isNull():
            icon = QIcon(os.path.join(self.plugin_dir, "icon.png"))

        self.action = QAction(icon, "Change Describer",
                              self.iface.mainWindow())
        self.action.setToolTip(
            "Compare two versions of a layer and describe the "
            "differences in plain English")
        self.action.triggered.connect(self.run)

        self.toolbar = self.iface.addToolBar(self.TOOLBAR_NAME)
        self.toolbar.setObjectName("ChangeDescriberToolbar")
        button = QToolButton()
        button.setDefaultAction(self.action)
        button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toolbar.addWidget(button)

        self.iface.addPluginToVectorMenu(MENU, self.action)

    def unload(self) -> None:
        """Called by QGIS when the plugin is switched off."""
        if self.dialog is not None:
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None
        if self.action is not None:
            self.iface.removePluginVectorMenu(MENU, self.action)
        if self.toolbar is not None:
            self.toolbar.deleteLater()
            self.toolbar = None

    # ── the window ───────────────────────────────────────────────────

    def run(self) -> None:
        """Open the comparison window (reused between runs)."""
        try:
            if self.dialog is None:
                from .dialogs.main_dialog import ChangeDescriberDialog
                self.dialog = ChangeDescriberDialog(
                    self.iface, self.plugin_dir,
                    self.iface.mainWindow())
            self.dialog.show()
            self.dialog.raise_()
            self.dialog.activateWindow()
        except Exception as error:
            QMessageBox.critical(
                self.iface.mainWindow(),
                "Change Describer could not start",
                f"The plugin window failed to open:\n{error}")
