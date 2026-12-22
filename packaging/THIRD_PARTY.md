# Libraries inside the penpath app

The penpath app brings its own Python and the libraries penpath uses, each
under its own licence. Their licence files are in the `*.dist-info` folders
next to the program (`_internal/`, or `Contents/` in the macOS app).

**Qt and Qt for Python (PySide6, Shiboken6)** are used under the GNU Lesser
General Public License, version 3 (<https://www.gnu.org/licenses/lgpl-3.0.html>).
They are separate library files in the `PySide6` and `shiboken6` folders, so
you can replace them with your own build of the same version. Their source:
<https://download.qt.io/official_releases/QtForPython/> and
<https://download.qt.io/official_releases/qt/>.

penpath's own source: <https://github.com/sermelo/penpath>.
