#!/usr/bin/env bash
# MixSim Phase 5.3: Linux AppImage / Tarball Package Builder
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${BUILD_DIR:-$ROOT/build}"
DIST_DIR="${DIST_DIR:-$ROOT/build/dist}"
APPDIR="$DIST_DIR/MixSim.AppDir"
VERSION="${VERSION:-1.0.0}"

cmake -S "$ROOT" -B "$BUILD_DIR" -DCMAKE_BUILD_TYPE=Release
cmake --build "$BUILD_DIR" --target mixsim-cli mixsim

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr"
cmake --install "$BUILD_DIR" --prefix "$APPDIR/usr"

# Copy libngspice and XSPICE codemodels if present on host.
NGSPICE_LIB="$(ldd "$APPDIR/usr/bin/mixsim-cli" | awk '/libngspice/ {print $3; exit}')"
if [[ -n "${NGSPICE_LIB:-}" && -f "$NGSPICE_LIB" ]]; then
    mkdir -p "$APPDIR/usr/lib"
    cp -L "$NGSPICE_LIB" "$APPDIR/usr/lib/"
fi
for sp in /usr/share/ngspice/scripts /usr/local/share/ngspice/scripts; do
    if [[ -d "$sp" ]]; then
        mkdir -p "$APPDIR/usr/share/ngspice"
        cp -r "$sp" "$APPDIR/usr/share/ngspice/"
        break
    fi
done

cat > "$APPDIR/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "$0")")"
export PATH="$HERE/usr/bin:$PATH"
export LD_LIBRARY_PATH="$HERE/usr/lib:${LD_LIBRARY_PATH:-}"
if [[ -d "$HERE/usr/share/ngspice/scripts" ]]; then
    export SPICE_SCRIPTS="$HERE/usr/share/ngspice/scripts"
fi
exec python3 "$HERE/usr/gui/schematic_editor.py" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/mixsim.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=MixSim
Comment=Mixed-Signal Analog/Digital Circuit Simulator
Exec=AppRun
Icon=mixsim
Categories=Science;Electronics;Engineering;
EOF

# Minimal placeholder SVG icon required by appimagetool.
cat > "$APPDIR/mixsim.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <rect width="128" height="128" rx="18" fill="#12151a"/>
  <path d="M16 64h24l10-28 14 56 12-36 10 8h26" fill="none" stroke="#4cc9f0" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
EOF

if command -v appimagetool >/dev/null 2>&1; then
    appimagetool "$APPDIR" "$DIST_DIR/MixSim-${VERSION}-x86_64.AppImage"
    echo "Built AppImage: $DIST_DIR/MixSim-${VERSION}-x86_64.AppImage"
else
    TAR_OUT="$DIST_DIR/MixSim-${VERSION}-linux-x86_64.tar.gz"
    tar -C "$DIST_DIR" -czf "$TAR_OUT" MixSim.AppDir
    echo "appimagetool not found; created tarball: $TAR_OUT"
fi
