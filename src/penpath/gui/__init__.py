"""penpath's desktop app (#237): a PySide6 window on top of :mod:`penpath.core.session`.

Needs the ``gui`` extra (``pip install 'penpath[gui]'``). Everything the app
does with photos, drawings and sessions is a :mod:`penpath.core` call; this
package only shows it. :mod:`penpath.core` never imports Qt, and importing this
package or :mod:`penpath.gui.extra` doesn't either.
"""
