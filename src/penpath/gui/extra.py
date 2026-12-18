"""What to say when the ``gui`` extra is missing (imports no Qt)."""

GUI_EXTRA_HINT = "The GUI needs PySide6: pip install 'penpath[gui]'"
"""Message for someone who runs the GUI without the extra."""

__all__ = ["GUI_EXTRA_HINT"]
