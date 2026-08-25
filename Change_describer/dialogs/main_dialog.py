# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The plugin window: pick two versions of a layer, choose what to compare,
get a plain-English report.

Copyright (C) 2026 Grzegorz Gorniak <gorniakgrzegorz@gmail.com>
"""
from __future__ import annotations

import os
from contextlib import suppress

from qgis.core import Qgis, QgsMapLayerProxyModel, QgsProject, QgsVectorLayer
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTextBrowser,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.comparer import summarise
from ..core.engine import LayerComparer, common_fields
from ..core.outputs import (
    build_change_layer,
    build_html_summary,
    build_report_table,
    export_csv,
    save_html_summary,
)

BRAND = "#00bde7"
BRAND_DARK = "#009ec2"

STYLE = f"""
QDialog {{ background: #ffffff; }}
QLabel {{ color: #1a1a1a; }}
QLabel#title {{ font-size: 15px; font-weight: bold; color: #ffffff; }}
QLabel#subtitle {{ font-size: 11px; color: #eafaff; }}
QWidget#header {{ background: {BRAND}; border-radius: 4px; }}
QLabel#hint {{ color: #607d8b; font-size: 11px; }}
QLabel#status_ok {{ color: #2e9e4f; font-size: 11px; }}
QLabel#status_warn {{ color: #c0392b; font-size: 11px; }}
QLabel#signature {{ color: #000000; font-size: 10px; padding: 2px 2px 0 0; }}
QGroupBox {{
    border: 1px solid #d7e3e8; border-radius: 4px;
    margin-top: 9px; padding-top: 8px;
    font-weight: bold; color: #37474f;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}
QPushButton {{
    background: #eceff1; border: 1px solid #cfd8dc;
    border-radius: 3px; padding: 3px 10px; color: #263238;
}}
QPushButton:hover {{ background: #dfe6e9; }}
QPushButton#run {{
    background: {BRAND}; color: #ffffff; border: none;
    border-radius: 4px; padding: 8px; font-weight: bold; font-size: 13px;
}}
QPushButton#run:hover {{ background: {BRAND_DARK}; }}
QPushButton#run:disabled {{ background: #b0bec5; color: #eceff1; }}
QPushButton#guide {{ background: #ffffff; color: {BRAND_DARK};
                     border: none; font-weight: bold; }}
QProgressBar {{
    border: 1px solid #cfd8dc; border-radius: 3px;
    text-align: center; height: 17px; background: #f5f7f8;
}}
QProgressBar::chunk {{ background: {BRAND}; border-radius: 2px; }}
QTreeWidget, QTextEdit, QLineEdit, QComboBox, QDoubleSpinBox {{
    border: 1px solid #cfd8dc; border-radius: 3px;
    background: #ffffff; color: #1a1a1a;
}}
QTreeWidget::item {{ padding: 1px; }}
QHeaderView::section {{
    background: #eceff1; color: #37474f;
    border: none; border-right: 1px solid #cfd8dc; padding: 3px;
}}
"""


class ChangeDescriberDialog(QDialog):
    """Main window of the plugin."""

    SETTINGS = "change_describer"

    def __init__(self, iface, plugin_dir: str, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.plugin_dir = plugin_dir
        self.records = []

        self.setWindowTitle("Change Describer")
        self.setMinimumSize(640, 720)
        self.setStyleSheet(STYLE)

        self._build_ui()
        self._reload_fields()

    # ── interface ────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 8)
        outer.setSpacing(7)
        outer.addWidget(self._header())

        # 1 — the two versions
        layers_group = QGroupBox("1. The two versions of your layer")
        layers_form = QFormLayout(layers_group)
        layers_form.setContentsMargins(8, 12, 8, 8)
        layers_form.setSpacing(4)

        self.cmb_old = QgsMapLayerComboBox()
        self.cmb_new = QgsMapLayerComboBox()
        for combo in (self.cmb_old, self.cmb_new):
            combo.setFilters(QgsMapLayerProxyModel.Filter.VectorLayer)
            combo.layerChanged.connect(self._reload_fields)

        layers_form.addRow("Previous version (before):", self.cmb_old)
        layers_form.addRow("Current version (after):", self.cmb_new)

        self.lbl_layers_hint = QLabel(
            "Load both versions of the same dataset into the project "
            "first — for example last year's export and today's working "
            "copy. They must share the field used for matching.")
        self.lbl_layers_hint.setObjectName("hint")
        self.lbl_layers_hint.setWordWrap(True)
        layers_form.addRow(self.lbl_layers_hint)
        outer.addWidget(layers_group)

        # 2 — matching
        match_group = QGroupBox("2. How features are matched")
        match_form = QFormLayout(match_group)
        match_form.setContentsMargins(8, 12, 8, 8)
        match_form.setSpacing(4)

        self.cmb_key = QComboBox()
        self.cmb_key.currentIndexChanged.connect(self._check_key_field)
        match_form.addRow("Matching field (unique ID):", self.cmb_key)

        self.chk_key_case = QCheckBox(
            "Ignore letter case when matching (A1 = a1)")
        match_form.addRow(self.chk_key_case)
        self.chk_key_case.toggled.connect(self._check_key_field)

        self.lbl_key_status = QLabel("")
        self.lbl_key_status.setObjectName("hint")
        self.lbl_key_status.setWordWrap(True)
        match_form.addRow(self.lbl_key_status)
        outer.addWidget(match_group)

        # 3 — fields
        fields_group = QGroupBox("3. Fields to check")
        fields_layout = QVBoxLayout(fields_group)
        fields_layout.setContentsMargins(8, 12, 8, 8)
        fields_layout.setSpacing(4)

        self.tree_fields = QTreeWidget()
        self.tree_fields.setHeaderLabels(
            ["Field", "Type", "Multi-value (A, B, C)"])
        self.tree_fields.setRootIsDecorated(False)
        self.tree_fields.setMinimumHeight(150)
        header = self.tree_fields.header()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        fields_layout.addWidget(self.tree_fields)

        buttons_row = QHBoxLayout()
        buttons_row.setSpacing(4)
        btn_all = QPushButton("Select all")
        btn_all.clicked.connect(
            lambda: self._set_all_fields(Qt.CheckState.Checked))
        btn_none = QPushButton("Clear all")
        btn_none.clicked.connect(
            lambda: self._set_all_fields(Qt.CheckState.Unchecked))
        buttons_row.addWidget(btn_all)
        buttons_row.addWidget(btn_none)
        buttons_row.addStretch(1)
        fields_layout.addLayout(buttons_row)

        self.lbl_fields_hint = QLabel(
            "Only fields present in both layers are listed. Tick "
            "'Multi-value' for fields that hold a list of codes "
            "separated by a character — those are compared as sets, so "
            "reordering them is not reported as a change.")
        self.lbl_fields_hint.setObjectName("hint")
        self.lbl_fields_hint.setWordWrap(True)
        fields_layout.addWidget(self.lbl_fields_hint)
        outer.addWidget(fields_group)

        # 4 — comparison options
        options_group = QGroupBox("4. Comparison options")
        options_form = QFormLayout(options_group)
        options_form.setContentsMargins(8, 12, 8, 8)
        options_form.setSpacing(4)

        self.chk_geometry = QCheckBox(
            "Compare geometry (shape, position, size)")
        self.chk_geometry.setChecked(True)
        options_form.addRow(self.chk_geometry)

        self.chk_value_case = QCheckBox(
            "Ignore letter case in text values")
        options_form.addRow(self.chk_value_case)

        self.spin_tolerance = QDoubleSpinBox()
        self.spin_tolerance.setRange(0.0, 1_000_000.0)
        self.spin_tolerance.setDecimals(6)
        self.spin_tolerance.setSingleStep(0.01)
        self.spin_tolerance.setToolTip(
            "Numbers closer than this are treated as equal. Useful when "
            "one version has been through a format that rounds values.")
        options_form.addRow("Numeric tolerance:", self.spin_tolerance)

        self.txt_separator = QLineEdit(",")
        self.txt_separator.setMaxLength(3)
        self.txt_separator.setFixedWidth(50)
        options_form.addRow("Multi-value separator:", self.txt_separator)
        outer.addWidget(options_group)

        # 5 — results
        results_group = QGroupBox("5. What you get")
        results_layout = QVBoxLayout(results_group)
        results_layout.setContentsMargins(8, 12, 8, 8)
        results_layout.setSpacing(4)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel("Report table name:"))
        self.txt_table_name = QLineEdit("Change_report")
        name_row.addWidget(self.txt_table_name, 1)
        results_layout.addLayout(name_row)

        self.chk_change_layer = QCheckBox(
            "Add a map layer with only the changed features "
            "(colour-coded: added / deleted / modified)")
        self.chk_change_layer.setChecked(True)
        results_layout.addWidget(self.chk_change_layer)

        csv_row = QHBoxLayout()
        self.chk_csv = QCheckBox("Save CSV:")
        self.txt_csv = QLineEdit()
        self.txt_csv.setPlaceholderText("choose a file...")
        btn_csv = QPushButton("Browse...")
        btn_csv.clicked.connect(self._browse_csv)
        csv_row.addWidget(self.chk_csv)
        csv_row.addWidget(self.txt_csv, 1)
        csv_row.addWidget(btn_csv)
        results_layout.addLayout(csv_row)

        html_row = QHBoxLayout()
        self.chk_html = QCheckBox("Save HTML summary:")
        self.txt_html = QLineEdit()
        self.txt_html.setPlaceholderText("choose a file...")
        btn_html = QPushButton("Browse...")
        btn_html.clicked.connect(self._browse_html)
        html_row.addWidget(self.chk_html)
        html_row.addWidget(self.txt_html, 1)
        html_row.addWidget(btn_html)
        results_layout.addLayout(html_row)
        outer.addWidget(results_group)

        # progress, action, log
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        outer.addWidget(self.progress)

        self.btn_run = QPushButton("DESCRIBE THE CHANGES")
        self.btn_run.setObjectName("run")
        self.btn_run.clicked.connect(self._run)
        outer.addWidget(self.btn_run)

        self.txt_log = QTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setMaximumHeight(96)
        self.txt_log.setPlaceholderText(
            "Progress and results will appear here.")
        outer.addWidget(self.txt_log)

        signature = QLabel(
            '<a href="mailto:gorniakgrzegorz@gmail.com" '
            'style="color:#000000; text-decoration:none;">'
            '© Grzegorz Górniak</a>')
        signature.setObjectName("signature")
        signature.setOpenExternalLinks(True)
        signature.setCursor(Qt.CursorShape.PointingHandCursor)
        signature.setToolTip("Questions or ideas? Drop me a line.")
        outer.addWidget(signature, 0, Qt.AlignmentFlag.AlignRight)

    def _header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("header")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(10, 7, 10, 7)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        title = QLabel("Change Describer")
        title.setObjectName("title")
        subtitle = QLabel(
            "Compare two versions of a layer — get the differences "
            "written out in plain English")
        subtitle.setObjectName("subtitle")
        subtitle.setWordWrap(True)
        titles.addWidget(title)
        titles.addWidget(subtitle)

        btn_guide = QPushButton("How it works")
        btn_guide.setObjectName("guide")
        btn_guide.clicked.connect(self._show_guide)

        layout.addLayout(titles, 1)
        layout.addWidget(btn_guide, 0, Qt.AlignmentFlag.AlignTop)
        return header

    # ── reacting to the chosen layers ────────────────────────────────

    def _layers(self):
        old = self.cmb_old.currentLayer()
        new = self.cmb_new.currentLayer()
        old = old if isinstance(old, QgsVectorLayer) else None
        new = new if isinstance(new, QgsVectorLayer) else None
        return old, new

    def _reload_fields(self) -> None:
        old, new = self._layers()
        names = common_fields(old, new)

        previous_key = self.cmb_key.currentText()
        self.cmb_key.blockSignals(True)
        self.cmb_key.clear()
        self.cmb_key.addItems(names)
        if previous_key in names:
            self.cmb_key.setCurrentIndex(names.index(previous_key))
        self.cmb_key.blockSignals(False)

        self.tree_fields.clear()
        types = {}
        if new is not None:
            types = {f.name(): f.typeName() for f in new.fields()}

        for name in names:
            item = QTreeWidgetItem(self.tree_fields)
            item.setText(0, name)
            item.setText(1, types.get(name, ""))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked)
            item.setCheckState(2, Qt.CheckState.Unchecked)

        if old is not None and new is not None and old.id() == new.id():
            self._set_status(
                "Both boxes point at the same layer — pick the previous "
                "version in the first box and the current one in the "
                "second.", ok=False)
        elif not names:
            self._set_status(
                "These two layers have no field in common, so features "
                "cannot be matched. Load two versions of the same "
                "dataset.", ok=False)
        else:
            self._check_key_field()

        self._update_run_button()

    def _check_key_field(self) -> None:
        """Tell the user right away whether the matching field works."""
        old, new = self._layers()
        key = self.cmb_key.currentText()
        if old is None or new is None or not key:
            self._set_status("")
            self._update_run_button()
            return
        if old.id() == new.id():
            self._update_run_button()
            return

        from ..core.comparer import build_key
        case_sensitive = not self.chk_key_case.isChecked()
        problems = []

        for layer in (old, new):
            seen, duplicates, missing = set(), set(), 0
            for feature in layer.getFeatures():
                value = build_key(feature[key], case_sensitive)
                if value is None:
                    missing += 1
                elif value in seen:
                    duplicates.add(value)
                else:
                    seen.add(value)
            if duplicates:
                sample = ", ".join(sorted(duplicates)[:3])
                problems.append(
                    f"'{layer.name()}' repeats {len(duplicates)} value(s) "
                    f"in '{key}' (e.g. {sample})")
            if missing:
                problems.append(
                    f"'{layer.name()}' has {missing} feature(s) with no "
                    f"value in '{key}'")

        if problems:
            self._set_status(
                "This field cannot identify features on its own: "
                + "; ".join(problems)
                + ". Pick a different field or fix the values.", ok=False)
        else:
            self._set_status(
                f"'{key}' identifies every feature uniquely in both "
                f"layers — good to go.", ok=True)
        self._update_run_button()

    def _set_status(self, text: str, ok: bool = True) -> None:
        self.lbl_key_status.setText(text)
        self.lbl_key_status.setObjectName(
            "status_ok" if ok else "status_warn")
        self.lbl_key_status.setStyleSheet(
            f"color: {'#2e9e4f' if ok else '#c0392b'}; font-size: 11px;")
        self._key_field_ok = ok if text else False

    def _update_run_button(self) -> None:
        old, new = self._layers()
        ready = (old is not None and new is not None
                 and old.id() != new.id()
                 and bool(self.cmb_key.currentText())
                 and getattr(self, "_key_field_ok", False))
        self.btn_run.setEnabled(ready)

    def _set_all_fields(self, state: Qt.CheckState) -> None:
        for index in range(self.tree_fields.topLevelItemCount()):
            self.tree_fields.topLevelItem(index).setCheckState(0, state)

    def _selected_fields(self):
        chosen, multi = [], []
        key = self.cmb_key.currentText()
        for index in range(self.tree_fields.topLevelItemCount()):
            item = self.tree_fields.topLevelItem(index)
            name = item.text(0)
            if name == key:
                continue
            if item.checkState(0) == Qt.CheckState.Checked:
                chosen.append(name)
                if item.checkState(2) == Qt.CheckState.Checked:
                    multi.append(name)
        return chosen, multi

    # ── file pickers ─────────────────────────────────────────────────

    def _last_dir(self) -> str:
        value = QSettings().value(f"{self.SETTINGS}/last_dir", "")
        return value if isinstance(value, str) and os.path.isdir(value) \
            else os.path.expanduser("~")

    def _remember_dir(self, path: str) -> None:
        folder = os.path.dirname(path)
        if folder and os.path.isdir(folder):
            QSettings().setValue(f"{self.SETTINGS}/last_dir", folder)

    def _browse_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the report as CSV", self._last_dir(),
            "Comma separated values (*.csv)")
        if path:
            if not path.lower().endswith(".csv"):
                path += ".csv"
            self.txt_csv.setText(path)
            self.chk_csv.setChecked(True)
            self._remember_dir(path)

    def _browse_html(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save the summary as HTML", self._last_dir(),
            "Web page (*.html)")
        if path:
            if not path.lower().endswith((".html", ".htm")):
                path += ".html"
            self.txt_html.setText(path)
            self.chk_html.setChecked(True)
            self._remember_dir(path)

    # ── the guide ────────────────────────────────────────────────────

    def _show_guide(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("How Change Describer works")
        dialog.resize(600, 560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(12, 12, 12, 12)

        browser = QTextBrowser(dialog)
        browser.setOpenExternalLinks(True)
        browser.setHtml(GUIDE_HTML)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(browser, 1)
        layout.addWidget(buttons)
        dialog.exec()

    # ── running the comparison ───────────────────────────────────────

    def _log(self, message: str) -> None:
        self.txt_log.append(message)
        QApplication.processEvents()

    def _run(self) -> None:
        old, new = self._layers()
        key = self.cmb_key.currentText()
        fields, multi = self._selected_fields()

        if not fields and not self.chk_geometry.isChecked():
            QMessageBox.warning(
                self, "Nothing to compare",
                "Tick at least one field, or switch on geometry "
                "comparison — otherwise there is nothing to look at.")
            return

        table_name = self.txt_table_name.text().strip() or "Change_report"

        self.txt_log.clear()
        self.progress.setVisible(True)
        self.progress.setValue(0)
        self.btn_run.setEnabled(False)
        QApplication.processEvents()

        def progress(percent: int, message: str) -> None:
            self.progress.setValue(percent)
            self.progress.setFormat(message)
            QApplication.processEvents()

        try:
            comparer = LayerComparer(
                old_layer=old,
                new_layer=new,
                key_field=key,
                compare_fields=fields,
                multi_value_fields=multi,
                separator=self.txt_separator.text() or ",",
                compare_geometry=self.chk_geometry.isChecked(),
                case_sensitive_values=not self.chk_value_case.isChecked(),
                case_sensitive_keys=not self.chk_key_case.isChecked(),
                numeric_tolerance=self.spin_tolerance.value(),
            )
            self.records = comparer.run(progress)

            for warning in comparer.warnings:
                self._log(f"Note: {warning}")

            stats = summarise(self.records)
            project = QgsProject.instance()

            table = build_report_table(self.records, table_name, key)
            project.addMapLayer(table)
            self._log(f"Report table '{table_name}' added "
                      f"({stats['total']} row(s)).")

            if self.chk_change_layer.isChecked() and new.isSpatial():
                progress(94, "Building the change layer...")
                change_layer = build_change_layer(
                    self.records, old, new, f"{table_name}_features")
                if change_layer is not None:
                    project.addMapLayer(change_layer)
                    self._log(f"Map layer '{table_name}_features' added "
                              f"({change_layer.featureCount()} feature(s)).")

            if self.chk_csv.isChecked() and self.txt_csv.text().strip():
                progress(96, "Writing the CSV file...")
                path = export_csv(self.records,
                                  self.txt_csv.text().strip(), key)
                self._log(f"CSV saved: {path}")

            if self.chk_html.isChecked() and self.txt_html.text().strip():
                progress(98, "Writing the HTML summary...")
                content = build_html_summary(
                    self.records, old.name(), new.name(), key, fields)
                path = save_html_summary(
                    content, self.txt_html.text().strip())
                self._log(f"HTML summary saved: {path}")
                with suppress(Exception):
                    QDesktopServices.openUrl(QUrl.fromLocalFile(path))

            progress(100, "Done")
            self.progress.setVisible(False)

            self._log(
                f"Summary: {stats['added']} added, "
                f"{stats['deleted']} deleted, {stats['modified']} modified, "
                f"{stats['geometry_edits']} geometry edit(s).")
            if stats["per_field"]:
                top = ", ".join(f"{name} ({count})" for name, count
                                in list(stats["per_field"].items())[:5])
                self._log(f"Most edited fields: {top}.")

            self.iface.messageBar().pushMessage(
                "Change Describer",
                f"{stats['total']} change(s) described "
                f"({stats['added']} added, {stats['deleted']} deleted, "
                f"{stats['modified']} modified).",
                Qgis.MessageLevel.Success, 7)

        except Exception as exc:
            self.progress.setVisible(False)
            self._log(f"Stopped: {exc}")
            QMessageBox.critical(
                self, "The comparison could not be completed", str(exc))
        finally:
            self.btn_run.setEnabled(True)


GUIDE_HTML = """
<h2>What this plugin does</h2>
<p>Change Describer compares <b>two versions of the same layer</b> and
writes down what is different — in sentences a colleague can read,
not as a raw data dump. It works with any vector layer: parcels,
pipelines, survey points, land use, assets, addresses, habitats.</p>

<h3>1. You need two layers, not one</h3>
<p>This is the part people miss. The plugin cannot know what a layer
looked like last month, so <b>you have to load both versions into the
project yourself</b>:</p>
<ul>
  <li>the <b>previous version</b> — last year's export, the approved
  document, the copy from before the edits;</li>
  <li>the <b>current version</b> — today's working copy, the new
  submission, the file you have just edited.</li>
</ul>
<p>Any format works and the two may differ (a GeoPackage against a
shapefile is fine), as long as both are loaded in QGIS.
A practical habit is to keep a copy before you start editing:
right-click the layer &rarr; <i>Export</i> &rarr; <i>Save features
as…</i>, and name it something like <code>parcels_2025_baseline</code>.</p>

<h3>2. Features are matched by a field, not by position</h3>
<p>Feature order and internal IDs change whenever a file is re-saved,
so the plugin pairs features by the value of a field you choose — a
parcel number, an asset ID, a designation code.</p>
<p>That field has to be <b>unique in both layers and filled in
everywhere</b>. The plugin checks this the moment you pick it and says
so straight away, naming the offending values if there are any. Without
a reliable ID, "what changed" has no answer: there is no way to tell an
edited feature from a deleted one plus a new one.</p>

<h3>3. Choose what counts as a change</h3>
<p>Only fields that exist in <b>both</b> layers are listed. Tick the
ones that matter — leaving out fields such as <code>last_edited</code>
or <code>gml_id</code> keeps the report free of noise.</p>
<ul>
  <li><b>Multi-value</b> — tick this for fields that hold a list of
  codes, e.g. <code>"RES, COM, IND"</code>. They are compared as sets,
  so a reordering is not reported, while an added or removed code is.</li>
  <li><b>Numeric tolerance</b> — numbers closer than this count as
  equal. Handy when one version passed through a format that rounds.</li>
  <li><b>Geometry</b> — described in the terms that fit the layer:
  area for polygons, length for lines, distance moved for points.</li>
</ul>

<h3>4. What you get</h3>
<ul>
  <li><b>Report table</b> — one row per change, with a ready-made
  sentence: <i>"'height' changed from 12 to 15; geometry edited (area
  1200.00 m2 -&gt; 1350.00 m2, +150.00 m2)"</i>.</li>
  <li><b>Change layer</b> — the changed features on the map, coloured
  by type: green added, red deleted, cyan modified. Deleted features
  keep their old geometry so you can still see what disappeared.</li>
  <li><b>CSV</b> — for a spreadsheet or an email attachment.</li>
  <li><b>HTML summary</b> — counts, the most edited fields and
  examples, ready to print or attach.</li>
</ul>

<h3>Typical uses</h3>
<ul>
  <li>documenting what changed between two revisions of a plan or a
  permit drawing;</li>
  <li>quality control after a bulk edit or a data migration;</li>
  <li>checking what a contractor actually delivered against the
  previous delivery;</li>
  <li>writing a change log for a dataset you publish regularly.</li>
</ul>
"""
