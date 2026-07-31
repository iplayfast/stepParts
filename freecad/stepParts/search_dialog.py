"""Search dialog for the step.parts catalog: search, filter, preview, insert.

Dialog + command live in one file, mirroring GearWorkBench's
gearPositioning.py (dialog + command together).
"""

import os
import tempfile

import FreeCAD
import FreeCADGui
import Import
from PySide import QtCore, QtGui

from . import api_client

ICONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")
ALL_FILTER = "All"
THUMBNAIL_BG = QtGui.QColor(128, 128, 128)


class _Worker(QtCore.QThread):
    """Runs a callable in the background and reports the result on the GUI thread."""

    done = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self):
        try:
            result = self._fn(*self._args, **self._kwargs)
        except Exception as exc:  # noqa: BLE001 - surface any failure to the dialog
            self.failed.emit(str(exc))
        else:
            self.done.emit(result)


class _ThumbnailLoader(QtCore.QThread):
    """Sequentially fetches PNG thumbnails for the current page of results."""

    thumbnailReady = QtCore.Signal(int, object)

    def __init__(self, items):
        super().__init__()
        self._items = items

    def run(self):
        for index, item in enumerate(self._items):
            part_id = item.get("id")
            if not part_id:
                continue
            try:
                data = api_client.fetch_thumbnail(part_id)
            except Exception as exc:
                FreeCAD.Console.PrintWarning(f"stepParts: thumbnail fetch failed for {part_id}: {exc}\n")
                continue
            if data:
                self.thumbnailReady.emit(index, data)


class _ResultRow(QtGui.QWidget):
    """One search result: thumbnail + name/category/standard/attributes."""

    def __init__(self, part, parent=None):
        super().__init__(parent)
        self.part = part

        layout = QtGui.QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        self.thumb_label = QtGui.QLabel()
        self.thumb_label.setFixedSize(48, 48)
        self.thumb_label.setAlignment(QtCore.Qt.AlignCenter)
        self.thumb_label.setStyleSheet(f"background-color: {THUMBNAIL_BG.name()}; border: 1px solid palette(mid);")
        layout.addWidget(self.thumb_label)

        text_layout = QtGui.QVBoxLayout()
        name_label = QtGui.QLabel(f"<b>{part.get('name', part.get('id', ''))}</b>")
        text_layout.addWidget(name_label)

        standard = part.get("standard") or {}
        standard_text = standard.get("designation") or ""
        subtitle_bits = [b for b in (part.get("category"), part.get("family"), standard_text) if b]
        subtitle = QtGui.QLabel(" • ".join(subtitle_bits))
        subtitle.setStyleSheet("color: palette(mid);")
        text_layout.addWidget(subtitle)

        attrs = part.get("attributes") or {}
        if attrs:
            attrs_text = ", ".join(f"{k}={v}" for k, v in list(attrs.items())[:4])
            attrs_label = QtGui.QLabel(attrs_text)
            attrs_label.setStyleSheet("color: palette(mid); font-size: 10px;")
            text_layout.addWidget(attrs_label)

        layout.addLayout(text_layout, stretch=1)

    def set_thumbnail(self, data):
        pixmap = QtGui.QPixmap()
        if not pixmap.loadFromData(data):
            return
        scaled = pixmap.scaled(48, 48, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        # Renders often have transparent backgrounds and light/white geometry,
        # which disappears against a light widget background - flatten onto a
        # fixed neutral backdrop so every render stays visible.
        backdrop = QtGui.QPixmap(scaled.size())
        backdrop.fill(THUMBNAIL_BG)
        painter = QtGui.QPainter(backdrop)
        painter.drawPixmap(0, 0, scaled)
        painter.end()
        self.thumb_label.setPixmap(backdrop)


class StepPartsSearchDialog(QtGui.QDialog):
    """Search step.parts, filter results, and insert a STEP file into the document."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Search step.parts")
        self.resize(560, 640)
        self.setAttribute(QtCore.Qt.WA_DeleteOnClose)

        self._page = 1
        self._total_pages = 1
        self._items = []
        self._facets_loaded = False
        self._generation = 0
        self._active_threads = []

        self._search_timer = QtCore.QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(400)
        self._search_timer.timeout.connect(self._run_search)

        self._build_ui()
        self._run_search()

    def _build_ui(self):
        layout = QtGui.QVBoxLayout(self)

        self.search_edit = QtGui.QLineEdit()
        self.search_edit.setPlaceholderText("Search parts (e.g. \"M3 socket screw\")")
        self.search_edit.textChanged.connect(lambda _: self._schedule_search())
        layout.addWidget(self.search_edit)

        filter_layout = QtGui.QHBoxLayout()
        self.category_combo = QtGui.QComboBox()
        self.family_combo = QtGui.QComboBox()
        self.tag_combo = QtGui.QComboBox()
        self.standard_combo = QtGui.QComboBox()
        for label, combo in (
            ("Category", self.category_combo),
            ("Family", self.family_combo),
            ("Tag", self.tag_combo),
            ("Standard", self.standard_combo),
        ):
            combo.addItem(ALL_FILTER)
            combo.currentIndexChanged.connect(self._on_filter_changed)
            box = QtGui.QVBoxLayout()
            box.addWidget(QtGui.QLabel(label))
            box.addWidget(combo)
            filter_layout.addLayout(box)
        layout.addLayout(filter_layout)

        self.results_list = QtGui.QListWidget()
        self.results_list.itemDoubleClicked.connect(self._on_insert)
        layout.addWidget(self.results_list, stretch=1)

        page_layout = QtGui.QHBoxLayout()
        self.prev_button = QtGui.QPushButton("< Prev")
        self.prev_button.clicked.connect(self._on_prev_page)
        self.page_label = QtGui.QLabel("Page 1 of 1")
        self.next_button = QtGui.QPushButton("Next >")
        self.next_button.clicked.connect(self._on_next_page)
        page_layout.addWidget(self.prev_button)
        page_layout.addWidget(self.page_label, stretch=1, alignment=QtCore.Qt.AlignCenter)
        page_layout.addWidget(self.next_button)
        layout.addLayout(page_layout)

        insert_layout = QtGui.QHBoxLayout()
        self.status_label = QtGui.QLabel("")
        insert_layout.addWidget(self.status_label, stretch=1)
        self.insert_button = QtGui.QPushButton("Insert")
        self.insert_button.clicked.connect(self._on_insert)
        insert_layout.addWidget(self.insert_button)
        layout.addLayout(insert_layout)

    def _track_thread(self, thread):
        """Keep a strong reference until the thread finishes, so Qt never
        destroys a QThread that's still running (crashes with 'QThread:
        Destroyed while thread is still running')."""
        self._active_threads.append(thread)
        thread.finished.connect(lambda: self._active_threads.remove(thread))

    # -- filter/search plumbing -------------------------------------------------

    def _schedule_search(self):
        self._page = 1
        self._search_timer.start()

    def _on_filter_changed(self, _index):
        self._page = 1
        self._run_search()

    def _selected_filter(self, combo):
        text = combo.currentText()
        return None if text in ("", ALL_FILTER) else text

    def _on_prev_page(self):
        if self._page > 1:
            self._page -= 1
            self._run_search()

    def _on_next_page(self):
        if self._page < self._total_pages:
            self._page += 1
            self._run_search()

    def _run_search(self):
        self.status_label.setText("Searching...")
        self.insert_button.setEnabled(False)
        self._generation += 1
        generation = self._generation
        query = dict(
            q=self.search_edit.text().strip(),
            category=self._selected_filter(self.category_combo),
            family=self._selected_filter(self.family_combo),
            tag=self._selected_filter(self.tag_combo),
            standard=self._selected_filter(self.standard_combo),
            page=self._page,
        )
        worker = _Worker(api_client.search_parts, **query)
        worker.done.connect(lambda response: self._on_search_done(response, generation))
        worker.failed.connect(lambda message: self._on_search_failed(message, generation))
        self._track_thread(worker)
        worker.start()

    def _on_search_failed(self, message, generation):
        if generation != self._generation:
            return
        self.status_label.setText(f"Search failed: {message}")
        self.results_list.clear()

    def _on_search_done(self, response, generation):
        if generation != self._generation:
            return
        self._items = response.get("items", [])
        self._page = response.get("page", 1)
        self._total_pages = max(1, response.get("totalPages", 1))
        self.page_label.setText(f"Page {self._page} of {self._total_pages}")
        self.prev_button.setEnabled(bool(response.get("hasPreviousPage")))
        self.next_button.setEnabled(bool(response.get("hasNextPage")))

        self.results_list.clear()
        for part in self._items:
            item = QtGui.QListWidgetItem(self.results_list)
            row = _ResultRow(part)
            item.setSizeHint(row.sizeHint())
            self.results_list.addItem(item)
            self.results_list.setItemWidget(item, row)

        total = response.get("total", len(self._items))
        self.status_label.setText(f"{total} result(s)")
        self.insert_button.setEnabled(bool(self._items))

        if not self._facets_loaded:
            self._populate_facets(response.get("facets") or {})
            self._facets_loaded = True

        loader = _ThumbnailLoader(self._items)
        loader.thumbnailReady.connect(lambda index, data: self._on_thumbnail_ready(index, data, generation))
        self._track_thread(loader)
        loader.start()

    def _on_thumbnail_ready(self, index, data, generation):
        if generation != self._generation:
            return  # results/thumbnails from a superseded search
        item = self.results_list.item(index)
        if item is None:
            return
        row = self.results_list.itemWidget(item)
        if row is not None:
            row.set_thumbnail(data)

    def _populate_facets(self, facets):
        def fill(combo, key):
            values = sorted(entry["value"] for entry in (facets.get(key) or []))
            combo.blockSignals(True)
            combo.addItems(values)
            combo.blockSignals(False)

        fill(self.category_combo, "categories")
        fill(self.family_combo, "families")
        fill(self.tag_combo, "tags")
        fill(self.standard_combo, "standards")

    # -- insert -------------------------------------------------------------

    def _current_part(self):
        row = self.results_list.currentRow()
        if row < 0 or row >= len(self._items):
            return None
        return self._items[row]

    def _on_insert(self, *_args):
        part = self._current_part()
        if part is None:
            self.status_label.setText("Select a part first.")
            return
        step_url = part.get("stepUrl")
        if not step_url:
            self.status_label.setText("This part has no STEP file available.")
            return

        self.status_label.setText(f"Downloading {part.get('name', part.get('id'))}...")
        self.insert_button.setEnabled(False)
        worker = _Worker(api_client.fetch_bytes, step_url)
        worker.done.connect(lambda data: self._on_step_downloaded(part, data))
        worker.failed.connect(lambda message: self.status_label.setText(f"Download failed: {message}"))
        self._track_thread(worker)
        worker.start()

    def _on_step_downloaded(self, part, data):
        self.insert_button.setEnabled(True)

        doc = FreeCAD.ActiveDocument
        if doc is None:
            doc = FreeCAD.newDocument()

        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".step", delete=False) as tmp:
                tmp.write(data)
                tmp_path = tmp.name
            objects = Import.insert(tmp_path, doc.Name)
        except Exception as exc:  # noqa: BLE001 - report to dialog, don't crash FreeCAD
            self.status_label.setText(f"Insert failed: {exc}")
            return
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

        if isinstance(objects, (list, tuple)) and len(objects) == 1:
            obj = objects[0][0] if isinstance(objects[0], (list, tuple)) else objects[0]
            if hasattr(obj, "Label"):
                obj.Label = part.get("name", obj.Label)

        doc.recompute()
        try:
            FreeCADGui.ActiveDocument.ActiveView.fitAll()
        except Exception:
            pass

        self.status_label.setText(f"Inserted {part.get('name', part.get('id'))}")


def open_search_dialog():
    dlg = StepPartsSearchDialog(parent=FreeCADGui.getMainWindow())
    dlg.show()
    return dlg


class StepPartsSearchCommand:
    """Opens the step.parts search dialog."""

    def GetResources(self):
        return {
            "Pixmap": os.path.join(ICONS_DIR, "stepParts.svg"),
            "MenuText": "Search step.parts",
            "ToolTip": "Search the step.parts catalog and insert a part into the active document.",
        }

    def IsActive(self):
        return True

    def Activated(self):
        open_search_dialog()


FreeCADGui.addCommand("StepParts_Search", StepPartsSearchCommand())
