"""Shared MixSim Preferences storage and Preferences Dialog."""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


@dataclass
class MixSimPreferences:
    # Schematic Editor
    wire_width: float = 1.2
    junction_radius: float = 2.2
    show_labels: bool = True
    show_pin_numbers: bool = True
    show_grid: bool = True
    cross_fade_wires: bool = True
    avoid_components_on_route: bool = True
    auto_junction_snap: bool = True
    paste_offset: int = 20

    # Waveform Viewer
    snap_to_edges: bool = True
    show_marker_labels: bool = True
    default_bus_radix: str = "hex"
    group_labeled_first: bool = True
    default_ac_mode: str = "mag_db"


_SETTINGS_ORG = "MixSim"
_SETTINGS_APP = "Preferences"


def load_preferences() -> MixSimPreferences:
    qs = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
    prefs = MixSimPreferences()
    for f in fields(prefs):
        default = getattr(prefs, f.name)
        raw = qs.value(f.name, default)
        try:
            if isinstance(default, bool):
                if isinstance(raw, str):
                    val: Any = raw.strip().lower() in ("1", "true", "yes", "on")
                else:
                    val = bool(raw)
            elif isinstance(default, int):
                val = int(raw)
            elif isinstance(default, float):
                val = float(raw)
            else:
                val = str(raw)
        except Exception:
            val = default
        setattr(prefs, f.name, val)
    return prefs


def save_preferences(prefs: MixSimPreferences) -> None:
    qs = QSettings(_SETTINGS_ORG, _SETTINGS_APP)
    for f in fields(prefs):
        qs.setValue(f.name, getattr(prefs, f.name))
    qs.sync()


class PreferencesDialog(QDialog):
    """Tabbed Preferences dialog for Schematic Editor and Waveform Viewer."""

    def __init__(self, parent: QWidget | None = None, on_apply=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.resize(440, 390)
        self._on_apply = on_apply
        self.prefs = load_preferences()

        root = QVBoxLayout(self)
        tabs = QTabWidget()

        # --- Schematic Tab ---
        sch_tab = QWidget()
        sf = QFormLayout(sch_tab)
        sf.setSpacing(10)

        self.wire_width_spin = QDoubleSpinBox()
        self.wire_width_spin.setRange(0.5, 4.0)
        self.wire_width_spin.setSingleStep(0.1)
        self.wire_width_spin.setSuffix(" px")

        self.junc_radius_spin = QDoubleSpinBox()
        self.junc_radius_spin.setRange(1.0, 6.0)
        self.junc_radius_spin.setSingleStep(0.2)
        self.junc_radius_spin.setSuffix(" px")

        self.paste_offset_spin = QSpinBox()
        self.paste_offset_spin.setRange(10, 100)
        self.paste_offset_spin.setSingleStep(10)
        self.paste_offset_spin.setSuffix(" px")

        self.show_labels_chk = QCheckBox("Show component and net labels")
        self.show_pin_nums_chk = QCheckBox("Show pin order numbers on new symbols")
        self.show_grid_chk = QCheckBox("Show background grid")
        self.cross_fade_chk = QCheckBox("Fade crossing wire segments at crossovers")
        self.avoid_comps_chk = QCheckBox("Route wires around component bodies")
        self.auto_junc_chk = QCheckBox("Enable pin-to-pin / pin-to-wire junction snapping")

        sf.addRow("Wire width:", self.wire_width_spin)
        sf.addRow("Junction dot radius:", self.junc_radius_spin)
        sf.addRow("Paste offset:", self.paste_offset_spin)
        sf.addRow("", self.show_labels_chk)
        sf.addRow("", self.show_pin_nums_chk)
        sf.addRow("", self.show_grid_chk)
        sf.addRow("", self.cross_fade_chk)
        sf.addRow("", self.avoid_comps_chk)
        sf.addRow("", self.auto_junc_chk)
        tabs.addTab(sch_tab, "Schematic")

        # --- Waveform Tab ---
        wf_tab = QWidget()
        wf = QFormLayout(wf_tab)
        wf.setSpacing(10)

        self.bus_radix_combo = QComboBox()
        self.bus_radix_combo.addItems(["hex", "dec", "signed", "bin", "ascii", "analog_step", "analog_linear"])

        self.ac_mode_combo = QComboBox()
        for label, key in (("Magnitude (dB)", "mag_db"), ("Phase (°)", "phase"), ("Real", "real")):
            self.ac_mode_combo.addItem(label, key)

        self.snap_edges_chk = QCheckBox("Snap point markers to nearby digital edges")
        self.marker_labels_chk = QCheckBox("Show labels/readouts on point & line markers")
        self.labeled_first_chk = QCheckBox("Show user-labeled signals first (others under 'Others')")

        wf.addRow("Default bus format:", self.bus_radix_combo)
        wf.addRow("Default AC plot mode:", self.ac_mode_combo)
        wf.addRow("", self.snap_edges_chk)
        wf.addRow("", self.marker_labels_chk)
        wf.addRow("", self.labeled_first_chk)
        tabs.addTab(wf_tab, "Waveform")

        root.addWidget(tabs, stretch=1)

        btn_row = QHBoxLayout()
        reset_btn = QPushButton("Reset Defaults")
        reset_btn.clicked.connect(self._reset_defaults)
        btn_row.addWidget(reset_btn)
        btn_row.addStretch(1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_ok)
        buttons.rejected.connect(self.reject)
        apply_btn = buttons.button(QDialogButtonBox.StandardButton.Apply)
        if apply_btn is not None:
            apply_btn.clicked.connect(self._apply_only)
        btn_row.addWidget(buttons)
        root.addLayout(btn_row)

        self._load_into_ui(self.prefs)

    def _load_into_ui(self, prefs: MixSimPreferences) -> None:
        self.wire_width_spin.setValue(prefs.wire_width)
        self.junc_radius_spin.setValue(prefs.junction_radius)
        self.paste_offset_spin.setValue(prefs.paste_offset)
        self.show_labels_chk.setChecked(prefs.show_labels)
        self.show_pin_nums_chk.setChecked(prefs.show_pin_numbers)
        self.show_grid_chk.setChecked(prefs.show_grid)
        self.cross_fade_chk.setChecked(prefs.cross_fade_wires)
        self.avoid_comps_chk.setChecked(prefs.avoid_components_on_route)
        self.auto_junc_chk.setChecked(prefs.auto_junction_snap)

        idx = self.bus_radix_combo.findText(prefs.default_bus_radix)
        if idx >= 0:
            self.bus_radix_combo.setCurrentIndex(idx)
        aidx = self.ac_mode_combo.findData(prefs.default_ac_mode)
        if aidx >= 0:
            self.ac_mode_combo.setCurrentIndex(aidx)
        self.snap_edges_chk.setChecked(prefs.snap_to_edges)
        self.marker_labels_chk.setChecked(prefs.show_marker_labels)
        self.labeled_first_chk.setChecked(prefs.group_labeled_first)

    def _collect(self) -> MixSimPreferences:
        return MixSimPreferences(
            wire_width=round(self.wire_width_spin.value(), 2),
            junction_radius=round(self.junc_radius_spin.value(), 2),
            paste_offset=self.paste_offset_spin.value(),
            show_labels=self.show_labels_chk.isChecked(),
            show_pin_numbers=self.show_pin_nums_chk.isChecked(),
            show_grid=self.show_grid_chk.isChecked(),
            cross_fade_wires=self.cross_fade_chk.isChecked(),
            avoid_components_on_route=self.avoid_comps_chk.isChecked(),
            auto_junction_snap=self.auto_junc_chk.isChecked(),
            snap_to_edges=self.snap_edges_chk.isChecked(),
            show_marker_labels=self.marker_labels_chk.isChecked(),
            default_bus_radix=self.bus_radix_combo.currentText(),
            group_labeled_first=self.labeled_first_chk.isChecked(),
            default_ac_mode=str(self.ac_mode_combo.currentData() or "mag_db"),
        )

    def _reset_defaults(self) -> None:
        self._load_into_ui(MixSimPreferences())

    def _apply_only(self) -> None:
        self.prefs = self._collect()
        save_preferences(self.prefs)
        if self._on_apply is not None:
            self._on_apply(self.prefs)

    def _on_ok(self) -> None:
        self._apply_only()
        self.accept()
