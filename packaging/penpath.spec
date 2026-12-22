# PyInstaller recipe for the standalone app: `pyinstaller packaging/penpath.spec`.
import sys
from pathlib import Path
from sysconfig import get_path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
datas = collect_data_files("penpath") + copy_metadata("penpath", recursive=True)
for package in ("PySide6", "shiboken6", "onnxruntime"):  # the `gui` and `ml` extras
    datas += copy_metadata(package)
datas += collect_data_files("onnxruntime", includes=["LICENSE", "ThirdPartyNotices.txt"])
datas += [
    (str(ROOT / "LICENSE"), "."),
    (str(Path(SPECPATH) / "THIRD_PARTY.md"), "."),
    (str(Path(SPECPATH) / "LGPL-3.0.txt"), "."),
]
binaries, hidden = [], collect_submodules("penpath")
for package in ("vpype", "vpype_cli"):
    more_datas, more_binaries, more_hidden = collect_all(package)
    datas += more_datas
    binaries += more_binaries
    hidden += more_hidden
datas += copy_metadata("vpype", recursive=True)  # vpype looks its libraries up
# Libraries compiled with mypyc (tomli) load a helper module with a hashed name that
# PyInstaller doesn't see.
hidden += sorted({f.name.split(".")[0] for f in Path(get_path("platlib")).glob("*__mypyc.*")})



def icon():
    """Draw the window icon as a PNG; PyInstaller makes the .ico or .icns from it."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    image = QImage(1024, 1024, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    QSvgRenderer(str(ROOT / "src/penpath/gui/assets/icons/penpath.svg")).render(painter)
    painter.end()
    target = Path(workpath) / "penpath.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    assert image.save(str(target))
    return str(target)


ICON = icon()
analysis = Analysis(
    [str(Path(SPECPATH) / "app.py")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore"],
)
pyz = PYZ(analysis.pure)


def program(name, console):
    return EXE(pyz, analysis.scripts, [], exclude_binaries=True, name=name, console=console, icon=ICON, upx=False)


programs = [program("penpath", console=False)]
if sys.platform == "win32":  # a windowed program has no text output there
    programs.append(program("penpath-cli", console=True))
folder = COLLECT(*programs, analysis.binaries, analysis.datas, name="penpath", upx=False)
if sys.platform == "darwin":
    app = BUNDLE(folder, name="penpath.app", icon=ICON, bundle_identifier="io.github.sermelo.penpath")
