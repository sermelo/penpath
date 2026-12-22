#!/usr/bin/env bash
# Pack dist/penpath (made by PyInstaller) into an AppImage: packaging/appimage.sh VERSION
set -euo pipefail
version="$1"
cd "$(dirname "$0")/.."
tool_url=https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
tool_sha256=ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0
dir=build/penpath.AppDir
rm -rf "$dir"
mkdir -p "$dir/usr/lib"
cp -a dist/penpath "$dir/usr/lib/penpath"
cp src/penpath/gui/assets/icons/penpath.svg "$dir/penpath.svg"
cat > "$dir/penpath.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=penpath
Comment=Turn photos into pen plotter drawings
Exec=penpath
Icon=penpath
Categories=Graphics;
EOF
cat > "$dir/AppRun" <<'EOF'
#!/bin/sh
exec "$(dirname "$(readlink -f "$0")")/usr/lib/penpath/penpath" "$@"
EOF
chmod +x "$dir/AppRun"
curl -fsSL --retry 3 -o build/appimagetool "$tool_url"
echo "$tool_sha256  build/appimagetool" | sha256sum -c -
chmod +x build/appimagetool
# --appimage-extract-and-run: works without FUSE, which CI machines lack.
ARCH=x86_64 build/appimagetool --appimage-extract-and-run "$dir" \
  "dist/penpath-$version-linux-x86_64.AppImage"
