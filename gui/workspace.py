"""Lightweight folder-based workspace and project management for MixSim."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

WORKSPACE_FILE = "mixsim_workspace.json"
_INVALID_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def set_window_app_id(
    widget: object,
    app_id: str,
    icon_path: Optional[Path] = None,
    display_name: Optional[str] = None,
) -> bool:
    """Assign a per-window Windows AppUserModelID so taskbar buttons stay separate."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import POINTER, Structure, byref, c_ubyte, c_uint16, c_uint32, c_uint64, c_void_p, c_wchar_p, cast, windll
        from ctypes.wintypes import HWND

        class _GUID(Structure):
            _fields_ = [
                ("Data1", c_uint32),
                ("Data2", c_uint16),
                ("Data3", c_uint16),
                ("Data4", c_ubyte * 8),
            ]

        class _PROPERTYKEY(Structure):
            _fields_ = [("fmtid", _GUID), ("pid", c_uint32)]

        class _PROPVARIANT(Structure):
            _fields_ = [
                ("vt", c_uint16),
                ("wReserved1", c_uint16),
                ("wReserved2", c_uint16),
                ("wReserved3", c_uint16),
                ("pwszVal", c_wchar_p),
                ("_pad", c_uint64),
            ]

        iid_store = _GUID(0x886D8EEB, 0x8CF2, 0x4446, (c_ubyte * 8)(0x8D, 0x02, 0xCD, 0xBA, 0x1D, 0xBD, 0xCF, 0x99))
        fmt_aumid = _GUID(0x9F4C2855, 0x9F79, 0x4B39, (c_ubyte * 8)(0xA8, 0xD0, 0xE1, 0xD4, 0x2D, 0xE1, 0xD5, 0xF3))

        hwnd = int(widget.winId())  # type: ignore[attr-defined]
        store = c_void_p()
        sh_get = windll.shell32.SHGetPropertyStoreForWindow
        sh_get.argtypes = [HWND, c_void_p, POINTER(c_void_p)]
        sh_get.restype = ctypes.c_long
        if sh_get(HWND(hwnd), byref(iid_store), byref(store)) != 0 or not store.value:
            return False

        vtable = cast(store, POINTER(POINTER(c_void_p))).contents
        set_value = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(_PROPERTYKEY), POINTER(_PROPVARIANT))(vtable[6])
        commit = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p)(vtable[7])
        release = ctypes.WINFUNCTYPE(c_uint32, c_void_p)(vtable[2])

        def _put(pid: int, text: str) -> None:
            key = _PROPERTYKEY(fmt_aumid, pid)
            pv = _PROPVARIANT()
            pv.vt = 31  # VT_LPWSTR
            pv.pwszVal = text
            set_value(store, byref(key), byref(pv))

        try:
            _put(5, app_id)  # PKEY_AppUserModel_ID
            if icon_path is not None and icon_path.is_file():
                _put(3, str(icon_path.resolve()))  # PKEY_AppUserModel_RelaunchIconResource
            if display_name:
                _put(4, display_name)  # PKEY_AppUserModel_RelaunchDisplayNameResource
            return commit(store) == 0
        finally:
            release(store)
    except Exception:
        return False


def _safe_stem(name: str, strip_ext: tuple[str, ...] = ()) -> str:
    s = name.strip()
    for ext in strip_ext:
        if s.lower().endswith(ext.lower()):
            s = s[: -len(ext)]
            break
    if not s or s in (".", "..") or _INVALID_NAME_RE.search(s):
        raise ValueError(f"Invalid name: {name!r}")
    return s


def _safe_verilog_id(stem: str) -> str:
    ident = re.sub(r"[^A-Za-z0-9_]", "_", stem)
    if not ident or ident[0].isdigit():
        ident = "mod_" + ident
    return ident


@dataclass
class Workspace:
    root: Path
    name: str
    active_schematic: str = ""
    open_schematics: list[str] = field(default_factory=list)

    @property
    def manifest_path(self) -> Path:
        return self.root / WORKSPACE_FILE

    @property
    def schematics_dir(self) -> Path:
        return self.root / "schematics"

    @property
    def rtl_dir(self) -> Path:
        return self.root / "rtl"

    @property
    def sim_dir(self) -> Path:
        return self.root / "sim"

    def ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.schematics_dir.mkdir(exist_ok=True)
        self.rtl_dir.mkdir(exist_ok=True)
        self.sim_dir.mkdir(exist_ok=True)

    def _is_inside(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.root.resolve())
            return True
        except ValueError:
            return False

    def save(self) -> None:
        self.ensure_dirs()
        data = {
            "version": 1,
            "name": self.name,
            "active_schematic": self.active_schematic,
            "open_schematics": list(self.open_schematics),
        }
        self.manifest_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def list_schematics(self) -> list[Path]:
        if not self.schematics_dir.is_dir():
            return []
        return sorted(
            (p for p in self.schematics_dir.glob("*.json") if p.is_file()),
            key=lambda p: p.name.lower(),
        )

    def list_rtl(self) -> list[Path]:
        if not self.rtl_dir.is_dir():
            return []
        return sorted(
            (p for p in self.rtl_dir.iterdir() if p.is_file() and p.suffix.lower() in (".v", ".sv")),
            key=lambda p: p.name.lower(),
        )

    def list_sim_results(self) -> list[Path]:
        if not self.sim_dir.is_dir():
            return []
        return sorted(
            (
                p for p in self.sim_dir.iterdir()
                if p.is_file() and (
                    p.suffix.lower() in (".bin", ".mxsw")
                    or p.name.lower().endswith(".gtkw.json")
                )
            ),
            key=lambda p: p.name.lower(),
        )

    def active_schematic_path(self) -> Optional[Path]:
        if self.active_schematic:
            p = (self.root / self.active_schematic).resolve()
            if p.is_file() and self._is_inside(p):
                return p
        schs = self.list_schematics()
        return schs[0] if schs else None

    def set_open_schematics(self, paths: list[Path]) -> None:
        rels: list[str] = []
        root_res = self.root.resolve()
        for p in paths:
            if self._is_inside(p):
                rel = p.resolve().relative_to(root_res).as_posix()
                if rel not in rels:
                    rels.append(rel)
        self.open_schematics = rels
        self.save()

    def open_schematic_paths(self) -> list[Path]:
        out: list[Path] = []
        for rel in self.open_schematics:
            p = (self.root / rel).resolve()
            if p.is_file() and self._is_inside(p):
                out.append(p)
        return out

    def set_active_schematic(self, path: Path) -> None:
        if self._is_inside(path):
            rel = path.resolve().relative_to(self.root.resolve()).as_posix()
            self.active_schematic = rel
            if rel not in self.open_schematics:
                self.open_schematics.append(rel)
            self.save()

    def sim_output_for(self, schematic_path: Optional[Path], fallback_title: str = "sim") -> Path:
        self.sim_dir.mkdir(parents=True, exist_ok=True)
        if schematic_path is not None:
            stem = schematic_path.stem
        else:
            stem = re.sub(r"[^A-Za-z0-9_-]+", "_", fallback_title).strip("_") or "sim"
        return self.sim_dir / f"{stem}.bin"

    def create_schematic(self, name: str, json_text: str) -> Path:
        stem = _safe_stem(name, strip_ext=(".json",))
        self.ensure_dirs()
        target = self.schematics_dir / f"{stem}.json"
        if target.exists():
            raise FileExistsError(f"Schematic already exists: {target.name}")
        target.write_text(json_text, encoding="utf-8")
        self.set_active_schematic(target)
        return target

    def create_verilog(self, name: str) -> Path:
        stem = _safe_stem(name, strip_ext=(".v", ".sv"))
        self.ensure_dirs()
        target = self.rtl_dir / f"{stem}.v"
        if target.exists():
            raise FileExistsError(f"Verilog file already exists: {target.name}")
        mod = _safe_verilog_id(stem)
        target.write_text(
            f"module {mod}(\n"
            f"    input logic clk,\n"
            f"    output logic q\n"
            f");\n"
            f"    always_ff @(posedge clk) q <= ~q;\n"
            f"endmodule\n",
            encoding="utf-8",
        )
        return target

    def import_file(self, src: Path) -> Path:
        if not src.is_file():
            raise FileNotFoundError(f"File not found: {src}")
        ext = src.suffix.lower()
        if ext == ".json":
            dst_dir = self.schematics_dir
        elif ext in (".v", ".sv"):
            dst_dir = self.rtl_dir
        else:
            raise ValueError(f"Unsupported project file type: {ext}")
        self.ensure_dirs()
        dst = dst_dir / src.name
        if dst.resolve() == src.resolve():
            return dst
        if dst.exists():
            raise FileExistsError(f"File already exists in workspace: {dst.name}")
        shutil.copy2(src, dst)
        return dst

    def rename_file(self, path: Path, new_name: str) -> Path:
        src = path.resolve()
        if not src.is_file() or not self._is_inside(src):
            raise ValueError("File is not inside the active workspace.")
        ext = src.suffix
        stem = _safe_stem(new_name, strip_ext=(ext,))
        dst = src.with_name(f"{stem}{ext}")
        if dst == src:
            return src
        if dst.exists():
            raise FileExistsError(f"Target already exists: {dst.name}")
        old_rel = src.relative_to(self.root.resolve()).as_posix()
        new_rel = dst.relative_to(self.root.resolve()).as_posix()
        src.rename(dst)
        changed = False
        if self.active_schematic == old_rel:
            self.active_schematic = new_rel
            changed = True
        if old_rel in self.open_schematics:
            self.open_schematics = [new_rel if r == old_rel else r for r in self.open_schematics]
            changed = True
        if changed:
            self.save()
        return dst

    def delete_file(self, path: Path) -> None:
        src = path.resolve()
        if not src.is_file() or not self._is_inside(src):
            raise ValueError("File is not inside the active workspace.")
        if src == self.manifest_path.resolve():
            raise ValueError("Cannot delete workspace manifest.")
        old_rel = src.relative_to(self.root.resolve()).as_posix()
        src.unlink()
        changed = False
        if old_rel in self.open_schematics:
            self.open_schematics = [r for r in self.open_schematics if r != old_rel]
            changed = True
        if self.active_schematic == old_rel:
            remaining = self.list_schematics()
            self.active_schematic = (
                remaining[0].resolve().relative_to(self.root.resolve()).as_posix()
                if remaining else ""
            )
            changed = True
        if changed:
            self.save()

    def portable_path(self, target: Path, base_dir: Path) -> str:
        """Return a POSIX path relative to base_dir when target lives inside this workspace."""
        resolved = target.resolve()
        if self._is_inside(resolved):
            return os.path.relpath(resolved, base_dir.resolve()).replace("\\", "/")
        return resolved.as_posix()


def create_workspace(
    parent_dir: Path,
    name: str,
    initial_schematic_json: str,
    initial_schematic_name: str = "main",
) -> Workspace:
    safe_name = _safe_stem(name)
    root = parent_dir / safe_name
    if (root / WORKSPACE_FILE).exists():
        raise FileExistsError(f"Workspace already exists at: {root}")
    ws = Workspace(root=root, name=safe_name)
    ws.ensure_dirs()
    ws.create_schematic(initial_schematic_name, initial_schematic_json)
    ws.save()
    return ws


def open_workspace(path: Path) -> Workspace:
    p = path.resolve()
    manifest = p if p.is_file() and p.name == WORKSPACE_FILE else p / WORKSPACE_FILE
    if not manifest.is_file():
        raise FileNotFoundError(f"No {WORKSPACE_FILE} found in {p}")
    raw = json.loads(manifest.read_text(encoding="utf-8"))
    ws = Workspace(
        root=manifest.parent,
        name=str(raw.get("name") or manifest.parent.name),
        active_schematic=str(raw.get("active_schematic", "")),
        open_schematics=[str(x) for x in raw.get("open_schematics", [])],
    )
    ws.ensure_dirs()
    return ws


def init_workspace(folder: Path, name: Optional[str] = None) -> Workspace:
    root = folder.resolve()
    if (root / WORKSPACE_FILE).is_file():
        return open_workspace(root)
    ws_name = _safe_stem(name or root.name)
    ws = Workspace(root=root, name=ws_name)
    ws.ensure_dirs()
    schs = ws.list_schematics()
    if schs:
        ws.active_schematic = schs[0].resolve().relative_to(ws.root.resolve()).as_posix()
    ws.save()
    return ws
