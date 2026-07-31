"""Adds a single 'Search step.parts...' entry to the Accessories menu.

This is one command, not a toolset, so it doesn't warrant a full Workbench
(which implies switching to a dedicated set of tools). Follows the same
pattern PieMenu uses for the same reason: package.xml's <workbench>
subdirectory is just FreeCAD's hook to run this file at startup - it doesn't
have to register an actual FreeCADGui.Workbench.
"""

import FreeCAD
import FreeCADGui
from PySide import QtCore, QtGui

from . import search_dialog  # noqa: F401 - registers the StepParts_Search command

Log = FreeCAD.Console.PrintLog
Err = FreeCAD.Console.PrintError

mw = FreeCADGui.getMainWindow()


def _make_action():
    action = QtGui.QAction(mw)
    action.setObjectName("StepParts_Search_AccessoriesEntry")
    action.setText("Search step.parts...")
    action.triggered.connect(search_dialog.open_search_dialog)
    return action


def _install_accessories_entry():
    try:
        import AccessoriesMenu
        AccessoriesMenu.addItem("StepParts_Search")
        return
    except ImportError:
        pass

    existing = mw.findChild(QtGui.QAction, "AccessoriesMenu")
    if existing:
        existing.menu().addAction(_make_action())
        return

    menu_action = QtGui.QAction(mw)
    menu_action.setObjectName("AccessoriesMenu")
    menu_action.setIconText("Accessories")
    menu = QtGui.QMenu()
    menu_action.setMenu(menu)
    menu.addAction(_make_action())

    def add_menu():
        mw.menuBar().addAction(menu_action)
        menu_action.setVisible(True)

    add_menu()
    mw.workbenchActivated.connect(add_menu)


def _try_install():
    # Mirrors PieMenu's startup guard: the main window exists earlier than
    # its event loop is actually running, and menu bar edits need the latter.
    if mw.property("eventLoop"):
        _timer.stop()
        try:
            _install_accessories_entry()
            Log("stepParts: added Accessories menu entry\n")
        except Exception as e:
            import traceback

            Err(f"Error installing stepParts Accessories entry: {e}\n")
            Err(traceback.format_exc())


_timer = QtCore.QTimer()
_timer.timeout.connect(_try_install)
_timer.start(500)
