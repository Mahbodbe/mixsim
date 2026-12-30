from pathlib import Path
import subprocess
import sys
import tempfile

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(__file__).resolve().parent.parent
APP_ICON = ROOT / "img" / ("mixsim.ico" if sys.platform == "win32" else "mixsim.png")
_CLI_NAME = "mixsim.exe" if sys.platform == "win32" else "mixsim"
CLI = next(
    (p for p in (ROOT / "bin" / _CLI_NAME, ROOT / "build" / _CLI_NAME) if p.exists()),
    ROOT / "build" / _CLI_NAME,
)
SAMPLE_NETLIST = ROOT / "examples" / "rc_clk.cir"
DEFAULT_VERILOG = """module clk_div(input logic clk, output logic q);
    always_ff @(posedge clk) q <= ~q;
endmodule
"""


class MixSimWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("mixsim — Mixed-Signal Simulator")
        if APP_ICON.exists():
            self.setWindowIcon(QIcon(str(APP_ICON)))
        self.resize(820, 560)

        root = QWidget()
        layout = QVBoxLayout(root)

        self.tabs = QTabWidget()
        self.netlist_edit = QPlainTextEdit()
        self.netlist_edit.setPlainText(
            SAMPLE_NETLIST.read_text(encoding="utf-8") if SAMPLE_NETLIST.exists() else ""
        )
        self.verilog_edit = QPlainTextEdit()
        self.verilog_edit.setPlainText(DEFAULT_VERILOG)
        self.tabs.addTab(self.netlist_edit, "SPICE Netlist")
        self.tabs.addTab(self.verilog_edit, "Verilog Module")
        layout.addWidget(self.tabs, stretch=2)

        btns = QHBoxLayout()
        for label, handler in (
            ("Parse Netlist", self.parse_netlist),
            ("Run ngspice", self.run_ngspice),
            ("Run Verilator", self.run_verilator),
            ("Schematic Editor", self.open_schematic_editor),
            ("Waveform Analyzer", self.open_waveform_analyzer),
        ):
            b = QPushButton(label)
            b.clicked.connect(handler)
            btns.addWidget(b)
        layout.addLayout(btns)

        layout.addWidget(QLabel("Output"))
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        layout.addWidget(self.output, stretch=1)

        self.setCentralWidget(root)

    def _run_cli(self, text: str, suffix: str, args: list[str]) -> None:
        if not CLI.exists():
            self.output.setPlainText(f"CLI binary not found: {CLI}\nBuild with cmake first.")
            return
        with tempfile.NamedTemporaryFile("w", suffix=suffix, delete=False, encoding="utf-8") as f:
            f.write(text)
            tmp_path = Path(f.name)
        try:
            proc = subprocess.run(
                [str(CLI), *args, str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            out = (proc.stdout + proc.stderr).strip()
            self.output.setPlainText(f"[exit {proc.returncode}]\n{out}")
        except Exception as exc:
            self.output.setPlainText(f"Error: {exc}")
        finally:
            tmp_path.unlink(missing_ok=True)

    def parse_netlist(self) -> None:
        self._run_cli(self.netlist_edit.toPlainText(), ".cir", [])

    def run_ngspice(self) -> None:
        self._run_cli(self.netlist_edit.toPlainText(), ".cir", ["--ngspice"])

    def run_verilator(self) -> None:
        self._run_cli(self.verilog_edit.toPlainText(), ".v", ["--verilator"])

    def open_schematic_editor(self) -> None:
        from schematic_editor import SchematicEditorWindow

        self._sch_win = SchematicEditorWindow()
        self._sch_win.show()

    def open_waveform_analyzer(self) -> None:
        from waveform_viewer import WaveformAnalyzerWindow

        self._wf_win = WaveformAnalyzerWindow()
        self._wf_win.show()


if __name__ == "__main__":
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mixsim.app")
    app = QApplication(sys.argv)
    if APP_ICON.exists():
        app.setWindowIcon(QIcon(str(APP_ICON)))
    win = MixSimWindow()
    win.show()
    sys.exit(app.exec())
