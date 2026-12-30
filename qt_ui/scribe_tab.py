"""Scribe tab: an infinite drawing board that is always saved.

Laid out like virtual-graph-paper.com (tools on the left, options on the right,
zoom bar on top) but it opens exactly as it was left: same tool, colours, width,
background, zoom and position on the board. Every change is written to
private/scribe.json a moment later (see scribe_store.py), and again when the tab
is hidden or the app quits. Shape maths lives in scribe_geometry.py.
"""
import sys
import collections
import copy
import gc

import config
import gc_guard
import math
import threading
import time

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QLineF, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QIcon,
    QImage,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QScrollArea,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

import scribe_geometry as geo
import scribe_store
from qt_ui.ui_kit import with_check_icon

GRID = 20.0  # world units between grid lines at 100% zoom
SAVE_DELAY_MS = 600
def _far_width(width, zoom):
    """Pen width (board units) for a stroke too small to see properly: never thinner than one screen pixel,
    which is as thin as a line can be drawn."""
    return max(width, 1.0 / zoom)


def _far_alpha(drawn, zoom, true_width=None):
    """How solid such a stroke is drawn. A line really thinner than a pixel looks fainter, not bolder, from far
    away: drawing it a full pixel wide at full strength is what made far-off writing look bright and heavy."""
    true_width = drawn if true_width is None else true_width
    return max(0.25, min(1.0, true_width * zoom))


_FULL_DETAIL_PX = 40      # a stroke smaller than this on screen is drawn with far fewer points (see _paint_far_stroke)
_ADDED = object()         # marks an undo step that only adds one shape (see ScribeCanvas._push_added)
_SNAP = object()          # marks an undo step that remembers the layers (see ScribeCanvas._snapshot)
MAX_UNDO = 100
RULER = 20

# background -> (paper, minor line / dot, major line, is dark)
_BACKGROUNDS = {
    "white": ("#FFFFFF", None, None, False),
    "black": ("#000000", None, None, True),
    "grid": ("#FFFFFF", "#9AD3DC", "#5FB3C2", False),
    "darkgrid": ("#0B0F14", "#1E2A35", "#33485A", True),
    "dots": ("#FFFFFF", "#7C828C", None, False),
    "lined": ("#FBF8EF", "#A9C4E8", None, False),
    "paper": ("#F6F1E4", None, None, False),
    "blueprint": ("#1B3A66", "#2F5B96", "#6A94CC", True),
}
BACKGROUND_LABELS = {
    "white": "White", "black": "Black", "grid": "Grid", "darkgrid": "Dark grid",
    "dots": "Dots", "lined": "Lined", "paper": "Paper", "blueprint": "Blueprint",
}
# Letters that say what they are (the digits still work too).
_TOOL_KEYS = {"v": "select", "p": "freehand", "l": "line", "c": "curve", "a": "arrow", "r": "rect", "o": "circle",
              "t": "text", "f": "fill", "e": "eraser",
              "1": "line", "2": "curve", "3": "fill", "4": "text", "5": "rect",
              "6": "circle", "7": "select", "8": "arrow", "0": "freehand"}
_ITEM_FLAGS = {"shouldScale": "scale", "roundCorners": "round", "dashed": "dashed"}



class _FitToolButton(QToolButton):
    """A tool button that never shrinks below its own text. A crowded top bar used to squeeze this one until
    Qt cut its label to "Snap...ides"."""

    def minimumSizeHint(self):
        return self.sizeHint()

class ScribeCanvas(QWidget):
    changed = Signal()          # anything worth saving (shapes, view, options)
    zoomChanged = Signal(float)
    toolChanged = Signal(str)
    prefsChanged = Signal()     # options changed from inside the canvas
    layersChanged = Signal()
    selectionChanged = Signal()     # which items are selected changed
    selectionMoved = Signal()       # the selected items moved or changed size (the size boxes follow)
    cursorMoved = Signal(float, float)    # where the pointer is on the board (world units)
    cursorLeft = Signal()

    HANDLE_PX = 8               # a resize handle, in screen pixels
    HANDLE_GRAB_PX = 8          # how near the pointer must be to take hold of one
    HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
    _sel_items = ()
    _hover_handle = None
    _resizing = None
    _erasing = None
    ERASER_PX = 9               # the eraser's reach, in screen pixels

    @property
    def _sel(self):
        return self._sel_items

    @_sel.setter
    def _sel(self, value):
        self._sel_items = value
        self.selectionChanged.emit()

    def __init__(self, doc):
        super().__init__()
        self.doc = doc
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)
        self.setMinimumSize(320, 320)
        self._undo = []
        self._redo = []
        self._draft = None
        self._phase = 0            # curve: 0 = dragging the chord, 1 = placing the bend
        self._sel = []
        self._pan = None           # (start pos, view x, view y)
        self._space = False
        self.pan_mode = False
        self._move_last = None
        self._moved = False
        self._band = None
        self._cursor_world = None
        self._images = {}
        self._bbox_cache = {}
        self._last_edit = None
        self._update_cursor()

    # ---- shortcuts to the document -------------------------------------
    @property
    def prefs(self):
        return self.doc["prefs"]

    @property
    def view(self):
        return self.doc["view"]

    @property
    def zoom(self):
        return self.view["zoom"]

    @property
    def tool(self):
        return self.prefs["tool"]

    def _active_items(self):
        layers = self.doc["layers"]
        return layers[max(0, min(self.doc["activeLayer"], len(layers) - 1))]["items"]

    # ---- coordinates -----------------------------------------------------
    def _to_world(self, pos):
        z = self.zoom
        return ((pos.x() - self.width() / 2) / z + self.view["x"],
                (pos.y() - self.height() / 2) / z + self.view["y"])

    def _to_screen(self, x, y):
        z = self.zoom
        return (x - self.view["x"]) * z + self.width() / 2, (y - self.view["y"]) * z + self.height() / 2

    # ---- undo ------------------------------------------------------------
    def _snapshot(self, touching=None):
        """The layers as they are now, for undo. The items themselves are NOT copied: a step holds the same
        item objects the board holds, plus the state of just the ones the edit changes in place (`touching`;
        None means every item, the safe default). Restoring puts those back in the same objects, so every
        cache keyed on an item (outlines, bounds, paths) stays valid, and an undo on a 23,000-stroke board
        no longer starts by rebuilding all of them. Edits that only add, remove or reorder items pass an
        empty list: nothing is copied but the lists of items."""
        layers = self.doc["layers"]
        meta = [(layer, {k: v for k, v in layer.items() if k != "items"}, list(layer["items"])) for layer in layers]
        if touching is None:
            touched = [(item, dict(item)) for _layer, _state, items in meta for item in items]
        else:
            touched = [(item, dict(item)) for item in touching]
        return (_SNAP, meta, self.doc["activeLayer"], touched, touching is None)

    def _push_undo(self, touching=None):
        self._board_edited()               # every edit starts here: whatever follows may change the board
        if touching is None or touching:
            self._heat_in_place_edit()
        self._undo.append(self._snapshot(touching))
        del self._undo[:-MAX_UNDO]
        self._redo.clear()

    def _restore(self, snapshot):
        _marker, meta, active, touched, _everything = snapshot
        self._board_edited()
        if touched:
            self._heat_in_place_edit()
        for item, state in touched:
            item.clear()
            item.update(state)
        layers = []
        for layer, state, items in meta:
            layer.clear()
            layer.update(state)
            layer["items"] = list(items)
            layers.append(layer)
        self.doc["layers"][:] = layers
        self.doc["activeLayer"] = max(0, min(active, len(layers) - 1))
        self._sel = []
        self._draft = None
        self.layersChanged.emit()
        self.changed.emit()
        self.update()

    def _again(self, step):
        """A snapshot of the board taken now, covering the same items the given step covers (for redo/undo)."""
        return self._snapshot(None if step[4] else [item for item, _state in step[3]])

    def _push_added(self, item):
        """Undo for adding one shape: remember only that it was added (to the active layer), not a copy of
        the whole board. On a board of thousands of strokes the copy cost ~35 ms at every pen-up, and a
        hundred kept steps held half a million dicts."""
        self._picture_fresh = False        # (the extent stays: one stroke is added to it in _commit)
        self._undo.append((_ADDED, self.doc["activeLayer"], item))
        del self._undo[:-MAX_UNDO]
        self._redo.clear()

    def _remove_last(self, layer_index):
        layers = self.doc["layers"]
        layer_index = min(layer_index, len(layers) - 1)
        items = layers[layer_index]["items"]
        item = items.pop() if items else None
        self.doc["activeLayer"] = layer_index
        self._sel = []
        self._draft = None
        self._board_edited()
        self.layersChanged.emit()
        self.changed.emit()
        self.update()
        return item

    def _add_back(self, layer_index, item):
        layers = self.doc["layers"]
        layer_index = min(layer_index, len(layers) - 1)
        layers[layer_index]["items"].append(item)
        self.doc["activeLayer"] = layer_index
        self._sel = []
        self._draft = None
        self._board_edited()
        self.layersChanged.emit()
        self.changed.emit()
        self.update()

    def undo(self):
        if not self._undo:
            return
        step = self._undo.pop()
        if step[0] is _ADDED:
            item = self._remove_last(step[1])
            self._redo.append((_ADDED, step[1], item if item is not None else step[2]))
        else:
            self._redo.append(self._again(step))
            self._restore(step)

    def redo(self):
        if not self._redo:
            return
        step = self._redo.pop()
        if step[0] is _ADDED:
            self._add_back(step[1], step[2])
            self._undo.append((_ADDED, step[1], step[2]))
        else:
            self._undo.append(self._again(step))
            self._restore(step)

    # ---- options ---------------------------------------------------------
    def set_tool(self, tool):
        self._cancel_draft()
        if tool != "select":
            self._sel = []         # a selection only lives while the select tool is in use
        self.prefs["tool"] = tool
        self.pan_mode = False
        self._update_cursor()
        self.toolChanged.emit(tool)
        self.changed.emit()

    def set_pan_mode(self, on):
        self.pan_mode = on
        self._update_cursor()

    def _apply_to_selection(self, fn, key):
        if not self._sel:
            return
        # One undo step for a run of the same edit (a spinner ticking through
        # widths, a colour dialog) rather than one per tick.
        now = time.monotonic()
        marker = (key, tuple(id(i) for i in self._sel))
        if not (self._last_edit and self._last_edit[0] == marker and now - self._last_edit[1] < 1.5):
            self._push_undo(touching=list(self._sel))
        self._last_edit = (marker, now)
        self._board_edited()
        for item in self._sel:
            fn(item)
        self.update()

    def set_stroke(self, color):
        self.prefs["stroke"] = color
        self._apply_to_selection(lambda i: i.__setitem__("stroke", color), "stroke")
        self.changed.emit()
        self.update()

    def set_fill(self, color):
        self.prefs["fill"] = color
        self._apply_to_selection(
            lambda i: i.__setitem__("fill", color) if i["type"] in geo.CLOSED_TYPES else None, "fill")
        self.changed.emit()

    def set_width(self, width):
        self.prefs["width"] = width
        self._apply_to_selection(
            lambda i: i.__setitem__("width", width) if i["type"] not in ("text", "image") else None, "width")
        self.changed.emit()

    def set_flag(self, key, value):
        self.prefs[key] = value
        if key in _ITEM_FLAGS:
            self._apply_to_selection(lambda i: i.__setitem__(_ITEM_FLAGS[key], value), key)
        self.changed.emit()
        self.update()

    def set_background(self, background):
        self.prefs["background"] = background
        self.changed.emit()
        self.update()

    def _is_dark(self):
        return _BACKGROUNDS[self.prefs["background"]][3]

    def _ink(self, color):
        """Pure black ink shows as white on a dark board, so the default pen
        never vanishes after changing background; the stored colour is
        untouched, so switching back restores it exactly."""
        if self._is_dark() and color.lower() == "#000000":
            return "#ffffff"
        return color

    def _update_cursor(self):
        if self._space or self.pan_mode:
            self.setCursor(Qt.OpenHandCursor)
        elif self.tool == "select":
            self.setCursor(Qt.ArrowCursor)
        elif self.tool == "text":
            self.setCursor(Qt.IBeamCursor)
        elif self.tool == "eraser":
            self.setCursor(Qt.BlankCursor)         # the ring drawn on the board is the cursor
        else:
            self.setCursor(Qt.CrossCursor)

    # ---- view ------------------------------------------------------------
    def set_zoom(self, zoom, anchor=None):
        zoom = max(scribe_store.MIN_ZOOM, min(scribe_store.MAX_ZOOM, zoom))
        if anchor is not None:
            wx, wy = self._to_world(anchor)
            self.view["zoom"] = zoom
            self.view["x"] = wx - (anchor.x() - self.width() / 2) / zoom
            self.view["y"] = wy - (anchor.y() - self.height() / 2) / zoom
        else:
            self.view["zoom"] = zoom
        self.zoomChanged.emit(zoom)
        self.changed.emit()
        self.update()

    def zoom_by(self, factor):
        self.set_zoom(self.zoom * factor)

    def reset_view(self):
        self.view.update({"x": 0.0, "y": 0.0})
        self.set_zoom(1.0)

    def _stroke_stamp(self, item):
        pts = item["pts"]
        return (len(pts), pts[0][0], pts[0][1], pts[-1][0], pts[-1][1]) if pts else (0,)

    def _bounds_of(self, item):
        """geo.bounds, but a stroke's box is remembered between calls: working it out walks every
        point, and it is asked for several times for every repaint."""
        if item.get("type") != "stroke" or not item.get("pts"):
            return geo.bounds(item)
        cache = self.__dict__.setdefault("_stroke_boxes", {})
        stamp = self._stroke_stamp(item)
        known = cache.get(id(item))
        if known is not None and known[0] is item and known[1] == stamp:
            return known[2]
        box = geo.bounds(item)
        cache[id(item)] = (item, stamp, box)
        return box

    def _all_bounds(self):
        # While a line is being drawn nothing else on the board changes, so the extent is worked out
        # once for the whole stroke instead of on every mouse move.
        drawing = self._draft if self._draft is not None and self._draft.get("type") == "stroke" else None
        known = getattr(self, "_drawing_bounds", None)
        if drawing is not None and known is not None and known[0] is drawing:
            return known[1]
        # Panning or one repaint: nothing on the board moves, so the extent is worked out once.
        hold = self._pan or getattr(self, "_paint_token", None)
        held = getattr(self, "_bounds_hold", None)
        if hold is not None and held is not None and held[0] is hold:
            return held[1]
        if self._bounds_fresh and self._bounds_shape == self._board_shape():
            return self._bounds_full
        result = self._work_out_bounds()
        self._bounds_full, self._bounds_fresh, self._bounds_shape = result, True, self._board_shape()
        self._drawing_bounds = (drawing, result) if drawing is not None else None
        self._bounds_hold = (hold, result) if hold is not None else None
        return result

    def _work_out_bounds(self):
        boxes = [self._bounds_of(i) for layer in self.doc["layers"] if layer["visible"] for i in layer["items"]]
        return None if not boxes else (min(b[0] for b in boxes), min(b[1] for b in boxes),
                                       max(b[2] for b in boxes), max(b[3] for b in boxes))

    def fit_all(self):
        box = self._all_bounds()
        if box is None:
            return self.reset_view()
        bw, bh = max(box[2] - box[0], 1.0), max(box[3] - box[1], 1.0)
        self.view["x"], self.view["y"] = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        self.set_zoom(0.9 * min(self.width() / bw, self.height() / bh))

    # ---- layers ----------------------------------------------------------
    def add_layer(self):
        self._push_undo(touching=[])
        layers = self.doc["layers"]
        layers.insert(self.doc["activeLayer"] + 1, scribe_store.new_layer(f"Layer {len(layers) + 1}"))
        self.doc["activeLayer"] += 1
        self._layers_edited()

    def remove_layer(self):
        layers = self.doc["layers"]
        if len(layers) <= 1:
            return
        self._push_undo(touching=[])
        del layers[self.doc["activeLayer"]]
        self.doc["activeLayer"] = min(self.doc["activeLayer"], len(layers) - 1)
        self._sel = []
        self._layers_edited()

    def move_layer(self, step):
        layers, i = self.doc["layers"], self.doc["activeLayer"]
        j = i + step
        if not 0 <= j < len(layers):
            return
        self._push_undo(touching=[])
        layers[i], layers[j] = layers[j], layers[i]
        self.doc["activeLayer"] = j
        self._layers_edited()

    def set_active_layer(self, index):
        if 0 <= index < len(self.doc["layers"]):
            self.doc["activeLayer"] = index
            self.changed.emit()

    def set_layer_opacity(self, percent):
        self.doc["layers"][self.doc["activeLayer"]]["opacity"] = percent
        self.changed.emit()
        self.update()

    def layer_edited(self):
        """The layer list changed a name or visibility (no undo step)."""
        self._board_edited()
        self.changed.emit()
        self.update()

    def _layers_edited(self):
        self.layersChanged.emit()
        self.changed.emit()
        self.update()

    # ---- painting --------------------------------------------------------
    def _image(self, name):
        if name not in self._images:
            path = scribe_store.image_path(name)
            self._images[name] = QImage(path) if path else QImage()
        return self._images[name]

    def paintEvent(self, event):
        self._paint_token = object()
        try:
            self._paint_all()
        finally:
            self._paint_token = None

    def _paint_all(self):
        p = QPainter(self)
        # Round the board's corners to match the card it sits in.
        corners = QPainterPath()
        corners.addRoundedRect(QRectF(self.rect()), 15, 15)
        p.setClipPath(corners)
        if self._ghost is not None:
            # Panning or zooming a big board: the strokes were drawn once into a picture, and each move only
            # slides and scales that picture (drawing thousands of strokes again per mouse move is what lagged).
            self._paint_background(p)
            self._draw_ghost(p)
        elif self._draft is not None and self._draft.get("type") == "stroke":
            # Drawing by hand: everything already on the board is a picture made once, and only the
            # line being drawn is painted on top of it on each move (repainting a whole board on
            # every mouse event is what made freehand lag).
            p.drawPixmap(0, 0, self._board_picture())
            p.setRenderHint(QPainter.Antialiasing, True)
            p.save()
            p.translate(self.width() / 2, self.height() / 2)
            p.scale(self.zoom, self.zoom)
            p.translate(-self.view["x"], -self.view["y"])
            self._paint_item(p, self._draft, self.zoom)
            p.restore()
        elif not self._sel and not self._band and self._draft is None and self.prefs["tool"] == "freehand":
            p.drawPixmap(0, 0, self._board_picture())      # nothing sits on top of the board: show the picture
        else:
            self._paint_background(p)
            p.setRenderHint(QPainter.Antialiasing, True)
            self._paint_scene(p, self.width(), self.height(), self.zoom, self.view["x"], self.view["y"], ui=True)
        if self.prefs["tool"] == "eraser" and self._cursor_world is not None and not self._pan and self.underMouse():
            sx, sy = self._to_screen(*self._cursor_world)
            ring = QPen(QColor(31, 35, 40, 210), 1.6)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(ring)
            p.setBrush(QColor(255, 255, 255, 70))
            p.drawEllipse(QPointF(sx, sy), self.ERASER_PX, self.ERASER_PX)
        if self._arrival is not None:
            t = self._arrival
            p.setRenderHint(QPainter.Antialiasing, True)
            centre = QPointF(self.width() / 2, self.height() / 2)
            for lag, base in ((0.0, 255), (0.18, 150)):
                k = max(0.0, min(1.0, (t - lag) / (1 - lag)))
                if 0 < k < 1:
                    ring = QColor(37, 99, 235, int(base * (1 - k)))
                    p.setPen(QPen(ring, 3 * (1 - k) + 1))
                    p.setBrush(Qt.NoBrush)
                    p.drawEllipse(centre, 14 + 90 * k, 14 + 90 * k)
        if self.prefs["showGuides"]:
            self._paint_guides(p)
        if self.prefs["showRulers"]:
            self._paint_rulers(p)
        self._paint_minimap(p)
        p.end()

    _ghost = None            # {"pix", "zoom", "x", "y", "margin"} while panning or zooming a big board
    SNAPSHOT_MIN_ITEMS = 250    # smaller boards redraw fast enough; a picture would only blur them
    SNAPSHOT_MARGIN = 0.25      # extra picture around the view, as a share of its size, so a pan shows no blank edge

    def _big_board(self):
        return sum(len(layer["items"]) for layer in self.doc["layers"] if layer["visible"]) >= self.SNAPSHOT_MIN_ITEMS

    def _begin_ghost(self):
        """Draws the strokes (not the paper, not the tools) once, a little wider than the view."""
        if self._ghost is not None or not self._big_board():
            return
        w, h = self.width(), self.height()
        mx, my = int(w * self.SNAPSHOT_MARGIN), int(h * self.SNAPSHOT_MARGIN)
        ratio = self.devicePixelRatioF()
        pix = QPixmap(int((w + 2 * mx) * ratio), int((h + 2 * my) * ratio))
        pix.setDevicePixelRatio(ratio)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        self._paint_scene(painter, w + 2 * mx, h + 2 * my, self.zoom, self.view["x"], self.view["y"], ui=False)
        painter.end()
        self._ghost = {"pix": pix, "zoom": self.zoom, "x": self.view["x"], "y": self.view["y"], "mx": mx, "my": my}

    def _end_ghost(self):
        if self._ghost is not None:
            self._ghost = None
            self.update()

    def _draw_ghost(self, p):
        s = self._ghost
        scale = self.zoom / s["zoom"]
        w, h = self.width(), self.height()
        # where the picture's top-left corner lands on screen: its centre is the view's old centre
        left = w / 2 + (s["x"] - self.view["x"]) * self.zoom - (s["mx"] + w / 2) * scale
        top = h / 2 + (s["y"] - self.view["y"]) * self.zoom - (s["my"] + h / 2) * scale
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, scale != 1.0)
        p.translate(left, top)
        p.scale(scale, scale)
        p.drawPixmap(0, 0, s["pix"])
        p.restore()

    def _content_version(self):
        """A cheap number that changes whenever strokes are added or grow (kept for the length of a line being drawn)."""
        drawing = self._draft if self._draft is not None and self._draft.get("type") == "stroke" else None
        known = getattr(self, "_drawing_version", None)
        if drawing is not None and known is not None and known[0] is drawing:
            return known[1]
        version = sum(len(layer["items"]) * 7 + sum(len(i["pts"]) for i in layer["items"] if i.get("type") == "stroke")
                      for layer in self.doc["layers"] if layer["visible"])
        self._drawing_version = (drawing, version) if drawing is not None else None
        return version

    def _picture_key(self, version):
        return (self.width(), self.height(), self.devicePixelRatioF(), self.zoom, self.view["x"], self.view["y"],
                self.prefs["background"], version, len(self.doc["layers"]),
                tuple((layer["visible"], layer["opacity"]) for layer in self.doc["layers"]))

    _picture_fresh = False     # True only while nothing on the board was edited since the picture was drawn
    _bounds_full = None        # the extent of the whole board, kept while _bounds_fresh
    _bounds_fresh = False
    _bounds_shape = None

    def _board_shape(self):
        return tuple((layer["visible"], len(layer["items"])) for layer in self.doc["layers"])

    _edits = 0

    def _board_edited(self):
        """Something on the board may have changed: the picture and the board's extent are worked out again."""
        self._edits += 1
        self._picture_fresh = False
        self._bounds_fresh = False
        self._ghost = None

    def _extend_picture(self, item, fresh):
        """A stroke was just added: draw it onto the picture of the board instead of throwing the picture
        away, so the next paint (and the next stroke) does not redraw thousands of strokes."""
        known = getattr(self, "_picture", None)
        layer = self.doc["layers"][self.doc["activeLayer"]]
        if not fresh or known is None or not layer["visible"] or layer["opacity"] != 100:
            return
        old_key, image = known
        new_key = self._picture_key(self._content_version())
        if old_key[:7] != new_key[:7] or old_key[8:] != new_key[8:]:
            return                     # the view, paper or layers changed too: rebuild as before
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(self.width() / 2, self.height() / 2)
        painter.scale(self.zoom, self.zoom)
        painter.translate(-self.view["x"], -self.view["y"])
        self._paint_item(painter, item, self.zoom)
        painter.end()
        self._picture = (new_key, image)
        self._picture_fresh = True

    def _board_picture(self):
        """The paper and everything drawn so far, as one picture, kept until the view or the content changes."""
        ratio = self.devicePixelRatioF()
        version = self._content_version()
        key = self._picture_key(version)
        known = getattr(self, "_picture", None)
        if known is not None and known[0] == key and self._picture_fresh:
            return known[1]
        image = QPixmap(int(self.width() * ratio), int(self.height() * ratio))
        image.setDevicePixelRatio(ratio)
        picture = QPainter(image)
        self._paint_background(picture)
        picture.setRenderHint(QPainter.Antialiasing, True)
        self._paint_scene(picture, self.width(), self.height(), self.zoom, self.view["x"], self.view["y"], ui=False)
        picture.end()
        self._picture = (key, image)
        self._picture_fresh = True
        return image

    # ---- minimap ---------------------------------------------------------
    MINIMAP_BELOW = 0.5      # zoomed out past this, a map of the whole board appears
    MINIMAP_SIZE = (250, 180)
    _minimap_on = True       # M hides and shows it

    def _content_out_of_view(self, box):
        z, w, h = self.zoom, self.width(), self.height()
        return (box[0] < self.view["x"] - w / 2 / z or box[1] < self.view["y"] - h / 2 / z
                or box[2] > self.view["x"] + w / 2 / z or box[3] > self.view["y"] + h / 2 / z)

    def _minimap_rect(self):
        box = self._all_bounds()
        if not self._minimap_on or box is None:
            return None
        if self.zoom > self.MINIMAP_BELOW and not self._content_out_of_view(box):
            return None
        mw, mh = self.MINIMAP_SIZE
        return QRectF(self.width() - mw - 16, self.height() - mh - 16, mw, mh)

    def _minimap_map(self, rect, content_only=False):
        """(scale, world x0, world y0) that fit the content and the current view into `rect` (or the content alone)."""
        box = self._all_bounds()
        z, w, h = self.zoom, self.width(), self.height()
        vx0, vy0 = self.view["x"] - w / 2 / z, self.view["y"] - h / 2 / z
        vx1, vy1 = self.view["x"] + w / 2 / z, self.view["y"] + h / 2 / z
        if content_only:
            x0, y0, x1, y1 = box
        else:
            x0, y0 = min(box[0], vx0), min(box[1], vy0)
            x1, y1 = max(box[2], vx1), max(box[3], vy1)
        pad = 8
        scale = min((rect.width() - 2 * pad) / max(x1 - x0, 1.0), (rect.height() - 2 * pad) / max(y1 - y0, 1.0))
        ox = rect.left() + pad + ((rect.width() - 2 * pad) - (x1 - x0) * scale) / 2 - x0 * scale
        oy = rect.top() + pad + ((rect.height() - 2 * pad) - (y1 - y0) * scale) / 2 - y0 * scale
        return scale, ox, oy

    HEAT_CELL = 6    # minimap pixels per heat cell

    HEAT_PATCH_LIMIT = 300      # more items than this changed at once: rebuild instead of patching
    HEAT_SLICE_MS = 6           # how long one step of a background rebuild may take
    HEAT_PAUSE_MS = 12          # and the gap between steps, so the window stays smooth
    _heat_cache = None
    _heat_job = None

    def _heat_layers(self):
        return [(id(layer), layer["visible"], list(layer["items"])) for layer in self.doc["layers"]]

    def _heat_in_place_edit(self):
        """Items are about to change shape or place (a move, a restyle): the cells remembered for them are wrong,
        and taking them away later would take away the wrong cells. The next look rebuilds them, in the background."""
        if self._heat_cache is not None:
            self._heat_cache["stale"] = True

    def _heat(self, rect, scale, ox, oy):
        """The heat cells for the content, exact, remembered while nothing under them has changed (it walks
        every point of every stroke). Strokes added or taken away since (undo, redo, a delete, a new line) are
        added or taken away from the cells one by one, so those never cost a full walk."""
        geometry = (round(rect.width()), round(rect.height()), round(scale, 5), round(ox), round(oy))
        version = self._content_version()
        known = self._heat_cache
        if known is not None and known["geometry"] == geometry and not known.get("stale"):
            if known["version"] == version:
                return known["heat"]
            if self._heat_patch(known, rect, scale, ox, oy):
                known["version"] = version
                return known["heat"]
        heat = self._heat_compute(rect, scale, ox, oy)
        self._heat_cache = {"geometry": geometry, "version": version, "heat": heat, "layers": self._heat_layers(),
                            "map": (scale, ox, oy), "rect": rect}
        return heat

    @staticmethod
    def _common_prefix(old, new):
        for i in range(min(len(old), len(new))):
            if old[i] is not new[i]:
                return i
        return min(len(old), len(new))

    def _heat_patch(self, known, rect, scale, ox, oy):
        """Brings the remembered cells up to date by the items added and removed, in place. False when
        that is not possible (layers changed, or too much changed at once): the caller rebuilds then."""
        before, now = known["layers"], self.doc["layers"]
        if len(before) != len(now):
            return False
        work = []
        changed = 0
        for (layer_id, visible, old_items), layer in zip(before, now):
            if layer_id != id(layer) or visible != layer["visible"]:
                return False
            items = layer["items"]
            k = self._common_prefix(old_items, items)
            removed, added = old_items[k:], items[k:]
            changed += len(removed) + len(added)
            if changed > self.HEAT_PATCH_LIMIT:
                return False
            if visible and (removed or added):
                work.append((removed, added))
        cell, heat = self.HEAT_CELL, known["heat"]
        for removed, added in work:
            for item in removed:
                self._heat_add_item(heat, item, rect, scale, ox, oy, cell, -1.0)
            for item in added:
                self._heat_add_item(heat, item, rect, scale, ox, oy, cell)
        known["layers"] = self._heat_layers()
        return True

    def _heat_compute(self, rect, scale, ox, oy):
        """{(col, row): weight}: how much is drawn in each cell of the map, so busy areas glow."""
        heat = {}
        for layer in self.doc["layers"]:
            if layer["visible"]:
                for item in layer["items"]:
                    self._heat_add_item(heat, item, rect, scale, ox, oy, self.HEAT_CELL)
        return heat

    @staticmethod
    def _heat_add_item(heat, item, rect, scale, ox, oy, cell, sign=1.0):
        """Adds one item's weight to the cells it passes through (sign=-1 takes it away again)."""
        cols, rows = int(rect.width() // cell) + 1, int(rect.height() // cell) + 1
        left, top = rect.left(), rect.top()

        def bump(key, amount):
            value = heat.get(key, 0.0) + amount * sign
            if value > 1e-9:
                heat[key] = value
            else:
                heat.pop(key, None)

        if item.get("type") == "stroke" and len(item["pts"]) > 1:
            pts = item["pts"]
            half = cell / 2
            for a, b in zip(pts, pts[1:]):
                ax, ay, bx, by = a[0] * scale + ox, a[1] * scale + oy, b[0] * scale + ox, b[1] * scale + oy
                steps = max(1, int(max(abs(bx - ax), abs(by - ay)) // half))
                for i in range(steps):
                    t = i / steps
                    c, r = int((ax + (bx - ax) * t - left) // cell), int((ay + (by - ay) * t - top) // cell)
                    if 0 <= c < cols and 0 <= r < rows:
                        bump((c, r), 0.5)
            return
        x0, y0, x1, y1 = geo.bounds(item)
        c0, r0 = int((x0 * scale + ox - left) // cell), int((y0 * scale + oy - top) // cell)
        c1, r1 = int((x1 * scale + ox - left) // cell), int((y1 * scale + oy - top) // cell)
        for c in range(max(c0, 0), min(c1, cols - 1) + 1):
            for r in range(max(r0, 0), min(r1, rows - 1) + 1):
                bump((c, r), 1.5)

    # -- the same cells, but never worked out in the middle of a paint --
    def _heat_for_paint(self, rect, scale, ox, oy):
        """(cells, base scale, ox, oy) to draw now. Up to date, or patched, it is exact and quick. When a full
        rebuild is needed the cells already known are drawn as they are and the rebuild runs in small steps
        between paints, so undo, redo and a move on a big board never wait for it."""
        geometry = (round(rect.width()), round(rect.height()), round(scale, 5), round(ox), round(oy))
        version = self._content_version()
        known = self._heat_cache
        if known is not None and known["geometry"] == geometry and not known.get("stale"):
            if known["version"] == version or self._heat_patch(known, rect, scale, ox, oy):
                known["version"] = version
                return known["heat"], scale, ox, oy
        self._start_heat_job(rect, scale, ox, oy, geometry, version)
        if known is None:
            return {}, scale, ox, oy
        return known["heat"], known["map"][0], known["map"][1], known["map"][2]

    def _start_heat_job(self, rect, scale, ox, oy, geometry, version):
        job = self._heat_job
        if job is not None and job["geometry"] == geometry and job["version"] == version:
            return
        layers = self._heat_layers()
        self._heat_job = {"geometry": geometry, "version": version, "rect": rect, "map": (scale, ox, oy),
                          "heat": {}, "lists": [items for _id, visible, items in layers if visible],
                          "layers": layers, "i": 0, "j": 0}
        QTimer.singleShot(self.HEAT_PAUSE_MS, self._heat_step)

    def _heat_step(self):
        job = self._heat_job
        if job is None:
            return
        scale, ox, oy = job["map"]
        cell, rect, heat = self.HEAT_CELL, job["rect"], job["heat"]
        deadline = time.perf_counter() + self.HEAT_SLICE_MS / 1000
        while job["i"] < len(job["lists"]):
            items = job["lists"][job["i"]]
            while job["j"] < len(items):
                self._heat_add_item(heat, items[job["j"]], rect, scale, ox, oy, cell)
                job["j"] += 1
                if time.perf_counter() > deadline:
                    QTimer.singleShot(self.HEAT_PAUSE_MS, self._heat_step)
                    return
            job["i"] += 1
            job["j"] = 0
        self._heat_job = None
        self._heat_cache = {"geometry": job["geometry"], "version": job["version"], "heat": heat,
                            "layers": job["layers"], "map": job["map"], "rect": rect}
        self.update()

    def _paint_heat(self, p, rect, scale, ox, oy):
        # The cells are worked out against the content alone, so panning (which moves the view, and so the map)
        # never makes them be worked out again; here they are only moved and scaled onto the current map.
        base, bx, by = self._minimap_map(rect, content_only=True)
        heat, base, bx, by = self._heat_for_paint(rect, base, bx, by)
        if not heat:
            return
        peak = max(heat.values())
        cell = self.HEAT_CELL
        shrink = scale / base if base else 1.0
        size = cell * shrink
        p.setPen(Qt.NoPen)
        for (c, r), value in heat.items():
            t = min(1.0, (value / peak) ** 0.6)
            # pale yellow where there is a little, through orange to deep red where it is packed
            colour = QColor.fromHsvF(max(0.0, 0.14 * (1 - t)), 0.35 + 0.65 * t, 1.0 - 0.25 * t, 0.35 + 0.6 * t)
            p.setBrush(colour)
            x = ox + ((rect.left() + c * cell) - bx) * shrink
            y = oy + ((rect.top() + r * cell) - by) * shrink
            p.drawRect(QRectF(x, y, size, size))

    def _paint_minimap(self, p):
        rect = self._minimap_rect()
        if rect is None:
            return
        scale, ox, oy = self._minimap_map(rect)
        p.save()
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(0, 0, 0, 60), 1))
        p.setBrush(QColor(255, 255, 255, 232))
        p.drawRoundedRect(rect, 10, 10)
        p.setClipRect(rect.adjusted(1, 1, -1, -1))
        self._paint_heat(p, rect, scale, ox, oy)
        w, h, z = self.width(), self.height(), self.zoom
        vx0, vy0 = self.view["x"] - w / 2 / z, self.view["y"] - h / 2 / z
        view = QRectF(vx0 * scale + ox, vy0 * scale + oy, w / z * scale, h / z * scale)
        # Where you are: a box (never smaller than a fingertip), lines across the whole map through
        # its centre, and a dot, so a small view on a big board is still easy to find.
        centre = view.center()
        if view.width() < 18 or view.height() < 18:
            view = QRectF(centre.x() - max(9, view.width() / 2), centre.y() - max(9, view.height() / 2),
                          max(18, view.width()), max(18, view.height()))
        p.setClipRect(rect.adjusted(1, 1, -1, -1))
        p.setPen(QPen(QColor(59, 130, 246, 110), 1, Qt.DashLine))
        p.drawLine(QPointF(rect.left() + 1, centre.y()), QPointF(rect.right() - 1, centre.y()))
        p.drawLine(QPointF(centre.x(), rect.top() + 1), QPointF(centre.x(), rect.bottom() - 1))
        p.setPen(QPen(QColor("#2563EB"), 2))
        p.setBrush(QColor(59, 130, 246, 46))
        p.drawRect(view)
        p.setPen(QPen(QColor("#FFFFFF"), 2))
        p.setBrush(QColor("#2563EB"))
        p.drawEllipse(centre, 5, 5)
        p.restore()

    def _minimap_jump(self, pos):
        rect = self._minimap_rect()
        if rect is None:
            return
        scale, ox, oy = self._minimap_map(rect)
        self.view["x"] = (pos.x() - ox) / scale
        self.view["y"] = (pos.y() - oy) / scale
        self.changed.emit()
        self.update()

    def _grid_spacing(self):
        spacing = GRID
        while spacing * self.zoom < 8:
            spacing *= 5
        return spacing

    def _paint_background(self, p):
        paper, minor, major, dark = _BACKGROUNDS[self.prefs["background"]]
        p.fillRect(self.rect(), QColor(paper))
        kind = self.prefs["background"]
        if minor is None:
            return
        z, w, h = self.zoom, self.width(), self.height()
        spacing = self._grid_spacing()
        step = spacing * z
        left, top = self.view["x"] - w / 2 / z, self.view["y"] - h / 2 / z
        first_i, first_j = math.floor(left / spacing), math.floor(top / spacing)
        count_x, count_y = int(w / step) + 2, int(h / step) + 2
        if kind == "dots":
            p.setPen(QPen(QColor(minor), 2.5, Qt.SolidLine, Qt.RoundCap))
            for i in range(first_i, first_i + count_x):
                for j in range(first_j, first_j + count_y):
                    sx, sy = self._to_screen(i * spacing, j * spacing)
                    p.drawPoint(QPointF(sx, sy))
            return
        if kind != "lined":
            for i in range(first_i, first_i + count_x):
                sx = round(self._to_screen(i * spacing, 0)[0]) + 0.5
                p.setPen(QPen(QColor(major if i % 5 == 0 else minor), 1))
                p.drawLine(QPointF(sx, 0), QPointF(sx, h))
        for j in range(first_j, first_j + count_y):
            sy = round(self._to_screen(0, j * spacing)[1]) + 0.5
            p.setPen(QPen(QColor(major if (major and j % 5 == 0) else minor), 1))
            p.drawLine(QPointF(0, sy), QPointF(w, sy))

    def _paint_scene(self, p, width, height, zoom, cx, cy, ui):
        p.save()
        p.translate(width / 2, height / 2)
        p.scale(zoom, zoom)
        p.translate(-cx, -cy)
        view = (cx - width / 2 / zoom, cy - height / 2 / zoom, cx + width / 2 / zoom, cy + height / 2 / zoom)
        bbox_cache = {}
        for layer in self.doc["layers"]:
            if not layer["visible"]:
                continue
            p.setOpacity(layer["opacity"] / 100)
            specks = {}            # strokes under a pixel across, batched by pen: one draw call per colour and width
            for item in layer["items"]:
                if self._in_view(item, view, zoom, bbox_cache):
                    known = bbox_cache.get(id(item))
                    box = known[2] if known is not None and known[0] is item else None
                    if (box is not None and item["type"] == "stroke" and len(item["pts"]) > 1
                            and max(box[2] - box[0], box[3] - box[1]) * zoom < 1.0):
                        width = item["width"] if item.get("scale", True) else item["width"] / zoom
                        key = (item["stroke"], _far_width(width, zoom), item.get("round", True))
                        a, b = item["pts"][0], item["pts"][-1]
                        specks.setdefault(key, []).append(QLineF(a[0], a[1], b[0], b[1]))
                        continue
                    self._paint_item(p, item, zoom, box)
            for (stroke, width, rounded), lines in specks.items():
                colour = QColor(self._ink(stroke))
                colour.setAlphaF(colour.alphaF() * _far_alpha(width, zoom))
                p.setPen(QPen(colour, width, Qt.SolidLine, Qt.RoundCap if rounded else Qt.FlatCap, Qt.RoundJoin))
                p.drawLines(lines)
        self._bbox_cache = bbox_cache   # only the items that exist now
        p.setOpacity(1)
        if ui:
            if self._draft:
                self._paint_item(p, self._draft, zoom)
            pen = QPen(QColor("#3B82F6"), 1 / zoom, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            pad = 4 / zoom
            for item in self._sel:
                x0, y0, x1, y1 = geo.bounds(item)
                p.drawRect(QRectF(x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad))
            if self._sel and self.prefs["tool"] == "select" and self._draft is None:
                box = self.selection_box()
                size = self.HANDLE_PX / zoom
                if len(self._sel) > 1:
                    p.drawRect(QRectF(box[0], box[1], box[2] - box[0], box[3] - box[1]))
                p.setPen(QPen(QColor("#2563EB"), 1.5 / zoom))
                p.setBrush(QColor("#FFFFFF"))
                for hx, hy in self._handle_points(box).values():
                    p.drawRoundedRect(QRectF(hx - size / 2, hy - size / 2, size, size), 2 / zoom, 2 / zoom)
                p.setBrush(Qt.NoBrush)
                p.setPen(pen)
            if self._band:
                (ax, ay), (bx, by) = self._band
                p.setBrush(QColor(59, 130, 246, 40))
                p.drawRect(QRectF(QPointF(ax, ay), QPointF(bx, by)).normalized())
        p.restore()

    def _item_bbox(self, item, cache):
        """(x0, y0, x1, y1) of an item in board coordinates. A stroke's box is
        remembered between paints (its points only change when it is moved)."""
        if item["type"] != "stroke":
            return geo.bounds(item)
        pts = item["pts"]
        stamp = (len(pts), pts[0][0], pts[0][1], pts[-1][0], pts[-1][1])
        known = self._bbox_cache.get(id(item))
        if known is not None and known[0] is item and known[1] == stamp:
            cache[id(item)] = known
            return known[2]
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        box = (min(xs), min(ys), max(xs), max(ys))
        cache[id(item)] = (item, stamp, box)
        return box

    def _in_view(self, item, view, zoom, cache):
        """False only for an item wholly outside the painted area. Painting every
        stroke of a big board on every mouse move made drawing lag; off-screen
        ones cost nothing now. Padded generously for pen width and arrow heads."""
        x0, y0, x1, y1 = self._item_bbox(item, cache)
        width = item.get("width", 1)
        if not item.get("scale", True):
            width /= zoom
        pad = 16 + 6 * width
        return not (x1 + pad < view[0] or x0 - pad > view[2] or y1 + pad < view[1] or y0 - pad > view[3])

    def _stroke_path(self, item, closed):
        """The curve for a stroke, built once and reused until the stroke changes."""
        cache = self.__dict__.setdefault("_path_cache", {})
        stamp = (self._stroke_stamp(item), closed)
        known = cache.get(id(item))
        if known is not None and known[0] is item and known[1] == stamp:
            return known[2]
        if item is self._draft and not closed and len(item["pts"]) >= 3:
            return self._draft_path(item["pts"])
        path = self._smooth_path(item["pts"], closed)
        if item is not self._draft:               # the stroke being drawn changes on every move
            if len(cache) > 8000:
                cache.clear()
            cache[id(item)] = (item, stamp, path)
        return path

    @staticmethod
    def _spline_piece(path, pts, i):
        """Add the curve from pts[i] to pts[i+1] (Catmull-Rom, tangents clamped to half the piece)."""
        count = len(pts)

        def tangent(a, b, seg):
            dx, dy = (b[0] - a[0]) / 6.0, (b[1] - a[1]) / 6.0
            reach = math.hypot(dx, dy)
            limit = seg * 0.5                      # never swing wider than half the segment
            if reach > limit > 0:
                dx, dy = dx * limit / reach, dy * limit / reach
            return dx, dy
        p0 = pts[i - 1] if i > 0 else pts[i]
        p1, p2 = pts[i], pts[i + 1]
        p3 = pts[i + 2] if i + 2 < count else pts[i + 1]
        seg = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
        t1 = tangent(p0, p2, seg)
        t2 = tangent(p1, p3, seg)
        path.cubicTo(QPointF(p1[0] + t1[0], p1[1] + t1[1]), QPointF(p2[0] - t2[0], p2[1] - t2[1]),
                     QPointF(p2[0], p2[1]))

    def _draft_path(self, pts):
        """The curve of the line being drawn. Pieces whose neighbours are all known never change, so they
        are kept and only the last two are redone on each move, however long the line gets."""
        done = getattr(self, "_draft_done", None)
        if done is None or done[0] is not pts or done[1] > len(pts) - 2 or done[2] != pts[0]:
            done = [pts, 0, list(pts[0]), QPainterPath(QPointF(*pts[0]))]
            self._draft_done = done
        final = max(0, len(pts) - 2)
        for i in range(done[1], final):
            self._spline_piece(done[3], pts, i)
        done[1] = final
        path = QPainterPath(done[3])
        for i in range(final, len(pts) - 1):
            self._spline_piece(path, pts, i)
        return path

    @staticmethod
    def _smooth_path(pts, closed=False):
        """Freehand points as one smooth curve (a Catmull-Rom spline through every point), so even a
        fast stroke with few, far-apart points comes out round instead of as straight pieces."""
        path = QPainterPath(QPointF(*pts[0]))
        count = len(pts)
        if count < 3:
            for x, y in pts[1:]:
                path.lineTo(QPointF(x, y))
        else:
            for i in range(count - 1):
                ScribeCanvas._spline_piece(path, pts, i)
        if closed:
            path.closeSubpath()
        return path

    def _paint_item(self, p, item, zoom, box=None):
        kind = item["type"]
        if kind == "image":
            x, y = item["a"]
            rect = QRectF(x, y, item["w"], item["h"])
            image = self._image(item["file"])
            if image.isNull():
                p.setPen(QPen(QColor("#999999"), 1 / zoom, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(rect)
                p.drawLine(rect.topLeft(), rect.bottomRight())
                p.drawLine(rect.topRight(), rect.bottomLeft())
            else:
                p.drawImage(rect, image)
            return
        color = QColor(self._ink(item["stroke"]))
        if kind == "text":
            font = QFont()
            font.setPixelSize(max(1, int(item["size"])))
            p.setFont(font)
            p.setPen(color)
            x, y = item["a"]
            p.drawText(QRectF(x, y, item["w"] + 4, item["h"] + 4), Qt.AlignLeft | Qt.AlignTop, item["text"])
            return
        pen_width = item["width"] if item.get("scale", True) else item["width"] / zoom
        rounded = item.get("round", True)
        pen = QPen(color, pen_width, Qt.DashLine if item.get("dashed") else Qt.SolidLine,
                   Qt.RoundCap if rounded else Qt.FlatCap, Qt.RoundJoin if rounded else Qt.MiterJoin)
        p.setPen(pen)
        fill = item.get("fill")
        p.setBrush(QColor(self._ink(fill)) if fill and kind in geo.CLOSED_TYPES else Qt.NoBrush)
        if kind == "stroke":
            pts = item["pts"]
            if len(pts) == 1:
                p.setPen(Qt.NoPen)
                p.setBrush(color)
                p.drawEllipse(QPointF(*pts[0]), pen_width / 2, pen_width / 2)
            elif box is not None and max(box[2] - box[0], box[3] - box[1]) * zoom < _FULL_DETAIL_PX:
                self._paint_far_stroke(p, item, box, zoom, pen_width)
            else:
                p.drawPath(self._stroke_path(item, bool(fill)))
        elif kind in geo.LINE_TYPES:
            a, b = QPointF(*item["a"]), QPointF(*item["b"])
            p.drawLine(a, b)
            if kind == "arrow" and a != b:
                angle = math.atan2(b.y() - a.y(), b.x() - a.x())
                head = max(12.0, pen_width * 4)
                for turn in (math.radians(155), -math.radians(155)):
                    p.drawLine(b, QPointF(b.x() + head * math.cos(angle + turn),
                                          b.y() + head * math.sin(angle + turn)))
        elif kind == "curve":
            path = QPainterPath(QPointF(*item["a"]))
            path.quadTo(QPointF(*item["c"]), QPointF(*item["b"]))
            if fill:
                path.closeSubpath()
            p.drawPath(path)
        elif kind in ("rect", "circle"):
            x0, y0, x1, y1 = geo.rect_of(item)
            rect = QRectF(x0, y0, x1 - x0, y1 - y0)
            p.drawRect(rect) if kind == "rect" else p.drawEllipse(rect)

    def _paint_far_stroke(self, p, item, box, zoom, pen_width):
        """A stroke that is only a few pixels across at this zoom. Its smooth curve would cost far more than it can
        show, so it is drawn as a dot (under a pixel) or a few straight pieces through every k-th point (cached
        for the zoom band): zoomed far out, thousands of strokes can sit on screen and each one used to be
        rebuilt as a full spline on every repaint."""
        screen = max(box[2] - box[0], box[3] - box[1]) * zoom
        pts = item["pts"]
        if screen < 1.0:
            a, b = pts[0], pts[-1]
            pen = p.pen()
            colour = QColor(pen.color())
            colour.setAlphaF(colour.alphaF() * _far_alpha(_far_width(pen_width, zoom), zoom, pen_width))
            pen.setColor(colour)
            pen.setWidthF(_far_width(pen_width, zoom))
            p.setPen(pen)
            p.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
            return
        band = int(math.floor(math.log2(zoom) * 2))
        cache = self.__dict__.setdefault("_far_cache", {})
        known = cache.get(id(item))
        stamp = (self._stroke_stamp(item), band)
        if known is None or known[0] is not item or known[1] != stamp:
            wanted = max(2, int(screen / 1.5))
            step = max(1, len(pts) // wanted)
            kept = pts[::step]
            if kept[-1] is not pts[-1]:
                kept = kept + [pts[-1]]
            path = QPainterPath(QPointF(kept[0][0], kept[0][1]))
            for x, y in kept[1:]:
                path.lineTo(QPointF(x, y))
            if len(cache) > 30000:
                cache.clear()
            known = (item, stamp, path)
            cache[id(item)] = known
        p.drawPath(known[2])

    def _paint_guides(self, p):
        w, h = self.width(), self.height()
        p.setPen(QPen(QColor(220, 80, 80, 170), 1, Qt.DashLine))
        ox, oy = self._to_screen(0, 0)
        p.drawLine(QPointF(ox, 0), QPointF(ox, h))
        p.drawLine(QPointF(0, oy), QPointF(w, oy))
        if self._cursor_world:
            sx, sy = self._to_screen(*self._cursor_world)
            p.setPen(QPen(QColor(59, 130, 246, 150), 1, Qt.DotLine))
            p.drawLine(QPointF(sx, 0), QPointF(sx, h))
            p.drawLine(QPointF(0, sy), QPointF(w, sy))
            p.setPen(QColor("#3B82F6"))
            p.drawText(QPointF(sx + 8, sy - 8), f"{self._cursor_world[0]:.0f}, {self._cursor_world[1]:.0f}")

    def _paint_rulers(self, p):
        dark = self._is_dark()
        back, ink = (QColor("#1B222B"), QColor("#AAB4C0")) if dark else (QColor("#F0F1F3"), QColor("#59616B"))
        w, h, z = self.width(), self.height(), self.zoom
        p.fillRect(QRectF(0, 0, w, RULER), back)
        p.fillRect(QRectF(0, 0, RULER, h), back)
        step = next(10 ** e * m for e in range(-3, 8) for m in (1, 2, 5) if 10 ** e * m * z >= 60)
        font = QFont()
        font.setPixelSize(14)
        p.setFont(font)
        p.setPen(ink)
        left, top = self.view["x"] - w / 2 / z, self.view["y"] - h / 2 / z
        for i in range(math.floor(left / step), int((left + w / z) / step) + 2):
            sx, _ = self._to_screen(i * step, 0)
            p.drawLine(QPointF(sx, RULER - 6), QPointF(sx, RULER))
            p.drawText(QPointF(sx + 3, 11), f"{i * step:g}")
        for j in range(math.floor(top / step), int((top + h / z) / step) + 2):
            _, sy = self._to_screen(0, j * step)
            p.drawLine(QPointF(RULER - 6, sy), QPointF(RULER, sy))
            p.save()
            p.translate(10, sy - 3)
            p.rotate(-90)
            p.drawText(QPointF(0, 0), f"{j * step:g}")
            p.restore()

    # ---- drawing ---------------------------------------------------------
    def _make(self, kind, a):
        prefs = self.prefs
        # Only closed shapes take the fill colour when drawn; freehand and lines
        # stay unfilled (the Fill tool can still colour a freehand loop later).
        fill = prefs["fill"] if kind in ("rect", "circle", "curve") else None
        item = {"type": kind, "stroke": prefs["stroke"], "fill": fill, "width": prefs["width"],
                "dashed": prefs["dashed"], "round": prefs["roundCorners"], "scale": prefs["shouldScale"]}
        if kind == "stroke":
            item["pts"] = [list(a)]
        else:
            item["a"], item["b"] = list(a), list(a)
            if kind == "curve":
                item["c"] = list(a)
        return item

    def _grid_step(self):
        if self.prefs["snapAroundGrid"]:
            return GRID / 2
        if self.prefs["snapToGrid"]:
            return GRID
        return None

    def _snap(self, w):
        step = self._grid_step()
        return (geo.snap_value(w[0], step), geo.snap_value(w[1], step)) if step else tuple(w)

    def _end_point(self, kind, a, w, mods):
        shift = bool(mods & Qt.ShiftModifier)
        if kind in ("line", "arrow", "curve") and (shift or self.prefs["snapTo15"]):
            return geo.snap_angle(a, w)
        pt = self._snap(w)
        if shift and kind in ("rect", "circle"):
            pt = geo.square_up(a, pt)
        return pt

    def _commit(self, item):
        gc_guard.resume()
        fresh = self._picture_fresh
        extent, extent_fresh = self._bounds_full, self._bounds_fresh and self._bounds_shape == self._board_shape()
        self._push_added(item)
        self._active_items().append(item)
        if extent_fresh and extent is not None and self.doc["layers"][self.doc["activeLayer"]]["visible"]:
            b = self._bounds_of(item)
            self._bounds_full = (min(extent[0], b[0]), min(extent[1], b[1]), max(extent[2], b[2]), max(extent[3], b[3]))
            self._bounds_fresh, self._bounds_shape = True, self._board_shape()
        if item.get("type") == "stroke":
            self._extend_picture(item, fresh)
        self._draft = None
        self._phase = 0
        self.changed.emit()
        self.update()

    def _cancel_draft(self):
        gc_guard.resume()
        self._draft = None
        self._phase = 0
        self._band = None
        self._move_last = None
        self.update()

    def _visible_items_top_first(self):
        for layer in reversed(self.doc["layers"]):
            if layer["visible"]:
                yield from reversed(layer["items"])

    _hit_cache = None

    def _hit_boxes(self):
        """[(x0, y0, x1, y1, item)] for every visible item, top first, remembered until the board is edited or an
        item is added or taken away. Testing a point against these four numbers is what lets a click or an eraser
        sweep over thousands of strokes stay quick: only the few whose box holds the point are measured."""
        key = (self._edits, self._board_shape())
        known = self._hit_cache
        if known is not None and known[0] == key:
            return known[1]
        boxes = []
        for item in self._visible_items_top_first():
            x0, y0, x1, y1 = self._bounds_of(item)
            boxes.append((x0, y0, x1, y1, item))
        self._hit_cache = (key, boxes)
        return boxes

    def _items_at(self, w, tol):
        """Every visible item the point touches, top first."""
        for x0, y0, x1, y1, item in self._hit_boxes():
            if x0 - tol <= w[0] <= x1 + tol and y0 - tol <= w[1] <= y1 + tol and geo.hit_item(item, w[0], w[1], tol):
                yield item

    def _item_at(self, w):
        return next(self._items_at(w, 6 / self.zoom), None)

    def selection_box(self):
        """(x0, y0, x1, y1) of the selected shapes themselves, or None when nothing is selected."""
        return geo.union_bounds(self._sel) if self._sel else None

    def _handle_points(self, box):
        x0, y0, x1, y1 = box
        mx, my = (x0 + x1) / 2, (y0 + y1) / 2
        return {"nw": (x0, y0), "n": (mx, y0), "ne": (x1, y0), "e": (x1, my),
                "se": (x1, y1), "s": (mx, y1), "sw": (x0, y1), "w": (x0, my)}

    def _handle_at(self, pos):
        """The resize handle under a screen position, or None. Only while the select tool has something selected."""
        if self.tool != "select" or not self._sel:
            return None
        box = self.selection_box()
        for name, (hx, hy) in self._handle_points(box).items():
            sx, sy = self._to_screen(hx, hy)
            if abs(pos.x() - sx) <= self.HANDLE_GRAB_PX and abs(pos.y() - sy) <= self.HANDLE_GRAB_PX:
                return name
        return None

    @staticmethod
    def _handle_cursor(name):
        if name in ("nw", "se"):
            return Qt.SizeFDiagCursor
        if name in ("ne", "sw"):
            return Qt.SizeBDiagCursor
        return Qt.SizeVerCursor if name in ("n", "s") else Qt.SizeHorCursor

    def _begin_resize(self, handle):
        self._resizing = {"handle": handle, "box": self.selection_box(), "pushed": False,
                          "states": [(item, dict(item)) for item in self._sel]}

    def _resize_to(self, w, mods):
        """Drags a handle: the edges it owns follow the pointer, the opposite ones stay. A corner keeps the shape's
        proportions with Shift (for pictures it is the other way round: they keep theirs unless Shift is held)."""
        job = self._resizing
        x0, y0, x1, y1 = job["box"]
        handle, least = job["handle"], max(2.0, 6 / self.zoom)
        nx0, ny0, nx1, ny1 = x0, y0, x1, y1
        if "w" in handle:
            nx0 = min(w[0], x1 - least)
        if "e" in handle:
            nx1 = max(w[0], x0 + least)
        if "n" in handle:
            ny0 = min(w[1], y1 - least)
        if "s" in handle:
            ny1 = max(w[1], y0 + least)
        pictures = all(item["type"] == "image" for item, _state in job["states"])
        corner = len(handle) == 2
        if corner and (bool(mods & Qt.ShiftModifier) != pictures):
            ow, oh = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
            k = max((nx1 - nx0) / ow, (ny1 - ny0) / oh)
            if "w" in handle:
                nx0 = x1 - ow * k
            else:
                nx1 = x0 + ow * k
            if "n" in handle:
                ny0 = y1 - oh * k
            else:
                ny1 = y0 + oh * k
        if not job["pushed"]:
            self._push_undo(touching=[item for item, _state in job["states"]])
            job["pushed"] = True
        self._board_edited()
        for item, state in job["states"]:
            item.clear()
            item.update(state)
        geo.resize_to_box([item for item, _state in job["states"]], job["box"], (nx0, ny0, nx1, ny1))
        if len(job["states"]) <= 20:
            self.selectionMoved.emit()

    def set_selection_box(self, x0, y0, x1, y1):
        """Moves and resizes whatever is selected so its box is exactly this (typed in the size boxes)."""
        if not self._sel:
            return
        old = self.selection_box()
        now = time.monotonic()
        marker = ("box", tuple(id(i) for i in self._sel))
        if not (self._last_edit and self._last_edit[0] == marker and now - self._last_edit[1] < 1.5):
            self._push_undo(touching=list(self._sel))
        self._last_edit = (marker, now)
        self._board_edited()
        geo.resize_to_box(self._sel, old, (x0, y0, x1, y1))
        self.changed.emit()
        self.selectionMoved.emit()
        self.update()

    def _is_selected(self, item):
        return any(item is s for s in self._sel)

    # ---- the eraser ----
    def _erase_along(self, a, b):
        """The eraser moved from a to b (or was pressed at a == b): every shape it touches on the way goes, so a quick
        sweep leaves no gaps. One pass over the board's boxes finds the few shapes near the path; only those are
        measured at each spot along it."""
        reach = self.ERASER_PX / self.zoom
        boxes = self._hit_boxes()
        lo_x, hi_x = min(a[0], b[0]) - reach, max(a[0], b[0]) + reach
        lo_y, hi_y = min(a[1], b[1]) - reach, max(a[1], b[1]) + reach
        near = [e for e in boxes if e[0] <= hi_x and e[2] >= lo_x and e[1] <= hi_y and e[3] >= lo_y]
        if not near:
            return
        steps = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / (reach / 2)))
        gone = set()
        for i in range(1, steps + 1):
            t = i / steps
            x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
            for x0, y0, x1, y1, item in near:
                if (id(item) not in gone and x0 - reach <= x <= x1 + reach and y0 - reach <= y <= y1 + reach
                        and geo.hit_item(item, x, y, reach)):
                    gone.add(id(item))
        if gone:
            self._take_away(gone, boxes)

    def _take_away(self, gone, boxes):
        """Removes these shapes (by id). A whole drag is one undo step, however far it goes. The list of boxes is
        kept up to date here, so the next move does not have to build it again."""
        job = self._erasing
        if not job["pushed"]:
            self._push_undo(touching=[])
            job["pushed"] = True
        for layer in self.doc["layers"]:
            if layer["visible"]:
                layer["items"] = [item for item in layer["items"] if id(item) not in gone]
        self._sel = [item for item in self._sel if id(item) not in gone]
        self._board_edited()
        self._hit_cache = ((self._edits, self._board_shape()), [e for e in boxes if id(e[4]) not in gone])
        self.changed.emit()

    # ---- what can be done with the selection ----
    def delete_selection(self):
        if not self._sel:
            return False
        self._push_undo(touching=[])
        for layer in self.doc["layers"]:
            layer["items"] = [i for i in layer["items"] if not self._is_selected(i)]
        self._sel = []
        self.changed.emit()
        self.update()
        return True

    def duplicate_selection(self):
        return bool(self._sel) and self.copy_selection() and self.paste_selection()

    @staticmethod
    def _reordered(items, chosen, how):
        """`items` with the chosen ones moved: "front"/"back" to the end/start, "forward"/"backward" past
        their neighbour. The chosen keep their order among themselves."""
        picked = [i for i in items if any(i is c for c in chosen)]
        if not picked:
            return items
        rest = [i for i in items if not any(i is c for c in chosen)]
        if how == "front":
            return rest + picked
        if how == "back":
            return picked + rest
        out = list(items)
        marks = [any(i is c for c in chosen) for i in out]
        order = range(len(out) - 2, -1, -1) if how == "forward" else range(1, len(out))
        for k in order:
            a, b = (k, k + 1) if how == "forward" else (k - 1, k)
            if marks[a] != marks[b] and marks[k]:
                out[a], out[b] = out[b], out[a]
                marks[a], marks[b] = marks[b], marks[a]
        return out

    def arrange(self, how):
        """Moves the selection in front of or behind the other shapes (how: front, back, forward, backward)."""
        if not self._sel:
            return False
        changed = False
        for layer in self.doc["layers"]:
            moved = self._reordered(layer["items"], self._sel, how)
            if any(a is not b for a, b in zip(moved, layer["items"])):
                changed = True
        if not changed:
            return False
        self._push_undo(touching=[])
        for layer in self.doc["layers"]:
            layer["items"] = self._reordered(layer["items"], self._sel, how)
        self.changed.emit()
        self.update()
        return True

    def nudge(self, dx, dy):
        """Moves the selection by this many screen pixels (so a tap moves it the same distance at any zoom)."""
        if not self._sel:
            return False
        self._apply_to_selection(lambda item: geo.translate(item, dx / self.zoom, dy / self.zoom), "nudge")
        self.changed.emit()
        self.selectionMoved.emit()
        return True

    def edit_text(self, item):
        """Changes a text shape's words (its box follows). One undo step."""
        text, ok = QInputDialog.getMultiLineText(self, "Text", "Text:", item.get("text", ""))
        if not ok or not text.strip() or text == item.get("text"):
            return False
        font = QFont()
        font.setPixelSize(max(4, int(item.get("size", 16))))
        box = QFontMetricsF(font).boundingRect(QRectF(0, 0, 10000, 10000), Qt.AlignLeft | Qt.AlignTop, text)
        self._push_undo(touching=[item])
        self._board_edited()
        item["text"], item["w"], item["h"] = text, box.width(), box.height()
        self.changed.emit()
        self.selectionMoved.emit()
        self.update()
        return True

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton and self.tool == "select":
            hit = self._item_at(self._to_world(e.position()))
            if hit is not None and hit["type"] == "text":
                self._sel = [hit]
                self.edit_text(hit)
                return
        super().mouseDoubleClickEvent(e)

    def original_size(self):
        """Puts each selected picture back to its own size, around its middle."""
        pictures = [i for i in self._sel if i["type"] == "image"]
        if not pictures:
            return False

        def reset(item):
            image = self._image(item["file"])
            if image.isNull():
                return
            cx, cy = item["a"][0] + item["w"] / 2, item["a"][1] + item["h"] / 2
            item["w"], item["h"] = float(image.width()), float(image.height())
            item["a"] = [cx - item["w"] / 2, cy - item["h"] / 2]
        self._push_undo(touching=pictures)
        self._board_edited()
        for item in pictures:
            reset(item)
        self.changed.emit()
        self.selectionMoved.emit()
        self.update()
        return True

    _arrival = None             # 0 to 1 while the ring that shows where a jump landed is growing

    def go_to(self, x, y, zoom=None):
        """Puts the board's middle on this point (and sets the zoom if one is given), with a ring that grows
        from it so the eye finds where it landed."""
        self._end_ghost()
        self.view["x"], self.view["y"] = float(x), float(y)
        if zoom is not None:
            self.set_zoom(zoom)
        self.changed.emit()
        self.update()
        from qt_ui import motion

        def step(value):
            self._arrival = value if value < 1.0 else None
            self.update()
        motion.stop(self.__dict__.get("_arrival_anim"))
        self._arrival_anim = motion.tween(self, 0.0, 1.0, 700, step)

    def zoom_to_selection(self):
        box = self.selection_box()
        if box is None:
            return self.fit_all()
        bw, bh = max(box[2] - box[0], 1.0), max(box[3] - box[1], 1.0)
        self.view["x"], self.view["y"] = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        self.set_zoom(0.8 * min(self.width() / bw, self.height() / bh))

    def _fill_at(self, w):
        target = next((i for i in self._visible_items_top_first() if geo.contains_fill(i, w[0], w[1])), None)
        if target is None:
            return
        self._push_undo(touching=[target])
        target["fill"] = self.prefs["fill"]
        self.changed.emit()
        self.update()

    def _add_text(self, w):
        text, ok = QInputDialog.getMultiLineText(self, "Text", "Text:")
        if not ok or not text.strip():
            return
        size = int(max(12, self.prefs["width"] * 5))
        font = QFont()
        font.setPixelSize(size)
        box = QFontMetricsF(font).boundingRect(QRectF(0, 0, 10000, 10000), Qt.AlignLeft | Qt.AlignTop, text)
        item = {"type": "text", "a": list(w), "w": box.width(), "h": box.height(), "text": text,
                "size": size, "stroke": self.prefs["stroke"]}
        self._commit(item)

    # ---- images ----------------------------------------------------------
    def insert_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Insert image", "", "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp)")
        names = [n for n in (scribe_store.store_image_file(p) for p in paths) if n]
        self._place_images(names)

    _shelf = None          # what was last copied or cut: (token, [items]); shared by every board

    def _selection_bounds(self, items):
        boxes = [self._bounds_of(i) for i in items]
        return (min(b[0] for b in boxes), min(b[1] for b in boxes),
                max(b[2] for b in boxes), max(b[3] for b in boxes))

    def copy_selection(self):
        """Remember the selected items exactly as they are (colour, width, fill, everything)."""
        if not self._sel:
            return False
        import copy
        import uuid
        token = "carmen-scribe:" + uuid.uuid4().hex
        ScribeCanvas._shelf = (token, [copy.deepcopy(i) for i in self._sel])
        QApplication.clipboard().setText(token)         # so a picture copied later wins over this
        return True

    def cut_selection(self):
        if not self.copy_selection():
            return False
        self._push_undo(touching=[])
        for layer in self.doc["layers"]:
            layer["items"] = [i for i in layer["items"] if not self._is_selected(i)]
        self._sel = []
        self.changed.emit()
        self.update()
        return True

    def paste_selection(self):
        """Put the copied items, unchanged, in the middle of the screen, and select them. The middle of
        the screen is the view's centre (view x/y is the world point under it). Pasting again in the same
        spot steps down and right so the copies do not hide each other."""
        shelf = ScribeCanvas._shelf
        if not shelf or QApplication.clipboard().text() != shelf[0]:
            return False
        import copy
        items = [copy.deepcopy(i) for i in shelf[1]]
        x0, y0, x1, y1 = self._selection_bounds(items)
        cx, cy = self.view["x"], self.view["y"]
        step = getattr(self, "_paste_step", None)
        count = step[1] + 1 if step and step[0] == (shelf[0], round(cx), round(cy)) else 0
        self._paste_step = ((shelf[0], round(cx), round(cy)), count)
        shift = count * 24 / self.zoom
        for item in items:
            geo.translate(item, cx - (x0 + x1) / 2 + shift, cy - (y0 + y1) / 2 + shift)
        self._push_undo(touching=[])
        self._active_items().extend(items)
        if self.tool != "select":
            self.set_tool("select")                    # so they can be dragged straight away
        self._sel = items
        self.changed.emit()
        self.update()
        return True

    def paste_image(self):
        image = QApplication.clipboard().image()
        if image.isNull():
            return False
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.WriteOnly)
        image.save(buffer, "PNG")
        name = scribe_store.store_image_bytes(bytes(data))
        if name:
            self._place_images([name])
        return bool(name)

    def _place_images(self, names, at=None):
        x, y = at or (self.view["x"], self.view["y"])
        added = []
        for name in names:
            image = self._image(name)
            if image.isNull():
                continue
            k = min(1.0, 400 / max(image.width(), image.height()))
            w, h = image.width() * k, image.height() * k
            added.append({"type": "image", "a": [x - w / 2, y - h / 2], "w": w, "h": h, "file": name})
            x, y = x + 30, y + 30
        if not added:
            return
        self._push_undo(touching=[])
        self._active_items().extend(added)
        self._sel = added
        self.changed.emit()
        self.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        names = [n for n in (scribe_store.store_image_file(p) for p in paths
                             if p.lower().endswith(scribe_store.IMAGE_EXTENSIONS)) if n]
        self._place_images(names, self._to_world(event.position()))

    # ---- export ----------------------------------------------------------
    def export_png(self, path):
        box = self._all_bounds()
        if box is None:
            return False
        margin = 40
        bw, bh = box[2] - box[0] + 2 * margin, box[3] - box[1] + 2 * margin
        scale = min(2.0, 8000 / max(bw, bh))
        image = QImage(max(1, int(bw * scale)), max(1, int(bh * scale)), QImage.Format_ARGB32_Premultiplied)
        image.fill(QColor(_BACKGROUNDS[self.prefs["background"]][0]))
        p = QPainter(image)
        p.setRenderHint(QPainter.Antialiasing, True)
        self._paint_scene(p, image.width(), image.height(), scale,
                          (box[0] + box[2]) / 2, (box[1] + box[3]) / 2, ui=False)
        p.end()
        return image.save(path)

    def clear_board(self):
        if not any(layer["items"] for layer in self.doc["layers"]):
            return
        self._push_undo(touching=[])
        for layer in self.doc["layers"]:
            layer["items"] = []
        self._sel = []
        self.changed.emit()
        self.update()

    # ---- mouse / keys ----------------------------------------------------
    def mousePressEvent(self, e):
        self.setFocus()
        scribe_store.set_pen_down(True)
        pos = e.position()
        mm = self._minimap_rect()
        if mm is not None and e.button() == Qt.LeftButton and mm.contains(pos):
            self._on_minimap = True
            self._minimap_jump(pos)
            return
        if e.button() == Qt.MiddleButton or (e.button() == Qt.LeftButton and (self._space or self.pan_mode)):
            self._pan = (pos, self.view["x"], self.view["y"])
            self._begin_ghost()
            self.setCursor(Qt.ClosedHandCursor)
            return
        if e.button() != Qt.LeftButton:
            return
        w = self._to_world(pos)
        tool = self.tool
        if tool != "select" and self._sel:
            self._sel = []         # drawing, or a click on the board, always drops any leftover selection
        if tool == "curve" and self._draft and self._phase == 1:
            self._draft["c"] = list(self._snap(w))
            self._commit(self._draft)
        elif tool == "freehand":
            self._draft = self._make("stroke", w)
            gc.disable()          # no collection pause mid-stroke; it is turned back on when the pen lifts
        elif tool in ("line", "arrow", "curve"):
            self._draft = self._make(tool, self._snap(w))
            self._phase = 0
        elif tool in ("rect", "circle"):
            self._draft = self._make(tool, self._snap(w))
        elif tool == "text":
            self._add_text(w)
        elif tool == "fill":
            self._fill_at(w)
        elif tool == "eraser":
            self._erasing = {"last": w, "pushed": False}
            self._erase_along(w, w)
        elif tool == "select":
            handle = self._handle_at(pos)
            if handle is not None:
                self._begin_resize(handle)
            else:
                self._select_press(w, e.modifiers())
        self.update()

    def _select_press(self, w, mods):
        hit = self._item_at(w)
        shift = bool(mods & Qt.ShiftModifier)
        if hit is not None:
            if self._is_selected(hit) and shift:
                self._sel = [s for s in self._sel if s is not hit]
                return
            if not self._is_selected(hit):
                self._sel = (self._sel if shift else []) + [hit]
            self._move_last = w
            self._moved = False
        else:
            if not shift:
                self._sel = []
            self._band = (w, w)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if getattr(self, "_on_minimap", False):
            self._minimap_jump(pos)
            return
        mm = self._minimap_rect()
        if mm is not None and mm.contains(pos) and not e.buttons():
            self.setCursor(Qt.PointingHandCursor)
        elif mm is not None and not e.buttons() and not self._pan:
            self._update_cursor()
        w = self._to_world(pos)
        self._cursor_world = w
        self.cursorMoved.emit(w[0], w[1])
        if not e.buttons() and not self._pan and self._draft is None:
            handle = self._handle_at(pos)
            if handle != self._hover_handle:
                self._hover_handle = handle
                if handle is not None:
                    self.setCursor(self._handle_cursor(handle))
                else:
                    self._update_cursor()
        if self._resizing is not None:
            self._resize_to(w, e.modifiers())
        elif self._erasing is not None:
            self._erase_along(self._erasing["last"], w)
            self._erasing["last"] = w
        elif self._pan:
            start, vx, vy = self._pan
            self.view["x"] = vx - (pos.x() - start.x()) / self.zoom
            self.view["y"] = vy - (pos.y() - start.y()) / self.zoom
            self.changed.emit()
        elif self._draft is not None:
            d = self._draft
            kind = d["type"]
            if kind == "stroke":
                last = d["pts"][-1]
                if math.hypot(w[0] - last[0], w[1] - last[1]) >= 1.2 / self.zoom and len(d["pts"]) < 4000:
                    d["pts"].append(list(w))
                    if not self.prefs["showGuides"]:     # guide lines reach the board's edge, where the cards'
                        self._update_around_stroke(d)   # shadows make a repaint redraw the whole window
                        return
            elif kind == "curve" and self._phase == 1:
                d["c"] = list(self._snap(w))
            else:
                end = list(self._end_point(kind, d["a"], w, e.modifiers()))
                d["b"] = end
                if kind == "curve":
                    d["c"] = [(d["a"][0] + end[0]) / 2, (d["a"][1] + end[1]) / 2]
        elif self._move_last is not None:
            dx, dy = w[0] - self._move_last[0], w[1] - self._move_last[1]
            if not self._moved:
                self._push_undo(touching=list(self._sel))
                self._moved = True
            self._board_edited()
            for item in self._sel:
                geo.translate(item, dx, dy)
            self._move_last = w
            if len(self._sel) <= 20:
                self.selectionMoved.emit()
        elif self._band:
            self._band = (self._band[0], w)
        elif not self.prefs["showGuides"] and self.prefs["tool"] != "eraser":
            return
        self.update()

    def leaveEvent(self, event):
        self.cursorLeft.emit()
        if self.prefs["tool"] == "eraser":
            self._cursor_world = None             # the eraser's ring goes with the pointer
            self.update()
        super().leaveEvent(event)

    def _update_around_stroke(self, d):
        """Repaint only the patch the newest piece of a freehand line can touch (and the minimap),
        not the whole board. The rulers never move while drawing, so they no longer force a full repaint."""
        pts = d["pts"][-4:]
        xs = [(x - self.view["x"]) * self.zoom + self.width() / 2 for x, _ in pts]
        ys = [(y - self.view["y"]) * self.zoom + self.height() / 2 for _, y in pts]
        pad = d["width"] * self.zoom + 10
        patch = QRectF(min(xs) - pad, min(ys) - pad, max(xs) - min(xs) + 2 * pad, max(ys) - min(ys) + 2 * pad)
        region = QRegion(patch.toAlignedRect())
        mm = self._minimap_rect()
        if mm is not None:
            region = region.united(QRegion(mm.adjusted(-4, -4, 4, 4).toAlignedRect()))
        self.update(region)

    def mouseReleaseEvent(self, e):
        scribe_store.set_pen_down(False)
        if getattr(self, "_on_minimap", False):
            self._on_minimap = False
            return
        if self._pan:
            self._pan = None
            self._end_ghost()
            self._update_cursor()
            return
        if e.button() != Qt.LeftButton:
            return
        if self._erasing is not None:
            self._erasing = None
            self.update()
            return
        if self._resizing is not None:
            moved = self._resizing["pushed"]
            self._resizing = None
            if moved:
                self.changed.emit()
                self.selectionMoved.emit()
            self.update()
            return
        d = self._draft
        if d is not None:
            kind = d["type"]
            if kind == "stroke":
                self._commit(d)
            elif kind == "curve":
                if d["a"] == d["b"]:
                    self._cancel_draft()
                else:
                    self._phase = 1
            elif d["a"] == d["b"]:
                self._cancel_draft()
            else:
                self._commit(d)
        elif self._move_last is not None:
            self._move_last = None
            if self._moved:
                self.changed.emit()
                self.selectionMoved.emit()
        elif self._band:
            (ax, ay), (bx, by) = self._band
            box = QRectF(QPointF(ax, ay), QPointF(bx, by)).normalized()
            for item in self._visible_items_top_first():
                x0, y0, x1, y1 = geo.bounds(item)
                if box.intersects(QRectF(x0, y0, x1 - x0, y1 - y0)) and not self._is_selected(item):
                    self._sel.append(item)
            self._band = None
            self.selectionChanged.emit()
        self.update()

    def wheelEvent(self, e):
        self._begin_ghost()             # a quick run of wheel ticks scales one picture; the real drawing follows
        if self._ghost is not None:
            timer = self.__dict__.get("_settle")
            if timer is None:
                timer = self._settle = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(140)
                timer.timeout.connect(self._end_ghost)
            timer.start()
        self.set_zoom(self.zoom * 1.1 ** (e.angleDelta().y() / 120), e.position())

    def keyPressEvent(self, e):
        key, text = e.key(), e.text()
        ctrl = bool(e.modifiers() & Qt.ControlModifier)
        if key == Qt.Key_Space and not e.isAutoRepeat():
            self._space = True
            self._update_cursor()
        elif ctrl and key == Qt.Key_A:
            if self.tool != "select":
                self.set_tool("select")
            self._sel = [i for i in self._visible_items_top_first()]
            self.update()
        elif ctrl and key == Qt.Key_C:
            self.copy_selection()
        elif ctrl and key == Qt.Key_X:
            self.cut_selection()
        elif ctrl and key == Qt.Key_D:
            if self.copy_selection():
                self.paste_selection()
        elif ctrl and key == Qt.Key_V:
            if not self.paste_selection():
                self.paste_image()
        elif key in (Qt.Key_Delete, Qt.Key_Backspace) and self._sel:
            self.delete_selection()
        elif key in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down) and self._sel:
            step = 10 if e.modifiers() & Qt.ShiftModifier else 1            # screen pixels; Shift for a bigger step
            self.nudge({Qt.Key_Left: -step, Qt.Key_Right: step}.get(key, 0),
                       {Qt.Key_Up: -step, Qt.Key_Down: step}.get(key, 0))
        elif ctrl and key in (Qt.Key_BracketRight, Qt.Key_BraceRight, Qt.Key_BracketLeft, Qt.Key_BraceLeft):
            toward_front = key in (Qt.Key_BracketRight, Qt.Key_BraceRight)
            whole = bool(e.modifiers() & Qt.ShiftModifier)                  # Ctrl+Shift+] all the way, Ctrl+] one step
            self.arrange(("front" if whole else "forward") if toward_front else ("back" if whole else "backward"))
        elif ctrl and key == Qt.Key_0:
            self.set_zoom(1.0)
        elif key in (Qt.Key_Plus, Qt.Key_Equal) or (ctrl and key == Qt.Key_Equal):
            self.zoom_by(1.25)
        elif key == Qt.Key_Minus:
            self.zoom_by(1 / 1.25)
        elif key == Qt.Key_Exclam or (key == Qt.Key_1 and e.modifiers() & Qt.ShiftModifier):
            self.fit_all()
        elif key == Qt.Key_At or (key == Qt.Key_2 and e.modifiers() & Qt.ShiftModifier):
            self.zoom_to_selection()
        elif key in (Qt.Key_Return, Qt.Key_Enter) and len(self._sel) == 1 and self._sel[0]["type"] == "text":
            self.edit_text(self._sel[0])
        elif key == Qt.Key_M and not ctrl:
            self._minimap_on = not self._minimap_on
            self.update()
        elif key == Qt.Key_Escape:
            self._sel = []
            self._cancel_draft()
        elif text.lower() in _TOOL_KEYS and not ctrl:
            self.set_tool(_TOOL_KEYS[text.lower()])
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space = False
            self._update_cursor()
        else:
            super().keyReleaseEvent(e)


# (key, name, hotkey) -- in the order the tool rail shows them, grouped by what they do.
def _keys(text):
    """Shortcut names as this computer shows them: Qt's "Ctrl" is the Command key on a Mac."""
    if sys.platform != "darwin":
        return text
    return text.replace("Ctrl+Shift+", "⇧⌘").replace("Ctrl+", "⌘")


_TOOLS = [
    ("select", "Select", "V"), ("freehand", "Freehand", "P"), ("line", "Line", "L"),
    ("curve", "Curve", "C"), ("arrow", "Arrow", "A"),
    None,
    ("rect", "Rectangle", "R"), ("circle", "Circle", "O"),
    None,
    ("text", "Text", "T"), ("fill", "Fill", "F"), ("eraser", "Eraser", "E"), ("insert", "Insert image", _keys("Ctrl+V")),
]

# What each control does: shown when the pointer rests on it.
# Hover text is a name and its key, never help text.
TOOL_HELP = collections.defaultdict(str)
HELP = collections.defaultdict(str, {"undo": _keys("Undo  (Ctrl+Z)"), "redo": _keys("Redo  (Ctrl+Y)")})

SCRIBE_INK = "#1F2328"
_QUICK_COLORS = ["#000000", "#E03131", "#F08C00", "#FAB005", "#2F9E44", "#1971C2", "#7048E8", "#FFFFFF"]

# Scoped to this tab's own columns (never the whole tab): dialogs parented to the tab
# (New, Text, colour picker) would inherit the dark label colour and show blank on a
# dark dialog background.
_STYLE = """
QFrame#ScribeCard { background: #FFFFFF; border: 1px solid #E6E9EF; border-radius: 16px; }
QLabel { color: #1F2328; background: transparent; }
QLabel[scribe="heading"] { color: #667085; font-size: 14px; font-weight: 700; }
QLabel[scribe="muted"] { color: #667085; font-size: 14px; }
QCheckBox { color: #1F2328; spacing: 8px; font-size: 14px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1.5px solid #B8BFCC; border-radius: 5px; background: #FFFFFF; }
QCheckBox::indicator:hover { border-color: #2F9E44; }
QCheckBox::indicator:checked { background: #2F9E44; border-color: #2F9E44; image: url(@CHECK@); }
QListWidget::indicator { width: 16px; height: 16px; border: 1.5px solid #B8BFCC; border-radius: 5px; background: #FFFFFF; }
QListWidget::indicator:checked { background: #2F9E44; border-color: #2F9E44; image: url(@CHECK@); }
QMenu::indicator:checked { image: url(@CHECK@); }
QPushButton { color: #1F2328; background: #F2F4F7; border: none; border-radius: 10px; padding: 6px 10px;
    font-size: 14px; font-weight: 600; }
QPushButton:hover { background: #E7EAF0; }
QPushButton:checked { background: #1F2328; color: #FFFFFF; }
QPushButton[scribe="tool"] { background: transparent; border-radius: 12px; padding: 0; }
QPushButton[scribe="tool"]:hover { background: #EEF0F4; }
QPushButton[scribe="tool"]:checked { background: #1F2328; }
QPushButton[scribe="ghost"] { background: transparent; color: #667085; }
QPushButton[scribe="ghost"]:hover { background: #EEF0F4; color: #1F2328; }
QPushButton[scribe="danger"] { color: #B42318; background: #FEF3F2; }
QPushButton[scribe="danger"]:hover { background: #FEE4E2; }
QToolButton { color: #1F2328; background: #F2F4F7; border: none; border-radius: 10px; padding: 6px 10px;
    font-size: 14px; font-weight: 600; }
QToolButton:hover { background: #E7EAF0; }
QToolButton::menu-indicator { image: none; }
QComboBox, QSpinBox, QDoubleSpinBox { background: #F7F8FA; color: #1F2328; border: 1px solid #E6E9EF; border-radius: 9px;
    padding: 3px 8px; font-size: 14px; }
QListWidget { background: #F7F8FA; color: #1F2328; border: 1px solid #E6E9EF; border-radius: 10px;
    padding: 3px; font-size: 14px; }
QListWidget::item { padding: 4px 6px; border-radius: 6px; }
QListWidget::item:selected { background: #1F2328; color: #FFFFFF; }
QSlider::groove:horizontal { height: 4px; background: #E1E5EC; border-radius: 2px; }
QSlider::handle:horizontal { width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: #1F2328; }
QSlider::sub-page:horizontal { background: #1F2328; border-radius: 2px; }
"""


def _tool_pixmap(key, color):
    """A 24px line icon for a tool, drawn here so it is crisp at any scale."""
    ratio = 2
    pix = QPixmap(24 * ratio, 24 * ratio)
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if key == "select":
        dash = QPen(QColor(color), 1.6, Qt.DashLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(dash)
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 3, 3)
        p.setPen(pen)
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(12, 12), 1.8, 1.8)
    elif key == "freehand":
        path = QPainterPath(QPointF(3.5, 15))
        path.cubicTo(7, 4, 10, 4, 12, 12)
        path.cubicTo(14, 20, 17, 20, 20.5, 9)
        p.drawPath(path)
    elif key == "line":
        p.drawLine(QPointF(5, 19), QPointF(19, 5))
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(5, 19), 1.6, 1.6)
        p.drawEllipse(QPointF(19, 5), 1.6, 1.6)
    elif key == "curve":
        path = QPainterPath(QPointF(4.5, 18))
        path.quadTo(QPointF(5, 5), QPointF(19.5, 6))
        p.drawPath(path)
    elif key == "arrow":
        p.drawLine(QPointF(5, 19), QPointF(19, 5))
        p.drawLine(QPointF(19, 5), QPointF(11, 5.6))
        p.drawLine(QPointF(19, 5), QPointF(18.4, 13))
    elif key == "rect":
        p.drawRoundedRect(QRectF(4, 6, 16, 12), 2.5, 2.5)
    elif key == "circle":
        p.drawEllipse(QPointF(12, 12), 8, 8)
    elif key == "text":
        p.drawLine(QPointF(6, 6.5), QPointF(18, 6.5))
        p.drawLine(QPointF(12, 6.5), QPointF(12, 19))
        p.drawLine(QPointF(9.5, 19), QPointF(14.5, 19))
    elif key == "fill":
        bucket = QPainterPath(QPointF(5, 12))
        bucket.lineTo(11, 5.5)
        bucket.lineTo(18, 12.5)
        bucket.lineTo(12, 18.5)
        bucket.closeSubpath()
        p.drawPath(bucket)
        p.setBrush(QColor(color))
        drop = QPainterPath(QPointF(20, 15))
        drop.cubicTo(18.2, 17.6, 18.2, 19.8, 20, 19.8)
        drop.cubicTo(21.8, 19.8, 21.8, 17.6, 20, 15)
        p.drawPath(drop)
    elif key == "eraser":
        block = QPainterPath(QPointF(4.5, 14.5))
        block.lineTo(13, 6)
        block.quadTo(14.5, 4.8, 16, 6.2)
        block.lineTo(19.2, 9.4)
        block.quadTo(20.4, 10.9, 19.2, 12.3)
        block.lineTo(12, 19.5)
        block.lineTo(8, 19.5)
        block.closeSubpath()
        p.drawPath(block)
        p.drawLine(QPointF(9.2, 10.2), QPointF(15.3, 16.3))
        p.drawLine(QPointF(12.5, 19.5), QPointF(20, 19.5))
    elif key == "insert":
        p.drawRoundedRect(QRectF(4, 5, 16, 14), 2.5, 2.5)
        p.drawEllipse(QPointF(9, 10), 1.5, 1.5)
        mountain = QPainterPath(QPointF(5, 17.5))
        mountain.lineTo(10.5, 12.5)
        mountain.lineTo(14, 16)
        mountain.lineTo(16.5, 13.5)
        mountain.lineTo(19.5, 17)
        p.drawPath(mountain)
    p.end()
    return pix


def _tool_icon(key):
    icon = QIcon()
    icon.addPixmap(_tool_pixmap(key, SCRIBE_INK), QIcon.Normal, QIcon.Off)
    icon.addPixmap(_tool_pixmap(key, "#FFFFFF"), QIcon.Normal, QIcon.On)
    return icon


class _ColorWell(QWidget):
    """Line and fill in one picture: a ring (the line colour) over a disc (the fill). Click the
    ring or the disc to pick that colour."""

    strokeClicked = Signal()
    fillClicked = Signal()

    def __init__(self, stroke, fill):
        super().__init__()
        self.stroke = stroke
        self.fill = fill
        self.setFixedSize(68, 68)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(HELP["colour_well"])

    def set_colors(self, stroke=None, fill=None, set_fill=False):
        if stroke is not None:
            self.stroke = stroke
        if set_fill or fill is not None:
            self.fill = fill
        self.update()

    _STROKE_CENTER = QPointF(24, 24)
    _FILL_CENTER = QPointF(44, 44)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        # fill disc (behind)
        rect = QRectF(self._FILL_CENTER.x() - 18, self._FILL_CENTER.y() - 18, 36, 36)
        p.setPen(QPen(QColor("#C9CED8"), 1))
        if self.fill:
            p.setBrush(QColor(self.fill))
            p.drawEllipse(rect)
        else:
            p.setBrush(QColor("#FFFFFF"))
            p.drawEllipse(rect)
            p.setPen(QPen(QColor("#D33"), 2, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(rect.left() + 7, rect.bottom() - 7), QPointF(rect.right() - 7, rect.top() + 7))
        # line ring (in front), with a white gap around it so it reads over the disc
        ring = QRectF(self._STROKE_CENTER.x() - 17, self._STROKE_CENTER.y() - 17, 34, 34)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#FFFFFF"), 13))
        p.drawEllipse(ring)
        p.setPen(QPen(QColor(self.stroke), 9))
        p.drawEllipse(ring)
        p.setPen(QPen(QColor("#C9CED8"), 1))
        p.drawEllipse(ring.adjusted(-4.5, -4.5, 4.5, 4.5))
        p.drawEllipse(ring.adjusted(4.5, 4.5, -4.5, -4.5))

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        near_ring = abs(math.hypot(pos.x() - self._STROKE_CENTER.x(), pos.y() - self._STROKE_CENTER.y()) - 17) <= 8
        if near_ring:
            self.strokeClicked.emit()
        elif math.hypot(pos.x() - self._FILL_CENTER.x(), pos.y() - self._FILL_CENTER.y()) <= 18:
            self.fillClicked.emit()
        else:
            self.strokeClicked.emit()


class _ColorDot(QPushButton):
    """A quick colour: left-click sets the line, right-click the fill. The current line colour wears a ring."""

    picked = Signal(str)
    pickedFill = Signal(str)

    def __init__(self, color):
        super().__init__()
        self._color = color
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.NoContextMenu)
        self.clicked.connect(lambda: self.picked.emit(self._color))

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.pickedFill.emit(self._color)
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        center = QPointF(self.width() / 2, self.height() / 2)
        if self.isChecked():
            p.setPen(QPen(QColor(SCRIBE_INK), 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(center, 10, 10)
        p.setPen(QPen(QColor("#C9CED8"), 1))
        p.setBrush(QColor(self._color))
        p.drawEllipse(center, 7.5 if self.isChecked() else 9, 7.5 if self.isChecked() else 9)


class _StrokePreview(QWidget):
    """A sample line in the current colour, width, dash and caps -- what you draw next looks like this."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(46)
        self._style = ("#000000", 4, False, True)

    def set_style(self, color, width, dashed, rounded):
        self._style = (color, width, dashed, rounded)
        self.update()

    def paintEvent(self, _event):
        color, width, dashed, rounded = self._style
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#F7F8FA"))
        p.drawRoundedRect(QRectF(self.rect()), 10, 10)
        pen = QPen(QColor(color), max(1.0, min(float(width), 22.0)))
        pen.setCapStyle(Qt.RoundCap if rounded else Qt.FlatCap)
        pen.setJoinStyle(Qt.RoundJoin if rounded else Qt.MiterJoin)
        if dashed:
            pen.setStyle(Qt.DashLine)
        p.setPen(pen)
        path = QPainterPath(QPointF(18, self.height() / 2 + 8))
        path.cubicTo(self.width() * 0.35, self.height() / 2 - 20, self.width() * 0.6, self.height() / 2 + 20,
                     self.width() - 18, self.height() / 2 - 8)
        p.drawPath(path)


class _PaperPicker(QWidget):
    """The papers as a grid of small pages. Each is drawn whole (its pattern starts and ends on a line, so
    nothing looks cut off) with its name under it. The chosen one wears a ring and a tick, and the ring
    fades from one page to the next. Arrow keys move through them."""
    picked = Signal(str)
    TILE_H, LABEL_H, GAP, RADIUS, COLUMNS = 54, 20, 10, 10, 2
    CELL = 8.0                 # the size of one square on a page, give or take what it takes to fit whole

    def __init__(self, keys, current):
        super().__init__()
        self._keys = list(keys)
        self._current = current if current in self._keys else (self._keys[0] if self._keys else None)
        self._previous = None
        self._fade = 1.0                       # 0 to 1: the ring arriving on the chosen page
        self._hover = None
        self._anim = None
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        rows = -(-len(self._keys) // self.COLUMNS)
        self.setFixedHeight(rows * (self.TILE_H + self.LABEL_H + self.GAP) - self.GAP + 8)
        self.setMinimumWidth(120)

    def current(self):
        return self._current

    def set_current(self, key, animate=True):
        if key not in self._keys or key == self._current:
            return
        self._previous, self._current = self._current, key
        from qt_ui import motion
        motion.stop(self._anim)

        def step(value):
            self._fade = value
            self.update()
        self._fade = 0.0
        self._anim = motion.tween(self, 0.0, 1.0, motion.FAST_MS if hasattr(motion, "FAST_MS") else 220, step)
        if not animate:
            motion.stop(self._anim)
            self._fade = 1.0
            self.update()

    # ---- geometry ----
    def _tile(self, index):
        width = (self.width() - self.GAP * (self.COLUMNS - 1)) / self.COLUMNS
        col, row = index % self.COLUMNS, index // self.COLUMNS
        return QRectF(col * (width + self.GAP) + 0.5, 4 + row * (self.TILE_H + self.LABEL_H + self.GAP) + 0.5,
                      width - 1, self.TILE_H)

    def _index_at(self, pos):
        for index in range(len(self._keys)):
            if self._tile(index).adjusted(-3, -3, 3, self.LABEL_H).contains(pos):
                return index
        return None

    # ---- input ----
    def mouseMoveEvent(self, event):
        index = self._index_at(event.position())
        if index != self._hover:
            self._hover = index
            self.update()

    def leaveEvent(self, event):
        self._hover = None
        self.update()

    def mousePressEvent(self, event):
        index = self._index_at(event.position())
        if index is not None and event.button() == Qt.LeftButton:
            self.picked.emit(self._keys[index])

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -self.COLUMNS, Qt.Key_Down: self.COLUMNS}.get(event.key())
        if step is None or self._current is None:
            super().keyPressEvent(event)
            return
        target = self._keys.index(self._current) + step
        if 0 <= target < len(self._keys):
            self.picked.emit(self._keys[target])

    # ---- painting ----
    def _paint_page(self, p, key, rect):
        """One page, drawn whole: the squares are made to fit the tile exactly, so the pattern begins and ends on a line."""
        paper, minor, major, dark = _BACKGROUNDS[key]
        path = QPainterPath()
        path.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        p.save()
        p.setClipPath(path)
        p.fillRect(rect, QColor(paper))
        if minor is not None:
            cols = max(4, round(rect.width() / self.CELL))
            rows = max(3, round(rect.height() / self.CELL))
            dx, dy = rect.width() / cols, rect.height() / rows
            if key == "dots":
                p.setPen(QPen(QColor(minor), 2.2, Qt.SolidLine, Qt.RoundCap))
                for i in range(1, cols):
                    for j in range(1, rows):
                        p.drawPoint(QPointF(rect.left() + i * dx, rect.top() + j * dy))
            elif key == "lined":
                p.setPen(QPen(QColor(minor), 1))
                for j in range(1, rows):
                    p.drawLine(QPointF(rect.left(), rect.top() + j * dy), QPointF(rect.right(), rect.top() + j * dy))
                p.setPen(QPen(QColor("#E8A0A0"), 1))                     # the margin line of a notebook
                p.drawLine(QPointF(rect.left() + 3 * dx, rect.top()), QPointF(rect.left() + 3 * dx, rect.bottom()))
            else:
                for i in range(1, cols):
                    p.setPen(QPen(QColor(major if major and i % 5 == 0 else minor), 1))
                    p.drawLine(QPointF(rect.left() + i * dx, rect.top()), QPointF(rect.left() + i * dx, rect.bottom()))
                for j in range(1, rows):
                    p.setPen(QPen(QColor(major if major and j % 5 == 0 else minor), 1))
                    p.drawLine(QPointF(rect.left(), rect.top() + j * dy), QPointF(rect.right(), rect.top() + j * dy))
        p.restore()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        label_font = QFont(self.font())
        label_font.setPixelSize(14)
        for index, key in enumerate(self._keys):
            rect = self._tile(index)
            hover = index == self._hover
            lift = -1.0 if hover else 0.0
            rect = rect.translated(0, lift)
            ring = 1.0 if key == self._current and self._fade >= 1 else (
                self._fade if key == self._current else (1 - self._fade if key == self._previous else 0.0))
            chosen = key == self._current
            # a soft shadow under the page
            p.setPen(Qt.NoPen)
            for grow, alpha in ((4, 10), (2, 16)):
                p.setBrush(QColor(20, 24, 40, alpha + (8 if hover else 0)))
                p.drawRoundedRect(rect.adjusted(-grow * 0.3, grow * 0.3, grow * 0.3, grow), self.RADIUS, self.RADIUS)
            self._paint_page(p, key, rect)
            dark = _BACKGROUNDS[key][3]
            edge = QColor(255, 255, 255, 70) if dark else QColor(31, 35, 40, 60 if not hover else 110)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(edge, 1))
            p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
            if ring > 0.01:                                   # the ring: glow outside, ink edge, tick in the corner
                halo = QColor(59, 130, 246, int(60 * ring))
                p.setPen(QPen(halo, 3))
                p.drawRoundedRect(rect.adjusted(-2.5, -2.5, 2.5, 2.5), self.RADIUS + 2.5, self.RADIUS + 2.5)
                ink = QColor(SCRIBE_INK)
                ink.setAlphaF(ring)
                p.setPen(QPen(ink, 2))
                p.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
                badge = QPointF(rect.right() - 11, rect.top() + 11)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(31, 35, 40, int(235 * ring)))
                p.drawEllipse(badge, 7.5 * (0.6 + 0.4 * ring), 7.5 * (0.6 + 0.4 * ring))
                p.setPen(QPen(QColor(255, 255, 255, int(255 * ring)), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawPolyline([QPointF(badge.x() - 3.2, badge.y() + 0.2), QPointF(badge.x() - 0.8, badge.y() + 2.6),
                                QPointF(badge.x() + 3.4, badge.y() - 2.4)])
            font = QFont(label_font)
            font.setBold(chosen)
            p.setFont(font)
            p.setPen(QColor(SCRIBE_INK) if chosen or hover else QColor("#5B6472"))
            p.drawText(QRectF(rect.left(), rect.bottom() + 3, rect.width(), self.LABEL_H - 3),
                       Qt.AlignHCenter | Qt.AlignVCenter, BACKGROUND_LABELS.get(key, key.title()))
        if self.hasFocus():
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(59, 130, 246, 140), 1.5, Qt.DotLine))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)


class _GoToPopup(QWidget):
    """Type where to go: a point on the board (and a zoom), or jump to the middle of the selection, the
    origin, or everything. Enter goes; Esc closes."""

    def __init__(self, canvas, anchor):
        super().__init__(anchor.window(), Qt.Popup)
        self._canvas = canvas
        self.setStyleSheet(_STYLE + "QWidget#GoTo { background: #FFFFFF; border: 1px solid #D5DAE3; border-radius: 14px; }")
        self.setObjectName("GoTo")
        self.setAttribute(Qt.WA_StyledBackground, True)
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 14, 14)
        box.setSpacing(8)
        title = QLabel("Go to")
        title.setProperty("scribe", "heading")
        box.addWidget(title)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.fields = {}
        for row, (key, label, low, high, value, suffix) in enumerate((
                ("x", "X", -1e9, 1e9, canvas.view["x"], ""), ("y", "Y", -1e9, 1e9, canvas.view["y"], ""),
                ("zoom", "Zoom", 0.0001, 6400.0, canvas.zoom * 100, " %"))):
            caption = QLabel(label)
            caption.setProperty("scribe", "muted")
            field = QDoubleSpinBox()
            field.setRange(low, high)
            field.setDecimals(1 if key != "zoom" else 2)
            field.setGroupSeparatorShown(True)
            field.setButtonSymbols(QAbstractSpinBox.NoButtons)
            field.setSuffix(suffix)
            field.setValue(value)
            field.setMinimumWidth(150)
            field.setKeyboardTracking(False)
            self.fields[key] = field
            grid.addWidget(caption, row, 0)
            grid.addWidget(field, row, 1)
        box.addLayout(grid)
        self.keep_zoom = QCheckBox("Keep my zoom")
        self.keep_zoom.setChecked(True)
        box.addWidget(self.keep_zoom)
        row = QHBoxLayout()
        row.setSpacing(6)
        shortcuts = (("Origin", "Go to 0, 0", self._origin), ("Selection", "Centre on what is selected", self._selection),
                     ("Everything", "Fit the whole board", self._everything))
        self.buttons = {}
        for text, tip, fn in shortcuts:
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setFixedHeight(28)
            button.clicked.connect(lambda _=False, f=fn: f())
            self.buttons[text] = button
            row.addWidget(button)
        self.buttons["Selection"].setEnabled(bool(canvas._sel))
        box.addLayout(row)
        go = QPushButton("Go")
        go.setDefault(True)
        go.setFixedHeight(32)
        go.setStyleSheet("QPushButton { background: #1F2328; color: #FFFFFF; } QPushButton:hover { background: #343A42; }")
        go.clicked.connect(self.go)
        box.addWidget(go)
        self.go_button = go
        for field in self.fields.values():
            field.lineEdit().returnPressed.connect(self.go)
        self.adjustSize()
        point = anchor.mapToGlobal(anchor.rect().bottomLeft())
        self.move(point.x(), point.y() + 6)
        self.fields["x"].setFocus()
        self.fields["x"].selectAll()

    def go(self):
        zoom = None if self.keep_zoom.isChecked() else self.fields["zoom"].value() / 100
        self._canvas.go_to(self.fields["x"].value(), self.fields["y"].value(), zoom)
        self.close()

    def _origin(self):
        self.fields["x"].setValue(0.0)
        self.fields["y"].setValue(0.0)
        self.go()

    def _selection(self):
        box = self._canvas.selection_box()
        if box is not None:
            self.fields["x"].setValue((box[0] + box[2]) / 2)
            self.fields["y"].setValue((box[1] + box[3]) / 2)
            self.go()

    def _everything(self):
        self.close()
        self._canvas.fit_all()


class ScribeTab(QWidget):
    _saved_now = Signal()           # a background save finished
    _remote_arrived = Signal()      # emitted from the sync thread; handled on the GUI thread

    def __init__(self):
        super().__init__()
        self._dirty = False
        self._saver = None           # the thread writing the board right now, if any
        self._save_failed = False
        self._remote_arrived.connect(self._reload_shared)
        self._saved_now.connect(self._after_background_save)
        scribe_store.add_remote_listener(self._remote_arrived.emit)
        self.canvas = ScribeCanvas(scribe_store.load())
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._flush_in_background)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)
        layout.addWidget(self._build_left(), 0, Qt.AlignTop)
        center = QVBoxLayout()
        center.setSpacing(10)
        center.addWidget(self._build_topbar())
        center.addWidget(self._build_canvas_card(), 1)
        layout.addLayout(center, 1)
        self._root_layout = layout
        try:
            self._options_hidden = bool(config.load_config().get("scribeOptionsHidden", False))
        except Exception:
            self._options_hidden = False
        self._side = QScrollArea()                   # the options card: scrolls when the window is short
        self._side.setWidgetResizable(True)
        self._side.setFrameShape(QFrame.NoFrame)
        self._side.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._side.setFixedWidth(240)
        self._side.setStyleSheet("QScrollArea{background:transparent;border:none;}"
                                 "QScrollArea > QWidget > QWidget{background:transparent;}")
        self._side.setWidget(self._build_right())
        layout.addWidget(self._side)

        self.canvas.changed.connect(self._schedule_save)
        self.canvas.changed.connect(self._refresh_preview)
        self.canvas.changed.connect(self._sync_quick_dots)
        self.canvas.zoomChanged.connect(self._show_zoom)
        self.canvas.toolChanged.connect(self._show_tool)
        self.canvas.layersChanged.connect(self._refresh_layers)
        self._show_view_place()
        self._show_zoom(self.canvas.zoom)
        self._show_tool(self.canvas.tool)
        self._refresh_layers()
        self._show_saved(True)

        for keys, fn in (("Ctrl+Z", self.canvas.undo), ("Ctrl+Y", self.canvas.redo),
                         ("Ctrl+Shift+Z", self.canvas.redo), ("Ctrl+G", self._open_go_to)):
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(fn)
        app = QApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.flush)

    # ---- saving ----------------------------------------------------------
    def _schedule_save(self):
        self._dirty = True
        self._show_saved(False)
        self._save_timer.start()

    def _copy_for_saving(self):
        """The board as it is now, cheap to copy (point lists are only ever replaced, never edited), so a
        thread can write it while drawing carries on."""
        doc = self.canvas.doc
        copied = {key: (value if key == "layers" else copy.deepcopy(value)) for key, value in doc.items()}
        copied["layers"] = [dict(layer, items=[dict(item) for item in layer["items"]]) for layer in doc["layers"]]
        return copied

    def _write(self, doc):
        try:
            scribe_store.save(doc, trusted=True)
        except OSError:
            self._save_failed = True   # stays dirty; the next change (or quit) tries again

    def _flush_in_background(self):
        """Saving a big board takes a few hundred ms; on the UI thread that froze the pen mid-stroke."""
        if not self._dirty:
            return
        if (self._saver is not None and self._saver.is_alive()) or scribe_store.pen_is_down():
            self._save_timer.start()               # one write at a time, and never under a stroke; try again shortly
            return
        doc = self._copy_for_saving()
        self._dirty = False
        self._save_failed = False
        self._saver = threading.Thread(target=self._write_and_mark, args=(doc,), daemon=True)
        self._saver.start()

    def _write_and_mark(self, doc):
        self._write(doc)
        if self._save_failed:
            self._dirty = True
        else:
            self._saved_now.emit()

    def flush(self):
        """Save now and wait for it (leaving the tab, quitting)."""
        if self._saver is not None:
            self._saver.join()
        if self._save_failed:
            self._dirty = True
            self._save_failed = False
        if not self._dirty:
            return
        try:
            scribe_store.save(self.canvas.doc, trusted=True)
            self._dirty = False
            self._show_saved(True)
        except OSError:
            pass  # stays dirty; the next change (or quit) tries again

    def _after_background_save(self):
        if not self._dirty:
            self._show_saved(True)

    def _reload_shared(self):
        """The other computer's drawing (or its images) arrived. Anything not yet saved here
        wins for now and is shared by the next save."""
        if self._dirty:
            return
        fresh = scribe_store.load()
        canvas = self.canvas
        canvas.doc["layers"] = fresh["layers"]
        canvas.doc["activeLayer"] = min(canvas.doc["activeLayer"], len(fresh["layers"]) - 1)
        canvas._images.clear()
        canvas._bbox_cache.clear()
        canvas._undo.clear()
        canvas._redo.clear()
        canvas._sel = []
        canvas._board_edited()
        canvas._draft = None
        canvas.layersChanged.emit()
        canvas.update()

    def _show_saved(self, saved):
        if getattr(self, "_shown_saved", None) is saved:
            return                      # restyling on every pan move was costing frames
        self._shown_saved = saved
        self._saved_label.setText("Saved" if saved else "Saving…")
        self._saved_dot.setStyleSheet(
            f"background: {'#2F9E44' if saved else '#F08C00'}; border-radius: 4px;")

    # ---- small windows -----------------------------------------------------
    _SIDE_BELOW = 1060       # content width under which the options card becomes a popup
    _COMPACT_BELOW = 820     # ...and under which the top bar drops its least useful bits

    def minimumSizeHint(self):
        # What the pieces need only holds at full width; narrower, they fold away (below), so the tab
        # can shrink to this instead of forcing a sideways scroll.
        return QSize(600, 420)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = event.size().width()
        self._relayout_side(width < self._SIDE_BELOW)
        compact = width < self._COMPACT_BELOW
        for widget in (self._topbar_title, self._saved_label, self._pan_button, self._reset_button,
                       self._coords_button):
            widget.setVisible(not compact)

    def _relayout_side(self, narrow):
        if narrow == getattr(self, "_side_narrow", None):
            return
        self._side_narrow = narrow
        side = self._side
        if narrow:
            self._root_layout.removeWidget(side)
            side.hide()
            side.setParent(self)
            side.hide()
        else:
            side.setWindowFlags(Qt.Widget)
            self._root_layout.addWidget(side)
            side.setMaximumHeight(16777215)
            side.setVisible(not self._options_hidden)
        self._label_options_button()

    def _label_options_button(self):
        narrow = bool(getattr(self, "_side_narrow", False))
        if narrow:
            text, tip = "Options", "Options"
        elif self._options_hidden:
            text, tip = "Show options", "Show options"
        else:
            text, tip = "Hide options", "Hide options"
        self._options_button.setText(text)
        self._options_button.setToolTip(tip)

    def _toggle_options(self):
        """The Options button: a popup when the card has no room beside the board, otherwise it hides or
        shows the card (and remembers which)."""
        if getattr(self, "_side_narrow", False):
            self._show_options_popup()
            return
        self._options_hidden = not self._options_hidden
        self._side.setVisible(not self._options_hidden)
        self._label_options_button()
        hidden = self._options_hidden
        config.update_config(lambda cfg: cfg.update(scribeOptionsHidden=hidden))

    def _show_options_popup(self):
        side = self._side
        if side.isVisible():
            self._close_options_popup()
            return
        if time.monotonic() - getattr(self, "_options_closed_at", 0.0) < 0.35:
            return                      # the same click that just closed it (on the Options button) must not reopen it
        side.setParent(self, Qt.Popup)
        height = min(side.widget().sizeHint().height() + 4, max(200, self.height() - 90))
        side.setFixedHeight(height)
        anchor = self._options_button.mapToGlobal(self._options_button.rect().bottomRight())
        side.move(anchor.x() - side.width(), anchor.y() + 6)
        side.show()
        QApplication.instance().installEventFilter(self)

    def _close_options_popup(self):
        QApplication.instance().removeEventFilter(self)
        self._options_closed_at = time.monotonic()
        self._side.hide()

    def eventFilter(self, watched, event):
        """While the options popup is open, a click anywhere outside it (or Esc) closes it."""
        side = self._side
        if not side.isVisible() or self._side_narrow is not True:
            QApplication.instance().removeEventFilter(self)
            return False
        kind = event.type()
        if kind == QEvent.MouseButtonPress and isinstance(watched, QWidget):
            node = watched
            while node is not None and node is not side:
                node = node.parentWidget()
            if node is None:                              # not inside the popup (its drop-downs count as inside)
                self._close_options_popup()
        elif kind == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self._close_options_popup()
            return True
        return False

    def hideEvent(self, event):
        gc_guard.resume()                     # never left off if the page closes mid-stroke
        scribe_store.set_pen_down(False)
        self.flush()                    # quick now: the board's text is remembered between saves
        super().hideEvent(event)

    # ---- layout helpers --------------------------------------------------
    @staticmethod
    def _card(width=None):
        frame = QFrame()
        frame.setObjectName("ScribeCard")
        frame.setStyleSheet(with_check_icon(_STYLE))
        if width:
            frame.setFixedWidth(width)
        shadow = QGraphicsDropShadowEffect(frame)
        shadow.setBlurRadius(8)
        shadow.setOffset(0, 1)
        shadow.setColor(QColor(16, 24, 40, 20))
        frame.setGraphicsEffect(shadow)
        return frame

    @staticmethod
    def _heading(text):
        label = QLabel(text)
        label.setProperty("scribe", "heading")
        return label

    def _build_left(self):
        card = self._card(64)
        box = QVBoxLayout(card)
        box.setContentsMargins(9, 10, 9, 10)
        box.setSpacing(4)
        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        self._tool_buttons = {}
        for entry in _TOOLS:
            if entry is None:
                rule = QFrame()
                rule.setFixedHeight(1)
                rule.setStyleSheet("background: #E6E9EF; border: none;")
                box.addSpacing(3)
                box.addWidget(rule)
                box.addSpacing(3)
                continue
            key, name, hotkey = entry
            button = QPushButton()
            button.setProperty("scribe", "tool")
            button.setIcon(_tool_icon(key))
            button.setIconSize(QSize(24, 24))
            button.setFixedSize(46, 42)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(f"{name}{f'  ({hotkey})' if hotkey else ''}\n{TOOL_HELP[key]}")
            button.setAccessibleName(name)
            if key == "insert":
                button.clicked.connect(self.canvas.insert_images)
            else:
                button.setCheckable(True)
                self._tool_group.addButton(button)
                self._tool_buttons[key] = button
                button.clicked.connect(lambda checked, k=key: self.canvas.set_tool(k))
            box.addWidget(button)
        return card

    def _build_topbar(self):
        card = self._card()
        card.setFixedHeight(54)
        bar = QHBoxLayout(card)
        bar.setContentsMargins(16, 0, 12, 0)
        bar.setSpacing(8)

        title = QLabel("Scribe")
        title.setStyleSheet(f"font-size: 17px; font-weight: 700; color: {SCRIBE_INK}; background: transparent;")
        bar.addWidget(title)
        self._saved_dot = QLabel()
        self._saved_dot.setFixedSize(8, 8)
        bar.addWidget(self._saved_dot, 0, Qt.AlignVCenter)
        self._saved_label = QLabel()
        self._saved_label.setProperty("scribe", "muted")
        bar.addWidget(self._saved_label)
        bar.addStretch(1)

        minus = QPushButton("−")
        plus = QPushButton("+")
        for button in (minus, plus):
            button.setFixedSize(32, 32)
        minus.clicked.connect(lambda: self.canvas.zoom_by(1 / 1.25))
        plus.clicked.connect(lambda: self.canvas.zoom_by(1.25))
        minus.setToolTip("Zoom out  (scroll down)")
        minus.setAccessibleName("Zoom out")
        plus.setToolTip("Zoom in  (scroll up)")
        plus.setAccessibleName("Zoom in")
        self._zoom_label = QLabel("100%")
        self._zoom_label.setMinimumWidth(52)
        self._zoom_label.setAlignment(Qt.AlignCenter)
        self._zoom_label.setToolTip(HELP["zoom_label"])
        self._zoom_label.setStyleSheet(
            "font-size: 14px; font-weight: 700; color: #1F2328; background: transparent;")
        self._pan_button = QPushButton("Pan")
        self._pan_button.setCheckable(True)
        self._pan_button.setToolTip("Pan  (hold Space and drag)")
        self._pan_button.toggled.connect(self.canvas.set_pan_mode)
        fit = QPushButton("Fit")
        fit.setToolTip("Fit all")
        fit.clicked.connect(self.canvas.fit_all)
        reset = QPushButton("Reset")
        reset.setToolTip("Back to 100%")
        reset.clicked.connect(self.canvas.reset_view)
        for widget in (minus, self._zoom_label, plus, self._pan_button, fit, reset):
            bar.addWidget(widget)
        bar.addSpacing(10)

        undo = QPushButton("↶")
        redo = QPushButton("↷")
        undo.setAccessibleName("Undo")
        redo.setAccessibleName("Redo")
        for button, fn, tip in ((undo, self.canvas.undo, HELP["undo"]), (redo, self.canvas.redo, HELP["redo"])):
            button.setFixedSize(32, 32)
            button.setStyleSheet("font-size: 17px; padding: 0 0 2px 0;")
            button.setToolTip(tip)
            button.clicked.connect(fn)
            bar.addWidget(button)
        bar.addWidget(self._build_snap_menu())
        self._coords_button = QPushButton("")
        self._coords_button.setProperty("scribe", "ghost")
        self._coords_button.setMinimumWidth(176)
        self._coords_button.setToolTip(_keys("Go to  (Ctrl+G)"))
        self._coords_button.setStyleSheet("font-size: 14px; font-weight: 600;")
        self._coords_button.clicked.connect(self._open_go_to)
        bar.addWidget(self._coords_button)
        self._options_button = QPushButton("Hide options")   # hides the card, or opens it as a popup when narrow
        self._options_button.clicked.connect(self._toggle_options)
        bar.addWidget(self._options_button)
        self._topbar_title, self._reset_button = title, reset
        self.canvas.cursorMoved.connect(self._show_pointer_place)
        self.canvas.cursorLeft.connect(self._show_view_place)
        self.canvas.changed.connect(self._refresh_view_place)
        return card

    def _build_snap_menu(self):
        """Snapping and the guides/rulers overlay, behind one button."""
        self._pref_checks = {}
        menu_button = _FitToolButton()
        menu_button.setText("Snap")   # the menu lists snapping and the guides; a longer label got cut to "Snap...ides" on a Mac
        menu_button.setPopupMode(QToolButton.InstantPopup)
        menu_button.setToolTip(HELP["snap_menu"])
        menu = QMenu(menu_button)
        menu.setToolTipsVisible(True)
        for key, label in (("snapToGrid", "Snap to grid"), ("snapAroundGrid", "Snap around grid"),
                           ("snapTo15", "Snap to 15°"), ("showGuides", "Show guides"),
                           ("showRulers", "Show rulers")):
            action = menu.addAction(label)
            action.setToolTip(HELP[key])
            action.setCheckable(True)
            action.setChecked(self.canvas.prefs[key])
            action.toggled.connect(lambda on, k=key: self.canvas.set_flag(k, on))
            self._pref_checks[key] = action
        menu_button.setMenu(menu)
        return menu_button

    def _build_canvas_card(self):
        frame = QFrame()
        frame.setObjectName("ScribeBoard")
        frame.setStyleSheet("QFrame#ScribeBoard { background: #FFFFFF; border: 1px solid #E6E9EF; border-radius: 16px; }")
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(1, 1, 1, 1)
        inner.addWidget(self.canvas)
        return frame

    def _build_right(self):
        card = self._card(226)
        box = QVBoxLayout(card)
        box.setContentsMargins(16, 16, 16, 16)
        box.setSpacing(10)
        prefs = self.canvas.prefs
        self._pref_checks = getattr(self, "_pref_checks", {})

        # --- ink: one well that shows stroke and fill together, and the quick colours
        well_row = QHBoxLayout()
        well_row.setSpacing(12)
        self._color_well = _ColorWell(prefs["stroke"], prefs["fill"])
        self._color_well.strokeClicked.connect(self._pick_stroke)
        self._color_well.fillClicked.connect(self._pick_fill)
        well_row.addWidget(self._color_well)
        well_text = QVBoxLayout()
        well_text.setSpacing(2)
        row = QHBoxLayout()
        row.setSpacing(4)
        swap = QPushButton("⇄")
        swap.setToolTip(HELP["swap"])
        swap.setAccessibleName("Swap stroke and fill")
        swap.setProperty("scribe", "ghost")
        swap.setFixedHeight(26)
        swap.clicked.connect(self._swap_colors)
        no_fill = QPushButton("No fill")
        no_fill.setProperty("scribe", "ghost")
        no_fill.setToolTip(HELP["no_fill"])
        no_fill.setFixedHeight(26)
        no_fill.clicked.connect(lambda: self._set_fill(None))
        row.addWidget(swap)
        row.addWidget(no_fill)
        row.addStretch(1)
        well_text.addLayout(row)
        well_row.addLayout(well_text, 1)
        box.addLayout(well_row)

        self._quick_dots = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        for index, color in enumerate(_QUICK_COLORS):
            dot = _ColorDot(color)
            dot.setToolTip(color.upper())
            dot.picked.connect(self._quick_stroke)
            dot.pickedFill.connect(self._set_fill)
            self._quick_dots[color] = dot
            grid.addWidget(dot, index // 8, index % 8)
        box.addLayout(grid)
        self._sync_quick_dots()

        # --- line: width with a live preview of the line itself
        box.addSpacing(4)
        self._stroke_preview = _StrokePreview()
        self._stroke_preview.setToolTip(HELP["preview"])
        box.addWidget(self._stroke_preview)
        row = QHBoxLayout()
        row.setSpacing(8)
        self._width_slider = QSlider(Qt.Horizontal)
        self._width_slider.setRange(1, 60)
        self._width_slider.setToolTip(HELP["width"])
        self._width = QSpinBox()
        self._width.setToolTip(HELP["width"])
        self._width.setRange(1, 200)
        self._width.setValue(int(prefs["width"]))
        self._width_slider.setValue(min(60, int(prefs["width"])))
        self._width_slider.valueChanged.connect(self._width.setValue)
        self._width.valueChanged.connect(self._width_changed)
        row.addWidget(self._width_slider, 1)
        row.addWidget(self._width)
        box.addLayout(row)
        for key, label in (("shouldScale", "Scale with zoom"), ("roundCorners", "Round corners"),
                           ("dashed", "Dashed")):
            check = QCheckBox(label)
            check.setToolTip(HELP[key])
            check.setChecked(prefs[key])
            check.toggled.connect(lambda on, k=key: self.canvas.set_flag(k, on))
            self._pref_checks[key] = check
            box.addWidget(check)
        self._refresh_preview()
        self._build_selection_panel(box)

        # --- paper: thumbnails of each background (the combo underneath still holds the value)
        box.addSpacing(4)
        self._background = QComboBox()
        for key, label in BACKGROUND_LABELS.items():
            self._background.addItem(label, key)
        self._background.setCurrentIndex(self._background.findData(prefs["background"]))
        self._background.currentIndexChanged.connect(self._background_changed)
        self._background.setToolTip(HELP["paper"])
        self._background.hide()
        box.addWidget(self._background)
        box.addWidget(self._heading("Paper"))
        self._paper_stack = _PaperPicker(BACKGROUND_LABELS.keys(), prefs["background"])
        self._paper_stack.picked.connect(
            lambda k: self._background.setCurrentIndex(self._background.findData(k)))
        box.addWidget(self._paper_stack)

        # --- layers
        box.addSpacing(4)
        self._opacity = QComboBox()
        for pct in scribe_store.OPACITIES:
            self._opacity.addItem(f"{pct}%", pct)
        self._opacity.setToolTip(HELP["opacity"])
        self._opacity.currentIndexChanged.connect(
            lambda: self.canvas.set_layer_opacity(self._opacity.currentData()))
        row = QHBoxLayout()
        caption = QLabel("Opacity")
        caption.setToolTip(HELP["opacity"])
        caption.setProperty("scribe", "muted")
        row.addWidget(caption)
        row.addWidget(self._opacity, 1)
        box.addLayout(row)
        self._layer_list = QListWidget()
        self._layer_list.setFixedHeight(96)
        self._layer_list.setToolTip(HELP["layers"])
        self._layer_list.currentRowChanged.connect(self._layer_row_changed)
        self._layer_list.itemChanged.connect(self._layer_item_changed)
        box.addWidget(self._layer_list)
        row = QHBoxLayout()
        row.setSpacing(4)
        for text, fn, tip in (("+", self.canvas.add_layer, "Add a layer"), ("−", self.canvas.remove_layer, "Remove this layer"),
                              ("↑", lambda: self.canvas.move_layer(1), "Move up"),
                              ("↓", lambda: self.canvas.move_layer(-1), "Move down")):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setFixedHeight(28)
            button.clicked.connect(fn)
            row.addWidget(button)
        box.addLayout(row)

        box.addStretch(1)
        new_board = QPushButton("New board")
        new_board.setProperty("scribe", "danger")
        new_board.setToolTip(HELP["new"])
        new_board.clicked.connect(self._new_board)
        export = QPushButton("Export PNG")
        export.setToolTip(HELP["export"])
        export.clicked.connect(self._export)
        footer = QHBoxLayout()
        footer.setSpacing(6)
        footer.addWidget(export, 1)
        footer.addWidget(new_board, 1)
        box.addLayout(footer)
        return card

    # ---- panel callbacks -------------------------------------------------
    def _width_changed(self, value):
        if self._width_slider.value() != min(60, value):
            self._width_slider.blockSignals(True)
            self._width_slider.setValue(min(60, value))
            self._width_slider.blockSignals(False)
        self.canvas.set_width(value)
        self._refresh_preview()

    def _refresh_preview(self):
        prefs = self.canvas.prefs
        self._stroke_preview.set_style(prefs["stroke"], prefs["width"], prefs["dashed"], prefs["roundCorners"])

    def _build_selection_panel(self, box):
        """Where the selection is and how big it is: typed here, or dragged with its handles on the board."""
        box.addSpacing(4)
        head = QHBoxLayout()
        head.addWidget(self._heading("Selection"))
        head.addStretch(1)
        self._selection_count = QLabel("")
        self._selection_count.setProperty("scribe", "muted")
        head.addWidget(self._selection_count)
        box.addLayout(head)
        self._box_fields = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        for n, (key, label) in enumerate((("x", "X"), ("y", "Y"), ("w", "W"), ("h", "H"))):
            caption = QLabel(label)
            caption.setProperty("scribe", "muted")
            caption.setFixedWidth(12)
            field = QDoubleSpinBox()
            field.setRange(-1e9, 1e9)
            field.setDecimals(1)
            field.setButtonSymbols(QAbstractSpinBox.NoButtons)
            field.setGroupSeparatorShown(True)
            field.setKeyboardTracking(False)
            field.setToolTip({"x": "Left edge", "y": "Top edge", "w": "Width", "h": "Height"}[key])
            field.editingFinished.connect(lambda k=key: self._box_field_edited(k))
            self._box_fields[key] = field
            grid.addWidget(caption, n // 2, (n % 2) * 2)
            grid.addWidget(field, n // 2, (n % 2) * 2 + 1)
        box.addLayout(grid)
        self._keep_ratio = QCheckBox("Keep proportions")
        self._keep_ratio.setChecked(True)
        box.addWidget(self._keep_ratio)
        actions = QGridLayout()
        actions.setHorizontalSpacing(6)
        actions.setVerticalSpacing(6)
        self._selection_buttons = []
        for n, (text, tip, fn, kind) in enumerate((
                ("Front", _keys("Bring to front  (Ctrl+Shift+])"), lambda: self.canvas.arrange("front"), None),
                ("Back", _keys("Send to back  (Ctrl+Shift+[)"), lambda: self.canvas.arrange("back"), None),
                ("Duplicate", _keys("Duplicate  (Ctrl+D)"), self.canvas.duplicate_selection, None),
                ("Delete", "Delete  (Del)", self.canvas.delete_selection, "danger"))):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setFixedHeight(28)
            if kind:
                button.setProperty("scribe", kind)
            button.clicked.connect(lambda _=False, f=fn: f())
            self._selection_buttons.append(button)
            actions.addWidget(button, n // 2, n % 2)
        box.addLayout(actions)
        self._original_size_button = QPushButton("Original size")
        self._original_size_button.setToolTip("Put the picture back to its own size")
        self._original_size_button.setFixedHeight(28)
        self._original_size_button.clicked.connect(lambda: self.canvas.original_size())
        box.addWidget(self._original_size_button)
        self.canvas.selectionChanged.connect(self._sync_selection_panel)
        self.canvas.selectionMoved.connect(self._sync_selection_panel)
        self._sync_selection_panel()

    def _sync_selection_panel(self):
        canvas = self.canvas
        selection = canvas._sel
        box = canvas.selection_box()
        has = box is not None
        values = {"x": box[0], "y": box[1], "w": box[2] - box[0], "h": box[3] - box[1]} if has else {}
        for key, field in self._box_fields.items():
            field.blockSignals(True)
            field.setValue(values.get(key, 0.0))
            field.blockSignals(False)
            field.setEnabled(has)
        for button in self._selection_buttons:
            button.setEnabled(has)
        self._keep_ratio.setEnabled(has)
        self._selection_count.setText(f"{len(selection)} selected" if len(selection) > 1 else
                                      ("1 selected" if selection else "Nothing selected"))
        self._original_size_button.setVisible(bool(selection) and any(i["type"] == "image" for i in selection))

    def _box_field_edited(self, key):
        box = self.canvas.selection_box()
        if box is None:
            return
        v = {k: field.value() for k, field in self._box_fields.items()}
        old_w, old_h = box[2] - box[0], box[3] - box[1]
        if self._keep_ratio.isChecked() and old_w > 0 and old_h > 0:
            if key == "w":
                v["h"] = v["w"] * old_h / old_w
            elif key == "h":
                v["w"] = v["h"] * old_w / old_h
        width, height = max(v["w"], 1.0), max(v["h"], 1.0)
        self.canvas.set_selection_box(v["x"], v["y"], v["x"] + width, v["y"] + height)

    @staticmethod
    def format_place(x, y, zoom=1.0):
        """'x 665,799  y -46,971': whole numbers, with a decimal when zoomed in far enough for it to matter."""
        digits = 1 if zoom >= 8 else 0
        return f"x {x:,.{digits}f}   y {y:,.{digits}f}"

    def _show_pointer_place(self, x, y):
        self._pointer_inside = True
        self._coords_button.setText(self.format_place(x, y, self.canvas.zoom))

    def _show_view_place(self):
        self._pointer_inside = False
        self._coords_button.setText(self.format_place(self.canvas.view["x"], self.canvas.view["y"], self.canvas.zoom))

    def _refresh_view_place(self):
        if not getattr(self, "_pointer_inside", False):
            self._show_view_place()

    def _open_go_to(self):
        if getattr(self, "_go_to", None) is not None and self._go_to.isVisible():
            self._go_to.close()
            return
        self._go_to = _GoToPopup(self.canvas, self._coords_button)
        self._go_to.show()

    def _background_changed(self):
        self.canvas.set_background(self._background.currentData())
        self._sync_paper_chips()

    def _sync_paper_chips(self):
        self._paper_stack.set_current(self._background.currentData())

    def _sync_quick_dots(self):
        stroke = (self.canvas.prefs["stroke"] or "").lower()
        for color, dot in self._quick_dots.items():
            dot.setChecked(color.lower() == stroke)

    def _show_zoom(self, zoom):
        percent = zoom * 100
        self._zoom_label.setText(f"{percent:.0f}%" if percent >= 10 else f"{percent:.2g}%" if percent >= 0.01 else "<0.01%")

    def _show_tool(self, tool):
        button = self._tool_buttons.get(tool)
        if button:
            button.setChecked(True)
        if self._pan_button.isChecked():
            self._pan_button.setChecked(False)

    def _quick_stroke(self, color):
        self._color_well.set_colors(stroke=color)
        self.canvas.set_stroke(color)
        self._sync_quick_dots()
        self._refresh_preview()

    def _pick_stroke(self):
        color = QColorDialog.getColor(QColor(self.canvas.prefs["stroke"]), self, "Stroke color")
        if color.isValid():
            self._quick_stroke(color.name())

    def _pick_fill(self):
        start = QColor(self.canvas.prefs["fill"] or "#FFD54F")
        color = QColorDialog.getColor(start, self, "Fill color")
        if color.isValid():
            self._set_fill(color.name())

    def _set_fill(self, color):
        self._color_well.set_colors(fill=color, set_fill=True)
        self.canvas.set_fill(color)

    def _swap_colors(self):
        stroke, fill = self.canvas.prefs["stroke"], self.canvas.prefs["fill"]
        if fill is None:
            return
        self._set_fill(stroke)
        self._quick_stroke(fill)

    def _new_board(self):
        answer = QMessageBox.question(
            self, "New board", "Clear every shape on every layer? (Undo brings it back until you quit.)")
        if answer == QMessageBox.Yes:
            self.canvas.clear_board()

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export PNG", "scribe.png", "PNG image (*.png)")
        if path and not self.canvas.export_png(path):
            QMessageBox.information(self, "Export PNG", "Nothing to export yet -- the board is empty.")

    # ---- layer list ------------------------------------------------------
    def _refresh_layers(self):
        layers, active = self.canvas.doc["layers"], self.canvas.doc["activeLayer"]
        self._layer_list.blockSignals(True)
        self._layer_list.clear()
        for index in reversed(range(len(layers))):  # top layer first
            layer = layers[index]
            item = QListWidgetItem(layer["name"])
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
            item.setCheckState(Qt.Checked if layer["visible"] else Qt.Unchecked)
            self._layer_list.addItem(item)
        self._layer_list.setCurrentRow(len(layers) - 1 - active)
        self._opacity.blockSignals(True)
        self._opacity.setCurrentIndex(self._opacity.findData(layers[active]["opacity"]))
        self._opacity.blockSignals(False)
        self._layer_list.blockSignals(False)

    def _layer_index(self, row):
        return len(self.canvas.doc["layers"]) - 1 - row

    def _layer_row_changed(self, row):
        if row < 0:
            return
        self.canvas.set_active_layer(self._layer_index(row))
        self._opacity.blockSignals(True)
        self._opacity.setCurrentIndex(
            self._opacity.findData(self.canvas.doc["layers"][self._layer_index(row)]["opacity"]))
        self._opacity.blockSignals(False)

    def _layer_item_changed(self, item):
        layer = self.canvas.doc["layers"][self._layer_index(self._layer_list.row(item))]
        layer["visible"] = item.checkState() == Qt.Checked
        layer["name"] = item.text().strip() or layer["name"]
        self.canvas.layer_edited()
