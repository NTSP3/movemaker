#!/usr/bin/env python3
#
# MoveMaker
# 18/12/2026 8:32pm
#

# ---[ Libraries ]--- #
import errno
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections import OrderedDict, deque
from datetime import datetime
from functools import cmp_to_key
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Qt, QSize, QRect, QObject, Signal, QRunnable, QThreadPool,
    QCollator, QTimer, QEvent, QFileSystemWatcher, QMimeDatabase
)
from PySide6.QtGui import (
    QImage, QImageReader, QPixmap, QPalette, QColor, QPainter,
    QFontDatabase, QFontMetrics
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QPlainTextEdit, QSplitter, QScrollArea,
    QStyle, QFrame, QStackedWidget
)

try:
    from PIL import Image as _PILImage
except ImportError:
    _PILImage = None

# ---[ Variables ]--- #
CONFIG_FILE: Path = Path(__file__).resolve().with_name("config.toml")
THUMB_SIZE: int = 384
CACHE_LIMIT: int = 72
VIEW_CACHE_LIMIT: int = 1
INITIAL_ZOOM: int = 160
MIN_ZOOM: int = 80
MAX_ZOOM: int = 512
MIN_GAP: int = 18
VIDEO_THUMBNAILER: str | None = shutil.which("ffmpegthumbnailer")
EXIFTOOL: str | None = shutil.which("exiftool")


# ---[ Classes ]--- #
class VERSION:
    MAJOR: int = 0
    MINOR: int = 5
    PATCH: int = 3
    VERSION: str = f"{MAJOR}.{MINOR}.{PATCH}"
    IDENTIFIER: str = "-alpha"
    CODENAME: str = "+Pexel"
    TAG: str = f"{VERSION}{IDENTIFIER}{CODENAME}"
    DATE_OF_LAST_CHANGE: str = "28/12/2026"
    TIME_OF_LAST_CHANGE: str = "4:05pm"


class config:
    full_config: dict[str, Any]
    controls: dict[str, str] = {}
    locations: dict[str, str] = {}
    source_dir: Path


# ---[ Sorting ]--- #
def split_name(name: str) -> tuple[str, str]:
    dot = name.find(".", 1 if name.startswith(".") else 0)
    return (name, "") if dot == -1 else (name[:dot], name[dot:])


def compare_entries(a: tuple, b: tuple) -> int:
    if a[1] != b[1]:
        return -1 if a[1] else 1
    result = a[2].compare(b[2])
    return result if result else a[3].compare(b[3])


def move_path(source: Path, destination: Path) -> None:
    if os.path.lexists(destination):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination))
    try:
        os.rename(source, destination)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        if os.path.lexists(destination):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(destination))
        shutil.move(str(source), str(destination))


def directory_stamp(directory: Path) -> tuple | None:
    try:
        dir_stat = os.stat(directory)
        return (dir_stat.st_mtime_ns, dir_stat.st_size)
    except OSError:
        return None


def scan_directory(directory: Path) -> list[tuple]:
    collator = QCollator()
    collator.setNumericMode(True)
    collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    collator.setIgnorePunctuation(False)
    entries = []

    with os.scandir(directory) as iterator:
        for item in iterator:
            try:
                is_dir = item.is_dir()
                if not is_dir and not item.is_file():
                    continue
                path = Path(item.path)
                base, extension = split_name(path.name)
                entries.append((path, is_dir, collator.sortKey(base), collator.sortKey(extension)))
            except OSError:
                continue

    entries.sort(key=cmp_to_key(compare_entries))
    return entries


# ---[ Properties Helpers ]--- #
def format_ts(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return "?"


def exif_datetime(path: Path) -> str | None:
    if _PILImage is not None:
        try:
            with _PILImage.open(path) as img:
                exif = img.getexif()
                if exif:
                    value = exif.get(36867) or exif.get(306)
                    if value:
                        if isinstance(value, bytes):
                            value = value.decode(errors="replace")
                        return str(value).strip() or None
        except Exception:
            pass
    if EXIFTOOL:
        try:
            out = subprocess.run(
                [EXIFTOOL, "-s3", "-DateTimeOriginal", str(path)],
                capture_output=True, text=True, timeout=5
            ).stdout.strip()
            if out:
                return out.splitlines()[0]
        except (OSError, subprocess.SubprocessError):
            pass
    return None


# ---[ Background Workers ]--- #
class WorkerSignals(QObject):
    scanned = Signal(int, object, object, str)
    thumbnail = Signal(int, object, QImage)
    viewer_image = Signal(object, QImage)
    directory_stamps = Signal(object)


class ScanJob(QRunnable):
    def __init__(self, token: int, root: Path, current: Path, signals: WorkerSignals):
        super().__init__()
        self.token, self.root, self.current, self.signals = token, root, current, signals

    def run(self) -> None:
        try:
            root = scan_directory(self.root)
            current = root if self.current == self.root else scan_directory(self.current)
            self.signals.scanned.emit(self.token, root, current, "")
        except OSError as error:
            self.signals.scanned.emit(self.token, [], [], str(error))


class DirectoryStampJob(QRunnable):
    def __init__(self, directories: set[Path], signals: WorkerSignals):
        super().__init__()
        self.directories, self.signals = directories, signals

    def run(self) -> None:
        stamps = {directory: directory_stamp(directory) for directory in self.directories}
        self.signals.directory_stamps.emit(stamps)


class ThumbnailJob(QRunnable):
    def __init__(self, path: Path, generation: int, key: tuple, signals: WorkerSignals):
        super().__init__()
        self.path, self.generation, self.key, self.signals = path, generation, key, signals

    def run(self) -> None:
        try:
            mime = QMimeDatabase().mimeTypeForFile(str(self.path)).name()
            if mime.startswith("video/"):
                image = self.video_thumbnail()
            else:
                reader = QImageReader(str(self.path))
                reader.setAutoTransform(True)
                size = reader.size()
                if size.isValid() and (size.width() > THUMB_SIZE or size.height() > THUMB_SIZE):
                    size.scale(QSize(THUMB_SIZE, THUMB_SIZE), Qt.AspectRatioMode.KeepAspectRatio)
                    reader.setScaledSize(size)
                image = reader.read()
        except Exception:
            image = QImage()
        self.signals.thumbnail.emit(self.generation, self.key, image)

    def video_thumbnail(self) -> QImage:
        if not VIDEO_THUMBNAILER:
            return QImage()
        fd, output = tempfile.mkstemp(suffix=".jpg")
        os.close(fd)
        os.unlink(output)
        try:
            subprocess.run(
                [VIDEO_THUMBNAILER, "-i", str(self.path), "-o", output,
                 "-s", str(THUMB_SIZE), "-t", "10%", "-q", "7"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=15, check=True
            )
            return QImage(output)
        except (OSError, subprocess.SubprocessError):
            return QImage()
        finally:
            Path(output).unlink(missing_ok=True)


class ViewerJob(QRunnable):
    def __init__(self, path: Path, key: tuple, target: QSize, signals: WorkerSignals):
        super().__init__()
        self.path, self.key, self.target, self.signals = path, key, target, signals

    def run(self) -> None:
        try:
            reader = QImageReader(str(self.path))
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid() and (size.width() > self.target.width() or size.height() > self.target.height()):
                size.scale(self.target, Qt.AspectRatioMode.KeepAspectRatio)
                reader.setScaledSize(size)
            image = reader.read()
        except Exception:
            image = QImage()
        self.signals.viewer_image.emit(self.key, image)


# ---[ Thumbnail Canvas ]--- #
class TileCanvas(QWidget):
    def __init__(self, owner: "MoveMakerWindow"):
        super().__init__()
        self.owner = owner
        self.entries: list[tuple] = []
        self.thumbnails: OrderedDict[Path, QImage] = OrderedDict()
        self.zoom = INITIAL_ZOOM
        self.tile_width, self.tile_height = self.zoom + 30, self.zoom + 58
        style = QApplication.style()
        self.folder_icon = style.standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self.file_icon = style.standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_entries(self, entries: list[tuple]) -> None:
        self.entries = entries
        valid = {entry[0] for entry in entries if not entry[1]}
        self.thumbnails = OrderedDict((path, image) for path, image in self.thumbnails.items() if path in valid)
        self.reflow()
        self.update()

    def set_thumbnail(self, path: Path, image: QImage) -> None:
        self.thumbnails[path] = image
        self.thumbnails.move_to_end(path)
        while len(self.thumbnails) > CACHE_LIMIT:
            self.thumbnails.popitem(last=False)
        self.update()

    def set_zoom(self, zoom: int) -> None:
        self.zoom = zoom
        self.tile_width, self.tile_height = zoom + 30, zoom + 58
        self.reflow()
        self.update()

    def reflow(self, width: int | None = None) -> None:
        width = max(1, width or self.width())
        columns = max(1, (width + MIN_GAP) // (self.tile_width + MIN_GAP))
        rows = (len(self.entries) + columns - 1) // columns
        self.setFixedSize(width, max(1, MIN_GAP + rows * (self.tile_height + MIN_GAP)))

    def visible_range(self, scroll_y: int, viewport_height: int) -> tuple[int, int]:
        columns = max(1, (self.width() + MIN_GAP) // (self.tile_width + MIN_GAP))
        pitch = self.tile_height + MIN_GAP
        first = max(0, (scroll_y // pitch - 1) * columns)
        last = min(len(self.entries), ((scroll_y + viewport_height) // pitch + 2) * columns)
        return first, last

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.palette().base())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        columns = max(1, (self.width() + MIN_GAP) // (self.tile_width + MIN_GAP))
        pitch = self.tile_height + MIN_GAP
        first_row = max(0, event.rect().top() // pitch - 1)
        last_row = min((len(self.entries) + columns - 1) // columns, event.rect().bottom() // pitch + 2)
        metrics = QFontMetrics(painter.font())

        for row in range(first_row, last_row):
            start = row * columns
            count = min(columns, len(self.entries) - start)
            if count <= 0:
                continue
            gap = max(1, (self.width() - count * self.tile_width) // (count + 1))
            for col in range(count):
                path, is_dir = self.entries[start + col][:2]
                x, y = gap + col * (self.tile_width + gap), MIN_GAP + row * pitch
                tile_rect = QRect(x, y, self.tile_width, self.tile_height)
                selected = path in self.owner.selected
                if selected:
                    painter.fillRect(tile_rect, self.palette().highlight())
                    painter.setPen(self.palette().highlight().color().lighter(145))
                    painter.drawRect(tile_rect.adjusted(0, 0, -1, -1))
                image_rect = QRect(x + 4, y + 2, self.zoom + 22, self.zoom)
                image = self.thumbnails.get(path)
                if image is not None and not image.isNull():
                    scaled = image.size().scaled(image_rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
                    rect = QRect(image_rect.x() + (image_rect.width() - scaled.width()) // 2,
                                 image_rect.y() + (image_rect.height() - scaled.height()) // 2,
                                 scaled.width(), scaled.height())
                    painter.drawImage(rect, image)
                else:
                    icon_rect = QRect(x + self.tile_width // 2 - 30, y + self.zoom // 2 - 30, 60, 60)
                    (self.folder_icon if is_dir else self.file_icon).paint(painter, icon_rect)
                label = QRect(x, y + self.zoom + 7, self.tile_width, 44)
                painter.setPen((self.palette().highlightedText() if selected else self.palette().text()).color())
                text = metrics.elidedText(path.name, Qt.TextElideMode.ElideMiddle, self.tile_width - 8)
                painter.drawText(label, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, text)

    def index_at(self, point) -> int:
        columns = max(1, (self.width() + MIN_GAP) // (self.tile_width + MIN_GAP))
        pitch = self.tile_height + MIN_GAP
        row = (point.y() - MIN_GAP) // pitch
        if row < 0:
            return -1
        start = row * columns
        count = min(columns, len(self.entries) - start)
        if count <= 0:
            return -1
        gap = max(1, (self.width() - count * self.tile_width) // (count + 1))
        for col in range(count):
            rect = QRect(gap + col * (self.tile_width + gap), MIN_GAP + row * pitch,
                         self.tile_width, self.tile_height)
            if rect.contains(point):
                return start + col
        return -1

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        index = self.index_at(event.position().toPoint())
        if index < 0:
            if not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)):
                self.owner.selected.clear()
                self.owner.anchor_index = -1
                self.update()
            return
        path = self.entries[index][0]
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ShiftModifier and self.owner.anchor_index >= 0:
            lo, hi = sorted((self.owner.anchor_index, index))
            self.owner.selected = {e[0] for e in self.entries[lo:hi + 1]}
        elif mods & Qt.KeyboardModifier.ControlModifier:
            if path in self.owner.selected:
                self.owner.selected.remove(path)
            else:
                self.owner.selected.add(path)
            self.owner.anchor_index = index
        else:
            self.owner.selected = {path}
            self.owner.anchor_index = index
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_A and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.owner.selected = {entry[0] for entry in self.entries}
            self.owner.anchor_index = 0 if self.entries else -1
            self.update()
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        index = self.index_at(event.position().toPoint())
        if index >= 0:
            self.owner.open_entry(self.entries[index])

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.owner.change_zoom(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            super().wheelEvent(event)


# ---[ Fullscreen Viewer ]--- #
class ImageViewer(QLabel):
    def __init__(self):
        super().__init__("Loading image...")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setStyleSheet("background: #000; color: #aaa;")


# ---[ Main Window ]--- #
class MoveMakerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.root_dir = config.source_dir
        self.current_dir = self.root_dir
        self.controls, self.locations = config.controls, config.locations
        self._location_paths = {k: Path(v).expanduser() for k, v in self.locations.items()}
        self.file_queue: deque[Path] = deque()
        self.history: list[tuple[Path, Path]] = []
        self.full_entries: list[tuple] = []
        self.entries: list[tuple] = []
        self.entry_paths: set[Path] = set()
        self.show_dirs = True
        self.generation = self.scan_token = 0
        self.thumbnail_cache: OrderedDict[tuple, QImage] = OrderedDict()
        self.thumbnail_attempted: set[tuple] = set()
        self.viewer_cache: OrderedDict[tuple, QImage] = OrderedDict()
        self.viewer_pending: set[tuple] = set()
        self.viewer_key: tuple | None = None
        self.viewer_image: QImage | None = None
        self.viewer_active = self.ready = False
        self.restore_maximized = True
        self.restore_geometry = self.geometry()
        self.zoom_size = INITIAL_ZOOM
        self.selected: set[Path] = set()
        self.anchor_index = -1
        self.mime_db = QMimeDatabase()

        self._bound_keys: set[str] = set()
        self._key_dispatch: dict[str, Any] = {}
        self._init_key_maps()

        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self.signals = WorkerSignals()
        self.signals.scanned.connect(self.scan_finished)
        self.signals.thumbnail.connect(self.thumbnail_finished)
        self.signals.viewer_image.connect(self.viewer_finished)
        self.signals.directory_stamps.connect(self.directory_stamps_finished)
        self.stamp_pending = False
        self.thumb_timer = QTimer(self)
        self.thumb_timer.setSingleShot(True)
        self.thumb_timer.setInterval(30)
        self.thumb_timer.timeout.connect(self.load_visible_thumbnails)
        self._build_ui()
        QApplication.instance().installEventFilter(self)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self.directory_changed)
        self.watch_timer = QTimer(self)
        self.watch_timer.setSingleShot(True)
        self.watch_timer.setInterval(180)
        self.watch_timer.timeout.connect(self.start_scan)
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(5000)
        self.poll_timer.timeout.connect(self.check_directories)
        self.poll_timer.start()
        self.directory_stamps: dict[Path, tuple | None] = {}
        self.log("MoveMaker")
        self.log(f"Version {VERSION.TAG}")
        self.log(f"Last modified on {VERSION.DATE_OF_LAST_CHANGE} at {VERSION.TIME_OF_LAST_CHANGE}")
        self.log(f"Source directory: {self.root_dir}")
        self.log("Controls:")
        for name, key in self.controls.items():
            self.log(f"   {name}: {key}")
        self.log("Locations:")
        for key, path in self.locations.items():
            self.log(f"   {key}: {path}")
        self.log("")
        QTimer.singleShot(0, self.start_scan)
        QTimer.singleShot(0, lambda: self.canvas.setFocus(Qt.FocusReason.ActiveWindowFocusReason))

    # ---[ Key Maps ]--- #
    def _init_key_maps(self) -> None:
        keys = {str(v).casefold() for v in self.controls.values()}
        keys.update(str(k).casefold() for k in self.locations if len(str(k)) == 1)
        self._bound_keys = keys
        dispatch: dict[str, Any] = {}
        mapping = {
            "stop": self.close,
            "view": self.view_next,
            "undo": self.undo_move,
            "refresh": self.start_scan,
            "properties": self.show_properties,
            "directory_toggle": self.toggle_dirs,
        }
        for name, handler in mapping.items():
            if name in self.controls:
                dispatch[str(self.controls[name]).casefold()] = handler
        self._key_dispatch = dispatch

    # ---[ User Interface ]--- #
    def _build_ui(self) -> None:
        self.pages = QWidget()
        layout = QVBoxLayout(self.pages)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        bar = QHBoxLayout()
        self.up_button = QPushButton("Up")
        self.up_button.clicked.connect(self.go_up)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.start_scan)
        self.path_label = QLabel(str(self.current_dir))
        self.count_label = QLabel("Loading...")
        self.zoom_out = QPushButton("-")
        self.zoom_out.clicked.connect(lambda: self.change_zoom(-1))
        self.zoom_label = QLabel()
        self.zoom_in = QPushButton("+")
        self.zoom_in.clicked.connect(lambda: self.change_zoom(1))
        for widget in (self.up_button, self.refresh_button, self.path_label, self.count_label,
                       self.zoom_out, self.zoom_label, self.zoom_in):
            bar.addWidget(widget, 1 if widget is self.path_label else 0)
        layout.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.canvas = TileCanvas(self)
        self.scroll.setWidget(self.canvas)
        self.scroll.verticalScrollBar().valueChanged.connect(self.schedule_thumbnails)

        console_label = QLabel("Terminal")
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(400)
        self.console.setMinimumHeight(85)
        self.console.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.console.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        palette = self.console.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(20, 20, 20))
        palette.setColor(QPalette.ColorRole.Text, QColor(220, 220, 220))
        self.console.setPalette(palette)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.scroll)
        box = QWidget()
        box_layout = QVBoxLayout(box)
        box_layout.setContentsMargins(0, 0, 0, 0)
        box_layout.setSpacing(3)
        box_layout.addWidget(console_label)
        box_layout.addWidget(self.console, 1)
        splitter.addWidget(box)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([650, 140])
        layout.addWidget(splitter, 1)

        self.viewer = ImageViewer()
        self.stack = QStackedWidget()
        self.stack.addWidget(self.pages)
        self.stack.addWidget(self.viewer)
        self.setCentralWidget(self.stack)
        self.setWindowTitle(f"MoveMaker {VERSION.TAG}")
        self.resize(1200, 800)
        self._apply_zoom()

    def log(self, message: str) -> None:
        self.console.appendPlainText(message)

    # ---[ Keyboard ]--- #
    def eventFilter(self, watched, event) -> bool:
        if event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(watched, event)
        key, modifiers = event.key(), event.modifiers()
        if self.viewer_active and key == Qt.Key.Key_Escape:
            self.close_viewer()
            return True
        if not self.viewer_active and key in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Right, Qt.Key.Key_Down):
            columns = max(1, (self.canvas.width() + MIN_GAP) // (self.canvas.tile_width + MIN_GAP))
            delta = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1,
                     Qt.Key.Key_Up: -columns, Qt.Key.Key_Down: columns}[key]
            self.step_selection(delta, bool(modifiers & Qt.KeyboardModifier.ShiftModifier))
            return True
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self.change_zoom(1)
                return True
            if key == Qt.Key.Key_Minus:
                self.change_zoom(-1)
                return True
            if key == Qt.Key.Key_0:
                self.set_zoom(INITIAL_ZOOM)
                return True
        if modifiers == Qt.KeyboardModifier.NoModifier:
            text = event.text().casefold()
            if len(text) == 1 and text in self._bound_keys:
                self.handle_key(text)
                return True
        return super().eventFilter(watched, event)

    def handle_key(self, key: str) -> None:
        handler = self._key_dispatch.get(key)
        if handler is not None:
            handler()
        elif len(key) == 1 and key in self.locations:
            self.move_next(key)

    def step_selection(self, delta: int, extend: bool = False) -> None:
        if not self.entries:
            return
        current = self.anchor_index if self.anchor_index >= 0 else next(
            (i for i, entry in enumerate(self.entries) if entry[0] in self.selected), 0
        )
        index = max(0, min(len(self.entries) - 1, current + delta))
        if extend and self.anchor_index >= 0:
            lo, hi = sorted((self.anchor_index, index))
            self.selected = {e[0] for e in self.entries[lo:hi + 1]}
        else:
            self.selected = {self.entries[index][0]}
            self.anchor_index = index
        self.canvas.update()
        self.canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        columns = max(1, (self.canvas.width() + MIN_GAP) // (self.canvas.tile_width + MIN_GAP))
        y = MIN_GAP + (index // columns) * (self.canvas.tile_height + MIN_GAP)
        self.scroll.ensureVisible(1, y, 30, self.canvas.tile_height)

    def view_next(self) -> None:
        path = next((e[0] for e in self.entries if e[0] in self.selected and not e[1]), None)
        if path is None and self.file_queue:
            path = self.file_queue[0]
        if path is not None:
            self.show_file(path)

    def directory_changed(self, _path: str) -> None:
        self.watch_timer.start()

    def update_watches(self) -> None:
        wanted = {str(self.root_dir), str(self.current_dir)}
        existing = set(self.watcher.directories())
        for path in existing - wanted:
            self.watcher.removePath(path)
        for path in wanted - existing:
            if Path(path).is_dir():
                self.watcher.addPath(path)

    def check_directories(self) -> None:
        if self.stamp_pending:
            return
        self.stamp_pending = True
        self.pool.start(DirectoryStampJob({self.root_dir, self.current_dir}, self.signals), 4)

    def directory_stamps_finished(self, stamps: dict) -> None:
        self.stamp_pending = False
        changed = bool(self.directory_stamps) and stamps != self.directory_stamps
        self.directory_stamps = stamps
        if changed:
            self.watch_timer.start()
            self.update_watches()

    # ---[ Directory / Queue ]--- #
    def _apply_filter(self) -> None:
        self.entries = self.full_entries if self.show_dirs else [e for e in self.full_entries if not e[1]]
        self.entry_paths = {e[0] for e in self.entries}
        self.selected.intersection_update(self.entry_paths)
        self.anchor_index = next((i for i, e in enumerate(self.entries) if e[0] in self.selected), -1)
        self.canvas.set_entries(self.entries)

    def toggle_dirs(self) -> None:
        self.show_dirs = not self.show_dirs
        self._apply_filter()
        self.update_count()
        self.reflow()

    def start_scan(self) -> None:
        self.scan_token += 1
        self.count_label.setText("Scanning...")
        self.pool.start(ScanJob(self.scan_token, self.root_dir, self.current_dir, self.signals), 5)

    def scan_finished(self, token: int, root: list, current: list, error: str) -> None:
        if token != self.scan_token:
            return
        if error:
            self.log(f"Scan failed: {error}")
            if self.current_dir != self.root_dir and not self.current_dir.is_dir():
                self.current_dir = self.current_dir.parent
                self.start_scan()
            else:
                self.count_label.setText("Scan failed")
            return
        self.file_queue = deque(entry[0] for entry in root if not entry[1])
        self.full_entries = current
        self.ready = True
        self.generation += 1
        self.thumbnail_attempted.clear()
        self._apply_filter()
        self.path_label.setText(str(self.current_dir))
        self.up_button.setEnabled(self.current_dir != self.root_dir)
        self.update_count()
        self.prefetch_viewer()
        self.reflow()
        self.update_watches()
        self.directory_stamps.clear()
        self.check_directories()

    def go_up(self) -> None:
        if self.current_dir != self.root_dir:
            self.current_dir = self.current_dir.parent
            self.start_scan()

    def open_entry(self, entry: tuple) -> None:
        path, is_dir = entry[:2]
        if is_dir:
            resolved = path.resolve()
            if resolved != self.root_dir and self.root_dir not in resolved.parents:
                self.log("Cannot browse outside the source directory.")
                return
            self.current_dir = resolved
            self.start_scan()
        else:
            self.show_file(path)

    def update_count(self) -> None:
        self.count_label.setText(f"{len(self.file_queue)} files | {len(self.entries)} items")

    # ---[ Properties ]--- #
    def show_properties(self) -> None:
        paths = [e[0] for e in self.entries if e[0] in self.selected]
        if not paths and self.file_queue:
            paths = [self.file_queue[0]]
        if not paths:
            self.log("No file selected.")
            return
        for path in paths:
            try:
                st = path.stat()
            except OSError as error:
                self.log(f"Cannot stat {path.name}: {error}")
                continue
            created = getattr(st, "st_birthtime", None)
            if created is None:
                created = st.st_ctime
            self.log(f"Properties: {path.name}")
            self.log(f"   Path: {path}")
            self.log(f"   Size: {st.st_size} bytes")
            self.log(f"   Created: {format_ts(created)}")
            self.log(f"   Modified: {format_ts(st.st_mtime)}")
            if path.is_file():
                mime = self.mime_db.mimeTypeForFile(str(path)).name()
                if mime.startswith("image/"):
                    taken = exif_datetime(path)
                    if taken:
                        self.log(f"   Photo taken: {taken}")
            self.log("")

    # ---[ File Operations ]--- #
    def file_key(self, path: Path) -> tuple | None:
        try:
            stat = path.stat()
            return str(path), stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns
        except OSError:
            return None

    def move_next(self, key: str) -> None:
        selected_files = [entry[0] for entry in self.entries if entry[0] in self.selected and not entry[1]]
        if not self.ready or (not selected_files and not self.file_queue):
            self.log("Directory is loading or no files remain.")
            return
        if len(selected_files) > 1:
            self.move_selected(key, selected_files)
            return
        source = selected_files[0] if selected_files else self.file_queue[0]
        destination_dir = self._location_paths[key]
        destination = destination_dir / source.name
        if not destination_dir.is_dir():
            self.log(f"Not a directory: {destination_dir}")
            return
        try:
            move_path(source, destination)
        except FileExistsError:
            self.log(f"Already exists: {destination.name}")
            return
        except OSError as error:
            self.log(f"Move failed: {error}")
            return
        try:
            self.file_queue.remove(source)
        except ValueError:
            pass
        self.history.append((source, destination))
        self.remove_entry(source)
        self.update_count()
        self.log(f"Moved {source.name} into {destination_dir}")
        self.prefetch_viewer()

    def move_selected(self, key: str, paths: list[Path]) -> None:
        destination_dir = self._location_paths[key]
        if not destination_dir.is_dir():
            self.log(f"Not a directory: {destination_dir}")
            return
        moved_paths = []
        for source in paths:
            destination = destination_dir / source.name
            try:
                move_path(source, destination)
            except FileExistsError:
                self.log(f"Already exists: {destination.name}")
                continue
            except OSError as error:
                self.log(f"Move failed for {source.name}: {error}")
                continue
            self.history.append((source, destination))
            moved_paths.append(source)
            self.selected.discard(source)
            self.log(f"Moved {source.name} into {destination_dir}")
        if moved_paths:
            moved = set(moved_paths)
            self.file_queue = deque(path for path in self.file_queue if path not in moved)
            self.remove_entries(moved_paths)
            self.update_count()
            self.canvas.update()
            self.update_watches()
            self.schedule_thumbnails()
            self.prefetch_viewer()

    def remove_entries(self, paths: list[Path]) -> None:
        remove = set(paths)
        self.full_entries = [entry for entry in self.full_entries if entry[0] not in remove]
        self._apply_filter()

    def remove_entry(self, path: Path) -> None:
        if path.parent.resolve() == self.current_dir.resolve():
            self.remove_entries([path])

    def undo_move(self) -> None:
        if not self.history:
            self.log("Nothing to undo.")
            return
        original, moved = self.history[-1]
        try:
            move_path(moved, original)
        except FileExistsError:
            self.log(f"Cannot undo: destination already exists: {original.name}")
            return
        except OSError as error:
            self.log(f"Undo failed: {error}")
            return
        self.history.pop()
        if original.parent.resolve() == self.root_dir and original not in self.file_queue:
            self.file_queue.appendleft(original)
        self.selected.add(original)
        self.add_entry(original)
        self.canvas.update()
        self.update_count()
        self.log(f"Restored: {original.name}")
        self.prefetch_viewer()

    def add_entry(self, path: Path) -> None:
        if (path.parent.resolve() != self.current_dir.resolve() or not path.is_file()
                or any(entry[0] == path for entry in self.full_entries)):
            return
        collator = QCollator()
        collator.setNumericMode(True)
        collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        collator.setIgnorePunctuation(False)
        base, extension = split_name(path.name)
        entry = (path, False, collator.sortKey(base), collator.sortKey(extension))
        low, high = 0, len(self.full_entries)
        while low < high:
            mid = (low + high) // 2
            if compare_entries(self.full_entries[mid], entry) <= 0:
                low = mid + 1
            else:
                high = mid
        self.full_entries.insert(low, entry)
        self.thumbnail_attempted = {key for key in self.thumbnail_attempted if key[0] != str(path)}
        self._apply_filter()
        cached_key = self.file_key(path)
        if cached_key in self.thumbnail_cache:
            self.canvas.set_thumbnail(path, self.thumbnail_cache[cached_key])
        self.schedule_thumbnails()

    # ---[ Thumbnail Loading ]--- #
    def schedule_thumbnails(self, *_args) -> None:
        self.thumb_timer.start()

    def load_visible_thumbnails(self) -> None:
        if self.viewer_active or not self.entries:
            return
        first, last = self.canvas.visible_range(
            self.scroll.verticalScrollBar().value(), self.scroll.viewport().height()
        )
        for path, is_dir, *_ in self.entries[first:last]:
            if is_dir:
                continue
            key = self.file_key(path)
            if key is None:
                continue
            cached = self.thumbnail_cache.get(key)
            if cached is not None:
                self.thumbnail_cache.move_to_end(key)
                self.canvas.set_thumbnail(path, cached)
            elif key not in self.thumbnail_attempted:
                self.thumbnail_attempted.add(key)
                self.pool.start(ThumbnailJob(path, self.generation, key, self.signals), -1)

    def thumbnail_finished(self, generation: int, key: tuple, image: QImage) -> None:
        if generation != self.generation or image.isNull():
            return
        self.thumbnail_cache[key] = image
        self.thumbnail_cache.move_to_end(key)
        while len(self.thumbnail_cache) > CACHE_LIMIT:
            evicted, _ = self.thumbnail_cache.popitem(last=False)
            self.thumbnail_attempted.discard(evicted)
        path = Path(key[0])
        if path in self.entry_paths:
            self.canvas.set_thumbnail(path, image)

    # ---[ Fullscreen Viewer ]--- #
    def screen_size(self) -> QSize:
        screen = QApplication.primaryScreen()
        if screen is None:
            return QSize(1920, 1080)
        rect, ratio = screen.geometry(), screen.devicePixelRatio()
        return QSize(int(rect.width() * ratio), int(rect.height() * ratio))

    def queue_viewer_load(self, path: Path, key: tuple) -> None:
        if key in self.viewer_cache or key in self.viewer_pending:
            return
        self.viewer_pending.add(key)
        self.pool.start(ViewerJob(path, key, self.screen_size(), self.signals), 10)

    def prefetch_viewer(self) -> None:
        if self.file_queue:
            path = self.file_queue[0]
            if not self.mime_db.mimeTypeForFile(str(path)).name().startswith("video/"):
                key = self.file_key(path)
                if key is not None:
                    self.queue_viewer_load(path, key)

    def show_file(self, path: Path) -> None:
        if not path.is_file():
            self.log(f"File is no longer available: {path.name}")
            return
        try:
            mime = self.mime_db.mimeTypeForFile(
                str(path), QMimeDatabase.MatchMode.MatchDefault
            ).name()
        except (OSError, RuntimeError) as error:
            self.log(f"Cannot identify {path.name}: {error}")
            return
        if mime.startswith("video/"):
            player = shutil.which("vlc")
            if not player:
                self.log("VLC is not installed or is not on PATH.")
            else:
                try:
                    subprocess.Popen([player, str(path)], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
                except OSError as error:
                    self.log(f"Could not start VLC: {error}")
            return
        if not mime.startswith("image/"):
            self.log(f"Unsupported file type: {mime} ({path.name})")
            return
        key = self.file_key(path)
        if key is None:
            self.log(f"File is no longer available: {path.name}")
            return
        if not self.viewer_active:
            self.restore_maximized = self.isMaximized()
            self.restore_geometry = self.geometry()
        self.viewer_active, self.viewer_key = True, key
        self.stack.setCurrentWidget(self.viewer)
        self.viewer_image = self.viewer_cache.get(key)
        if self.viewer_image is None:
            self.viewer_image = self.thumbnail_cache.get(key)
        self.viewer.setText("Loading image..." if self.viewer_image is None else "")
        self.update_viewer()
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self.queue_viewer_load(path, key)
        QTimer.singleShot(0, lambda: (self.viewer.setFocus(Qt.FocusReason.ActiveWindowFocusReason), self.activateWindow()))

    def viewer_finished(self, key: tuple, image: QImage) -> None:
        self.viewer_pending.discard(key)
        if image.isNull():
            if self.viewer_active and self.viewer_key == key:
                self.viewer.setText("Unable to load image")
            return
        self.viewer_cache[key] = image
        self.viewer_cache.move_to_end(key)
        while len(self.viewer_cache) > VIEW_CACHE_LIMIT:
            self.viewer_cache.popitem(last=False)
        if self.viewer_active and self.viewer_key == key:
            self.viewer_image = image
            self.update_viewer()

    def update_viewer(self) -> None:
        if self.viewer_image is None:
            return
        pixmap = QPixmap.fromImage(self.viewer_image)
        self.viewer.setPixmap(pixmap.scaled(
            self.viewer.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation
        ))

    def close_viewer(self) -> None:
        if not self.viewer_active:
            return
        self.viewer_active = False
        self.viewer_key = self.viewer_image = None
        self.viewer.clear()
        self.stack.setCurrentWidget(self.pages)
        self.pages.setVisible(True)
        QTimer.singleShot(0, self.restore_window_state)
        self.schedule_thumbnails()

    def restore_window_state(self) -> None:
        # Clear fullscreen first; then explicitly restore the previous geometry/state.
        self.setWindowState(Qt.WindowState.WindowNoState)
        self.showNormal()
        self.setGeometry(self.restore_geometry)
        if self.restore_maximized:
            self.setWindowState(Qt.WindowState.WindowMaximized)
            self.showMaximized()
        self.raise_()
        self.activateWindow()
        self.canvas.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    # ---[ Zoom / Layout ]--- #
    def _apply_zoom(self) -> None:
        self.canvas.set_zoom(self.zoom_size)
        self.zoom_label.setText(f"{round(self.zoom_size / INITIAL_ZOOM * 100)}%")
        self.reflow()

    def set_zoom(self, size: int) -> None:
        self.zoom_size = max(MIN_ZOOM, min(MAX_ZOOM, size))
        self._apply_zoom()

    def change_zoom(self, direction: int) -> None:
        self.set_zoom(self.zoom_size + direction * 24)

    def reflow(self) -> None:
        if hasattr(self, "scroll"):
            self.canvas.reflow(self.scroll.viewport().width())
            self.schedule_thumbnails()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.reflow()
        if self.viewer_active:
            self.update_viewer()

    # ---[ Lifecycle ]--- #
    def closeEvent(self, event) -> None:
        self.thumb_timer.stop()
        self.watch_timer.stop()
        self.poll_timer.stop()
        self.pool.clear()
        event.accept()


# ---[ Main ]--- #
def main() -> int:
    try:
        with CONFIG_FILE.open("rb") as file:
            config.full_config = tomllib.load(file)
        config.controls = config.full_config["controls"]
        config.locations = config.full_config["locations"]
        config.source_dir = Path(config.locations["source_dir"]).expanduser().resolve()
    except (OSError, KeyError, TypeError, tomllib.TOMLDecodeError) as error:
        print(f"Failed to load configuration '{CONFIG_FILE}': {error}")
        return 1

    if not config.source_dir.is_dir():
        print(f"Not a directory: {config.source_dir}")
        return 1

    app = QApplication(sys.argv)
    app.setApplicationName("MoveMaker")
    window = MoveMakerWindow()
    window.showMaximized()
    return app.exec()


# ---[ Entry Point ]--- #
if __name__ == "__main__":
    sys.exit(main())