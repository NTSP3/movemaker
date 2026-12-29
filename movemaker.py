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
import threading
import tomllib
from collections import OrderedDict, deque
from datetime import datetime
from functools import cmp_to_key
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Qt, QSize, QRect, QPoint, QPointF, QObject, Signal, QRunnable, QThreadPool,
    QCollator, QTimer, QEvent, QFileSystemWatcher, QMimeDatabase
)
from PySide6.QtGui import (
    QImage, QImageReader, QPixmap, QPalette, QColor, QPainter,
    QFont, QFontDatabase, QFontMetrics, QTextCharFormat, QTextCursor
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QPushButton, QLabel, QPlainTextEdit, QSplitter, QScrollArea,
    QStyle, QFrame, QLineEdit, QMessageBox
)

try:
    from PIL import Image as _PILImage
except ImportError:
    _PILImage = None

# ---[ Variables ]--- #
CONFIG_FILE: Path | None = None  # resolved in main()
THUMB_SIZE: int = 384
CACHE_LIMIT: int = 72
VIEW_CACHE_LIMIT: int = 1
INITIAL_ZOOM: int = 160
MIN_ZOOM: int = 80
MAX_ZOOM: int = 512
MIN_GAP: int = 18
VIEWER_MAX_PIXELS: int = 16_000_000
GRIP_SIZE: int = 14
DRAG_THRESHOLD: int = 8
DOCK_EDGE: int = 60
VIDEO_THUMBNAILER: str | None = shutil.which("ffmpegthumbnailer")
EXIFTOOL: str | None = shutil.which("exiftool")
VLC: str | None = shutil.which("vlc")

_SIZE_UNITS: dict[str, tuple[int, str]] = {
    "b": (1, "B"),
    "kb": (1024, "KB"),
    "mb": (1024 ** 2, "MB"),
    "gb": (1024 ** 3, "GB"),
    "tb": (1024 ** 4, "TB"),
}

_COLOR_HEX: dict[str, str] = {
    "black": "#000000",
    "red": "#cc0000",
    "green": "#4e9a06",
    "yellow": "#c4a000",
    "brown": "#c4a000",
    "blue": "#3465a4",
    "magenta": "#75507b",
    "purple": "#ad7fa8",
    "cyan": "#06989a",
    "white": "#d3d7cf",
    "light_black": "#555753",
    "gray": "#555753",
    "grey": "#555753",
    "light_red": "#ef2929",
    "light_green": "#8ae234",
    "light_yellow": "#fce94f",
    "light_blue": "#729fcf",
    "light_magenta": "#ad7fa8",
    "light_purple": "#ad7fa8",
    "light_cyan": "#34e2e2",
    "light_white": "#eeeeec",
}

_DEFAULT_FG: str = _COLOR_HEX["white"]


# ---[ Classes ]--- #
class VERSION:
    MAJOR: int = 0
    MINOR: int = 8
    PATCH: int = 0
    VERSION: str = f"{MAJOR}.{MINOR}.{PATCH}"
    IDENTIFIER: str = "-beta"
    CODENAME: str = "+FrizzBomb"
    TAG: str = f"{VERSION}{IDENTIFIER}{CODENAME}"
    DATE_OF_LAST_CHANGE: str = "29/12/2026"
    TIME_OF_LAST_CHANGE: str = "7:45am"


class config:
    full_config: dict[str, Any]
    settings: dict[str, Any] = {}
    controls: dict[str, str] = {}
    locations: dict[str, str] = {}
    unit: str = "mb"
    source_dir: Path
    trash_dir: Path | None = None
    foreground: dict[str, str] = {}
    background: dict[str, str] = {}
    collision_handling: bool = False
    collision_perm_del: bool = False
    display_colors: bool = False
    log_enable: bool = True
    log_file: str = ""


# ---[ Signals ]--- #
def _emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except RuntimeError:
        pass


# ---[ Color Helpers ]--- #
def _resolve_color(spec: str | None) -> tuple[str | None, bool]:
    if not spec:
        return None, False
    text = str(spec).strip().casefold()
    bold = False
    if text.startswith("bold_"):
        bold = True
        text = text[5:]
    return _COLOR_HEX.get(text), bold


def _resolve_bg_color(spec: str | None) -> str | None:
    if not spec:
        return None
    text = str(spec).strip().casefold()
    if text.startswith("bold_"):
        text = text[5:]
    return _COLOR_HEX.get(text)


def _lookup_color(colors: dict[str, str], dir_key: str | None, category: str) -> str | None:
    if dir_key and dir_key in colors:
        return colors[dir_key]
    if category in colors:
        return colors[category]
    return None


def _normalize_color_section(section: Any) -> dict[str, str]:
    result: dict[str, Any] = {}
    if isinstance(section, dict):
        result.update(section)
    elif isinstance(section, list):
        for item in section:
            if isinstance(item, dict):
                result.update(item)
    return {str(k).casefold(): str(v) for k, v in result.items()}


def _to_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().casefold() in ("true", "1", "yes", "on")
    if value is None:
        return default
    return bool(value)


# ---[ MIME ]--- #
_tls = threading.local()


def mime_of(path: Path) -> str:
    db = getattr(_tls, "db", None)
    if db is None:
        db = QMimeDatabase()
        _tls.db = db
    return db.mimeTypeForFile(str(path)).name()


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


def files_identical(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        chunk = 65536
        with a.open("rb") as fa, b.open("rb") as fb:
            while True:
                ba = fa.read(chunk)
                bb = fb.read(chunk)
                if ba != bb:
                    return False
                if not ba:
                    return True
    except OSError:
        return False


def numbered_path(directory: Path, name: str) -> Path:
    base, extension = split_name(name)
    n = 1
    while True:
        candidate = directory / f"{base}({n}){extension}"
        if not os.path.lexists(candidate):
            return candidate
        n += 1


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


def format_size(size: int, unit: str) -> str:
    key = str(unit).strip().casefold()
    if len(key) <= 2 and key and key[0] in "kmgt":
        key = key[0] + "b"
    div, label = _SIZE_UNITS.get(key, _SIZE_UNITS["mb"])
    if div == 1:
        return f"{size} {label}"
    return f"{size / div:.2f} {label}"


def normalize_exif(value: Any) -> str | None:
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    text = str(value).strip()
    if not text:
        return None
    if len(text) >= 19 and text[4] == ":" and text[7] == ":":
        text = f"{text[:4]}-{text[5:7]}-{text[8:10]}{text[10:]}"
    return text


def exif_datetime(path: Path) -> str | None:
    if _PILImage is not None:
        try:
            with _PILImage.open(path) as img:
                exif = img.getexif()
                if exif:
                    value = exif.get(306)
                    try:
                        exif_ifd = exif.get_ifd(0x8769)
                    except Exception:
                        exif_ifd = None
                    if exif_ifd:
                        value = exif_ifd.get(36867) or exif_ifd.get(36868) or value
                    if value is None:
                        value = exif.get(36867)
                    if value is not None:
                        out = normalize_exif(value)
                        if out:
                            return out
        except Exception:
            pass
    if EXIFTOOL:
        for tag in ("DateTimeOriginal", "CreateDate"):
            try:
                out = subprocess.run(
                    [EXIFTOOL, "-s3", "-" + tag, str(path)],
                    capture_output=True, text=True, timeout=5
                ).stdout.strip()
                if out:
                    result = normalize_exif(out.splitlines()[0])
                    if result:
                        return result
            except (OSError, subprocess.SubprocessError):
                break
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
            _emit(self.signals.scanned, self.token, root, current, "")
        except OSError as error:
            _emit(self.signals.scanned, self.token, [], [], str(error))


class DirectoryStampJob(QRunnable):
    def __init__(self, directories: set[Path], signals: WorkerSignals):
        super().__init__()
        self.directories, self.signals = directories, signals

    def run(self) -> None:
        stamps = {directory: directory_stamp(directory) for directory in self.directories}
        _emit(self.signals.directory_stamps, stamps)


class ThumbnailJob(QRunnable):
    def __init__(self, path: Path, generation: int, key: tuple, signals: WorkerSignals):
        super().__init__()
        self.path, self.generation, self.key, self.signals = path, generation, key, signals

    def run(self) -> None:
        try:
            if mime_of(self.path).startswith("video/"):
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
        _emit(self.signals.thumbnail, self.generation, self.key, image)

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
        _emit(self.signals.viewer_image, self.key, image)


# ---[ Log Sink ]--- #
class LogToDisk:
    """Append-only writer. Silently disables itself on any I/O error."""

    def __init__(self):
        self._handle = None
        self._path: Path | None = None
        self._disabled = False

    @staticmethod
    def resolve_path(raw: str) -> Path:
        """Turn a config value into an absolute path. Relative -> CWD."""
        raw = raw.strip()
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        # Trailing separator or existing directory -> auto-generate name.
        if raw.endswith("/") or raw.endswith("\\") or p.is_dir():
            stamp = datetime.now().strftime("%d%m%Y-%H%M")
            p = p / f"movemaker_{stamp}.log"
        return p

    def open_from_config(self, raw: str) -> tuple[bool, str]:
        if not raw or not raw.strip():
            return True, ""
        try:
            path = self.resolve_path(raw)
        except OSError as error:
            self._disabled = True
            return False, f"Cannot resolve log path: {error}"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            self._disabled = True
            return False, f"Cannot create log directory {path.parent}: {error}"
        try:
            self._handle = path.open("a", encoding="utf-8")
            self._path = path
            return True, f"Recording log to {path}"
        except OSError as error:
            self._disabled = True
            return False, f"Cannot open log file {path}: {error}"

    def write(self, line: str) -> None:
        if self._handle is None or self._disabled:
            return
        try:
            self._handle.write(line + "\n")
            self._handle.flush()
        except OSError:
            self._disabled = True
            self._handle = None

    def close(self) -> None:
        if self._handle is not None:
            try:
                self._handle.close()
            except OSError:
                pass
            self._handle = None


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
class ImageViewer(QWidget):
    MAX_SCALE: float = 8.0

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._pixmap: QPixmap | None = None
        self._message: str = ""
        self._zoom: float = 1.0
        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._scaled: QPixmap | None = None
        self._sig: tuple | None = None
        self._drag: QPointF | None = None

    def show_message(self, text: str) -> None:
        self._pixmap = None
        self._scaled = None
        self._sig = None
        self._message = text
        self._reset_view()
        self.update()

    def set_pixmap(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self._message = ""
        self._scaled = None
        self._sig = None
        self._reset_view()
        self.update()

    def clear(self) -> None:
        self._pixmap = None
        self._message = ""
        self._scaled = None
        self._sig = None
        self._reset_view()
        self.update()

    def is_zoomed(self) -> bool:
        return self._zoom > 1.0001

    def zoom_in(self, anchor: QPointF | None = None) -> None:
        self._zoom_to(self._zoom * 1.25, anchor)

    def zoom_out(self, anchor: QPointF | None = None) -> None:
        if self._zoom <= 1.0:
            return
        self._zoom_to(self._zoom / 1.25, anchor)

    def reset_zoom(self) -> None:
        if self._pixmap is None:
            return
        self._reset_view()
        self._scaled = None
        self._sig = None
        self.update()

    def pan_by(self, dx: float, dy: float) -> None:
        if not self.is_zoomed() or self._pixmap is None:
            return
        self._pan_x += dx
        self._pan_y += dy
        self._clamp()
        self.update()

    def _reset_view(self) -> None:
        self._zoom = 1.0
        self._pan_x = 0.0
        self._pan_y = 0.0
        self._drag = None
        self.unsetCursor()

    def _fit(self) -> float:
        if self._pixmap is None:
            return 1.0
        pw, ph = self._pixmap.width(), self._pixmap.height()
        w, h = self.width(), self.height()
        if pw <= 0 or ph <= 0 or w <= 0 or h <= 0:
            return 1.0
        return min(w / pw, h / ph)

    def _clamp(self) -> None:
        if self._pixmap is None:
            return
        fit = self._fit()
        s_w = self._pixmap.width() * fit * self._zoom
        s_h = self._pixmap.height() * fit * self._zoom
        mx = max(0.0, (s_w - self.width()) / 2.0)
        my = max(0.0, (s_h - self.height()) / 2.0)
        self._pan_x = max(-mx, min(mx, self._pan_x))
        self._pan_y = max(-my, min(my, self._pan_y))

    def _zoom_to(self, z: float, anchor: QPointF | None) -> None:
        if self._pixmap is None:
            return
        if z < 1.0:
            z = 1.0
        if z == self._zoom:
            return
        fit = self._fit()
        pw, ph = self._pixmap.width(), self._pixmap.height()
        scale = fit * z
        if z > self._zoom and (scale > self.MAX_SCALE or pw * ph * scale * scale > VIEWER_MAX_PIXELS):
            return
        w, h = self.width(), self.height()
        old_scale = fit * self._zoom
        s_w, s_h = pw * old_scale, ph * old_scale
        n_w, n_h = pw * fit * z, ph * fit * z
        ax, ay = (anchor.x(), anchor.y()) if anchor is not None else (w / 2.0, h / 2.0)
        tx = (w - s_w) / 2.0 + self._pan_x
        ty = (h - s_h) / 2.0 + self._pan_y
        if old_scale > 0:
            ux = (ax - tx) / old_scale
            uy = (ay - ty) / old_scale
        else:
            ux = uy = 0.0
        self._pan_x = (ax - ux * fit * z) - (w - n_w) / 2.0
        self._pan_y = (ay - uy * fit * z) - (h - n_h) / 2.0
        self._zoom = z
        self._scaled = None
        self._sig = None
        self._clamp()
        self.update()

    def _ensure_scaled(self) -> QPixmap | None:
        pm = self._pixmap
        if pm is None or pm.isNull():
            return None
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return None
        sig = (pm.cacheKey(), w, h, self._zoom)
        if self._scaled is not None and self._sig == sig:
            return self._scaled
        fit = self._fit()
        tw = max(1, int(round(pm.width() * fit * self._zoom)))
        th = max(1, int(round(pm.height() * fit * self._zoom)))
        if tw == pm.width() and th == pm.height():
            scaled = pm
        else:
            scaled = pm.scaled(
                tw, th, Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        self._scaled = scaled
        self._sig = sig
        return scaled

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(event.rect(), Qt.GlobalColor.black)
        scaled = self._ensure_scaled()
        if scaled is None:
            if self._message:
                painter.setPen(QColor(170, 170, 170))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._message)
            return
        w, h = self.width(), self.height()
        x = (w - scaled.width()) / 2.0 + self._pan_x
        y = (h - scaled.height()) / 2.0 + self._pan_y
        painter.drawPixmap(int(round(x)), int(round(y)), scaled)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._scaled = None
        self._sig = None
        self._clamp()

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if event.angleDelta().y() > 0:
                self.zoom_in(event.position())
            else:
                self.zoom_out(event.position())
            event.accept()
        else:
            event.ignore()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.is_zoomed():
            self._drag = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            pos = event.position()
            self.pan_by(pos.x() - self._drag.x(), pos.y() - self._drag.y())
            self._drag = pos
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            self._drag = None
            self.unsetCursor()
            event.accept()
        else:
            super().mouseReleaseEvent(event)


# ---[ Log Panel ]--- #
class CornerGrip(QWidget):
    def __init__(self, target: QWidget, parent=None):
        super().__init__(parent)
        self.target = target
        self.setFixedSize(GRIP_SIZE, GRIP_SIZE)
        self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        self._origin = None
        self._size = None
        self._active = False

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.globalPosition()
            self._size = self.target.size()
            self._active = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._active and self._origin is not None and self._size is not None:
            delta = event.globalPosition() - self._origin
            new_size = self._size + QSize(int(delta.x()), int(delta.y()))
            new_size = new_size.expandedTo(QSize(240, 120))
            self.target.resize(new_size)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._active = False
        self._origin = None
        self._size = None
        event.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setPen(QColor(180, 180, 180))
        w, h = self.width(), self.height()
        for i in range(3):
            offset = i * 3
            painter.drawLine(w - 3 - offset, h - 1, w - 1, h - 3 - offset)
        painter.end()


class LogPanel(QFrame):
    """Dockable/floatable log panel. Emits drag and dock signals."""
    dock_requested = Signal(str)
    drag_started = Signal(QPoint)
    drag_moved = Signal(QPoint)
    drag_ended = Signal(QPoint)

    def __init__(self, text_edit: QPlainTextEdit, parent=None):
        super().__init__(parent)
        self.text_edit = text_edit
        self._floating = False
        self._drag_state: str | None = None
        self._press_global = QPoint()
        self._build()

    def _build(self) -> None:
        self.setObjectName("LogPanel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = QWidget()
        self.header.setObjectName("LogHeader")
        self.header.setStyleSheet(
            "#LogHeader { background: #2c2c2c; border-bottom: 1px solid #444; }"
            "#LogHeader QLabel { color: #eee; font-weight: bold; }"
            "#LogHeader QPushButton { background: #444; color: #eee; "
            "border: 1px solid #555; }"
            "#LogHeader QPushButton:hover { background: #555; }"
        )
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(4, 2, 4, 2)
        header_layout.setSpacing(2)

        self.title_label = QLabel("Log")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header_layout.addWidget(self.title_label)
        header_layout.addStretch()

        for pos, sym, tip in [
            ("top", "^", "Dock to top"),
            ("bottom", "v", "Dock to bottom"),
            ("left", "<", "Dock to left"),
            ("right", ">", "Dock to right"),
        ]:
            btn = QPushButton(sym)
            btn.setFixedSize(20, 20)
            btn.setToolTip(tip)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda checked=False, p=pos: self.dock_requested.emit(p))
            header_layout.addWidget(btn)

        self.float_btn = QPushButton("F")
        self.float_btn.setFixedSize(20, 20)
        self.float_btn.setToolTip("Toggle floating")
        self.float_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.float_btn.clicked.connect(self._toggle_float_click)
        header_layout.addWidget(self.float_btn)

        layout.addWidget(self.header)
        layout.addWidget(self.text_edit, 1)

        self.grip = CornerGrip(self, self)
        self.grip.setVisible(False)
        self.header.installEventFilter(self)

    def _toggle_float_click(self) -> None:
        # Reuse the drag-ended pathway with a special "toggle" request.
        if self._floating:
            self.dock_requested.emit("__redock__")
        else:
            self.drag_started.emit(self.mapToGlobal(QPoint(0, 0)))
            self.drag_ended.emit(self.mapToGlobal(QPoint(0, 0)))

    def is_floating(self) -> bool:
        return self._floating

    def set_floating(self, floating: bool) -> None:
        self._floating = floating
        self.grip.setVisible(floating)
        if floating:
            self.setFrameShape(QFrame.Shape.NoFrame)
            self.setStyleSheet(
                "#LogPanel { background: #222; border: 2px solid #888; }"
            )
            self._position_grip()
        else:
            self.setFrameShape(QFrame.Shape.StyledPanel)
            self.setStyleSheet("")

    def _position_grip(self) -> None:
        self.grip.move(self.width() - self.grip.width(),
                       self.height() - self.grip.height())
        self.grip.raise_()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._floating:
            self._position_grip()

    def eventFilter(self, obj, event) -> bool:
        if obj is not self.header:
            return super().eventFilter(obj, event)
        t = event.type()
        if t == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._press_global = event.globalPosition().toPoint()
            self._drag_state = "pressed"
            self.header.grabMouse()
            return True
        if t == QEvent.Type.MouseMove:
            cur = event.globalPosition().toPoint()
            if self._drag_state == "pressed":
                if (cur - self._press_global).manhattanLength() > DRAG_THRESHOLD:
                    self._drag_state = "dragging"
                    self.drag_started.emit(self._press_global)
                return True
            if self._drag_state == "dragging":
                self.drag_moved.emit(cur)
                return True
        if t == QEvent.Type.MouseButtonRelease and self._drag_state is not None:
            self.header.releaseMouse()
            if self._drag_state == "dragging":
                self.drag_ended.emit(event.globalPosition().toPoint())
            self._drag_state = None
            return True
        return super().eventFilter(obj, event)


# ---[ Main Window ]--- #
class MoveMakerWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.root_dir = config.source_dir
        self.current_dir = self.root_dir
        self.controls, self.locations = config.controls, config.locations
        self._location_paths: dict[str, Path] = {
            str(k).casefold(): Path(v).expanduser()
            for k, v in self.locations.items() if len(str(k)) == 1
        }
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
        self.viewer_active = self.ready = False
        self.zoom_size = INITIAL_ZOOM
        self.selected: set[Path] = set()
        self.anchor_index = -1
        self._dock_position: str = "bottom"
        self._drag_offset = QPoint()

        self.log_sink = LogToDisk()
        self._log_file_status: tuple[bool, str] = (True, "")
        if config.log_enable and config.log_file:
            self._log_file_status = self.log_sink.open_from_config(config.log_file)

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
        self._viewer_target = self._viewer_target_size()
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
        self.log("")
        self.log(f"Source directory: {self.root_dir}")
        self.log(f"Trash directory: {config.trash_dir if config.trash_dir else '(not configured)'}")
        self.log(f"Collision handling: {'enabled' if config.collision_handling else 'disabled'}")
        self.log(f"Collision perm delete: {'enabled' if config.collision_perm_del else 'disabled'}")
        self.log("")
        self.log("Controls:")
        for name, key in self.controls.items():
            self.log(f"   {name}: {key}")
        self.log("")
        self.log("Locations:")
        for key, path in self.locations.items():
            self.log(f"   {key}: {path}")
        if config.display_colors:
            self.log("")
            self.log("Colors:")
            if config.foreground:
                self.log("   foreground:")
                for k, v in config.foreground.items():
                    self.log(f"      {k}: {v}")
            if config.background:
                self.log("   background:")
                for k, v in config.background.items():
                    self.log(f"      {k}: {v}")
        self.log("")
        if not self._log_file_status[0]:
            self.log(self._log_file_status[1], "error")
        elif self._log_file_status[1]:
            self.log(self._log_file_status[1], "info")
        QTimer.singleShot(0, self.start_scan)
        QTimer.singleShot(0, lambda: self.canvas.setFocus(Qt.FocusReason.ActiveWindowFocusReason))

    # ---[ Key Maps ]--- #
    def _init_key_maps(self) -> None:
        keys = {str(v).casefold() for v in self.controls.values()}
        keys.update(self._location_paths)
        self._bound_keys = keys
        mapping = {
            "stop": self.close,
            "view": self.view_next,
            "undo": self.undo_move,
            "delete": self.delete_next,
            "refresh": self.start_scan,
            "properties": self.show_properties,
            "directory_toggle": self.toggle_dirs,
        }
        self._key_dispatch = {
            str(self.controls[name]).casefold(): handler
            for name, handler in mapping.items() if name in self.controls
        }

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

        self.path_input = QLineEdit(str(self.current_dir))
        self.path_input.setToolTip("Type a directory and press Enter")
        self.path_input.returnPressed.connect(self.navigate_from_input)

        self.count_label = QLabel("Loading...")

        self.zoom_out = QPushButton("-")
        self.zoom_out.clicked.connect(lambda: self.change_zoom(-1))
        self.zoom_out.setToolTip("Zoom out 15%")
        self.zoom_input = QLineEdit("100")
        self.zoom_input.setFixedWidth(55)
        self.zoom_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_input.setToolTip("Type percentage and press Enter")
        self.zoom_input.returnPressed.connect(self._zoom_from_input)
        self.zoom_in = QPushButton("+")
        self.zoom_in.clicked.connect(lambda: self.change_zoom(1))
        self.zoom_in.setToolTip("Zoom in 15%")

        bar.addWidget(self.up_button)
        bar.addWidget(self.refresh_button)
        bar.addWidget(self.path_input, 1)
        bar.addWidget(self.count_label)
        bar.addWidget(self.zoom_out)
        bar.addWidget(self.zoom_input)
        bar.addWidget(self.zoom_in)
        layout.addLayout(bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.viewport().setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.canvas = TileCanvas(self)
        self.scroll.setWidget(self.canvas)
        self.scroll.verticalScrollBar().valueChanged.connect(self.schedule_thumbnails)

        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(400)
        self.console.setMinimumHeight(85)
        self.console.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.console.setTabChangesFocus(True)
        self.console.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        palette = self.console.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(20, 20, 20))
        palette.setColor(QPalette.ColorRole.Text, QColor(220, 220, 220))
        self.console.setPalette(palette)
        # Block-ish cursor: width matches one character cell.
        metrics = QFontMetrics(self.console.font())
        self.console.setCursorWidth(max(6, metrics.horizontalAdvance("M")))

        self.log_panel = LogPanel(self.console, self)
        self.log_panel.dock_requested.connect(self._on_dock_requested)
        self.log_panel.drag_started.connect(self._on_log_drag_start)
        self.log_panel.drag_moved.connect(self._on_log_drag_move)
        self.log_panel.drag_ended.connect(self._on_log_drag_end)

        self.container_splitter = QSplitter(Qt.Orientation.Vertical)
        self.container_splitter.addWidget(self.scroll)
        self.container_splitter.addWidget(self.log_panel)
        self.container_splitter.setStretchFactor(0, 5)
        self.container_splitter.setStretchFactor(1, 1)
        self.container_splitter.setSizes([650, 140])
        layout.addWidget(self.container_splitter, 1)

        self.setCentralWidget(self.pages)

        # Explicit tab order so Tab always cycles predictably.
        QWidget.setTabOrder(self.up_button, self.refresh_button)
        QWidget.setTabOrder(self.refresh_button, self.path_input)
        QWidget.setTabOrder(self.path_input, self.zoom_out)
        QWidget.setTabOrder(self.zoom_out, self.zoom_input)
        QWidget.setTabOrder(self.zoom_input, self.zoom_in)
        QWidget.setTabOrder(self.zoom_in, self.canvas)
        QWidget.setTabOrder(self.canvas, self.console)
        QWidget.setTabOrder(self.console, self.up_button)

        self.viewer_window = QWidget(
            None,
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self.viewer_window.setStyleSheet("background: black;")
        viewer_layout = QVBoxLayout(self.viewer_window)
        viewer_layout.setContentsMargins(0, 0, 0, 0)
        self.viewer = ImageViewer()
        viewer_layout.addWidget(self.viewer)
        self.viewer_window.hide()

        self.setWindowTitle(f"MoveMaker {VERSION.TAG}")
        self.resize(1200, 800)
        self._apply_zoom()

        if not config.log_enable:
            self.log_panel.hide()

    # ---[ Log Docking ]--- #
    def _on_dock_requested(self, position: str) -> None:
        if position == "__redock__":
            self.dock_log(self._dock_position)
        else:
            self.dock_log(position)

    def _on_log_drag_start(self, global_pos: QPoint) -> None:
        if not self.log_panel.is_floating():
            self.undock_log(keep_position=True)
        self._drag_offset = global_pos - self.log_panel.mapToGlobal(QPoint(0, 0))
        self.log_panel.raise_()

    def _on_log_drag_move(self, global_pos: QPoint) -> None:
        parent = self.log_panel.parentWidget()
        if parent is None:
            return
        new_global = global_pos - self._drag_offset
        local = parent.mapFromGlobal(new_global)
        self.log_panel.move(local)

    def _on_log_drag_end(self, global_pos: QPoint) -> None:
        parent = self.pages
        local = parent.mapFromGlobal(global_pos)
        pw, ph = parent.width(), parent.height()
        if local.y() < DOCK_EDGE:
            self.dock_log("top")
        elif local.y() > ph - DOCK_EDGE:
            self.dock_log("bottom")
        elif local.x() < DOCK_EDGE:
            self.dock_log("left")
        elif local.x() > pw - DOCK_EDGE:
            self.dock_log("right")
        # else: leave floating where dropped

    def dock_log(self, position: str) -> None:
        if position not in ("top", "bottom", "left", "right"):
            position = "bottom"
        if self.log_panel.is_floating():
            self.log_panel.set_floating(False)
            self.log_panel.setParent(None)
        vertical = position in ("top", "bottom")
        self.container_splitter.setOrientation(
            Qt.Orientation.Vertical if vertical else Qt.Orientation.Horizontal
        )
        # Rebuild splitter contents from scratch to avoid stale handles.
        while self.container_splitter.count() > 0:
            w = self.container_splitter.widget(0)
            w.setParent(None)
        if position in ("top", "left"):
            self.container_splitter.addWidget(self.log_panel)
            self.container_splitter.addWidget(self.scroll)
        else:
            self.container_splitter.addWidget(self.scroll)
            self.container_splitter.addWidget(self.log_panel)
        first_is_log = position in ("top", "left")
        self.container_splitter.setStretchFactor(0, 1 if first_is_log else 5)
        self.container_splitter.setStretchFactor(1, 5 if first_is_log else 1)
        if vertical:
            sizes = [140, 650] if first_is_log else [650, 140]
        else:
            sizes = [300, 900] if first_is_log else [900, 300]
        self.container_splitter.setSizes(sizes)
        self.log_panel.show()
        self._dock_position = position

    def undock_log(self, keep_position: bool = False) -> None:
        if self.log_panel.is_floating():
            return
        if keep_position:
            global_topleft = self.log_panel.mapToGlobal(QPoint(0, 0))
            current_size = self.log_panel.size()
            self.log_panel.setParent(None)
            self.log_panel.setParent(self.pages)
            self.log_panel.set_floating(True)
            self.log_panel.resize(current_size)
            local = self.pages.mapFromGlobal(global_topleft)
            self.log_panel.move(local)
        else:
            self.log_panel.setParent(None)
            self.log_panel.setParent(self.pages)
            self.log_panel.set_floating(True)
            pw, ph = self.pages.width(), self.pages.height()
            w = min(500, max(300, pw // 2))
            h = min(200, max(120, ph // 3))
            self.log_panel.setGeometry(pw - w - 20, ph - h - 20, w, h)
        self.log_panel.raise_()
        self.log_panel.show()

    def _clamp_log_panel(self) -> None:
        if not hasattr(self, "log_panel") or not self.log_panel.is_floating():
            return
        parent = self.log_panel.parentWidget()
        if parent is None:
            return
        pw, ph = parent.width(), parent.height()
        geo = self.log_panel.geometry()
        w = min(geo.width(), pw)
        h = min(geo.height(), ph)
        x = max(0, min(geo.x(), pw - w))
        y = max(0, min(geo.y(), ph - h))
        if (x, y, w, h) != (geo.x(), geo.y(), geo.width(), geo.height()):
            self.log_panel.setGeometry(x, y, w, h)

    def log(self, message: str, category: str = "info", dir_key: str | None = None) -> None:
        if not config.log_enable:
            return
        fg_spec = _lookup_color(config.foreground, dir_key, category)
        bg_spec = _lookup_color(config.background, dir_key, category)
        fg_hex, bold = _resolve_color(fg_spec)
        bg_hex = _resolve_bg_color(bg_spec)
        if fg_hex is None:
            fg_hex = _DEFAULT_FG

        # Preserve user cursor when they are browsing or selecting.
        # Only auto-follow the tail if the cursor was already at the end
        # with no active selection.
        user_cursor = self.console.textCursor()
        was_at_end = user_cursor.atEnd()
        had_selection = user_cursor.hasSelection()

        end_cursor = QTextCursor(self.console.document())
        end_cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.console.document().isEmpty():
            end_cursor.insertText("\n")

        fmt = QTextCharFormat()
        fmt.setForeground(QColor(fg_hex))
        if bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        if bg_hex:
            fmt.setBackground(QColor(bg_hex))
        end_cursor.insertText(message if message else " ", fmt)

        if was_at_end and not had_selection:
            self.console.setTextCursor(end_cursor)
            self.console.ensureCursorVisible()

        self.log_sink.write(message)

    # ---[ Address / Zoom Input ]--- #
    def navigate_from_input(self) -> None:
        text = self.path_input.text().strip()
        if not text:
            self.path_input.setText(str(self.current_dir))
            return
        try:
            target = Path(text).expanduser().resolve()
        except (OSError, RuntimeError) as error:
            self._path_error(f"Cannot resolve path: {text}", str(error))
            return
        if not target.is_dir():
            self._path_error(f"Not a directory: {text}", "The path does not exist or is not a directory.")
            return
        if target != self.root_dir and self.root_dir not in target.parents:
            self._path_error(f"Cannot browse outside source: {text}",
                             f"Must stay under {self.root_dir}")
            return
        self.current_dir = target
        self.start_scan()

    def _path_error(self, log_msg: str, dialog_msg: str) -> None:
        self.log(log_msg, "error")
        QMessageBox.critical(self, "Invalid path", dialog_msg)
        self.path_input.setText(str(self.current_dir))

    def _zoom_from_input(self) -> None:
        text = self.zoom_input.text().strip().rstrip("%").strip()
        try:
            pct = int(text)
        except ValueError:
            self._apply_zoom()
            return
        if pct < 1:
            pct = 1
        size = int(round(pct * INITIAL_ZOOM / 100))
        self.set_zoom(size)

    # ---[ Keyboard ]--- #
    def eventFilter(self, watched, event) -> bool:
        if event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(watched, event)
        key, modifiers = event.key(), event.modifiers()
        ctrl = bool(modifiers & Qt.KeyboardModifier.ControlModifier)
        if self.viewer_active:
            text = event.text().casefold()
            handled = self._viewer_key(key, modifiers, ctrl, text)
            if handled is not None:
                return handled
            return super().eventFilter(watched, event)
        # Let console (log) handle its own keys for cursor/selection/page nav.
        if QApplication.focusWidget() is self.console:
            return super().eventFilter(watched, event)
        # Let text inputs handle their own typing.
        fw = QApplication.focusWidget()
        if isinstance(fw, QLineEdit):
            return super().eventFilter(watched, event)
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Right, Qt.Key.Key_Down):
            columns = max(1, (self.canvas.width() + MIN_GAP) // (self.canvas.tile_width + MIN_GAP))
            delta = {Qt.Key.Key_Left: -1, Qt.Key.Key_Right: 1,
                     Qt.Key.Key_Up: -columns, Qt.Key.Key_Down: columns}[key]
            self.step_selection(delta, bool(modifiers & Qt.KeyboardModifier.ShiftModifier))
            return True
        if ctrl:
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

    def _viewer_key(self, key: int, modifiers, ctrl: bool, text: str) -> bool | None:
        v = self.viewer
        if key == Qt.Key.Key_Escape:
            self.close_viewer()
            return True
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            if v.is_zoomed():
                step = max(32, v.width() // 10)
                v.pan_by(step if key == Qt.Key.Key_Left else -step, 0)
            else:
                self.viewer_neighbors(-1 if key == Qt.Key.Key_Left else 1)
            return True
        if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            if v.is_zoomed():
                step = max(32, v.height() // 10)
                v.pan_by(0, step if key == Qt.Key.Key_Up else -step)
            return True
        if ctrl:
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                v.zoom_in()
                return True
            if key == Qt.Key.Key_Minus:
                v.zoom_out()
                return True
            if key == Qt.Key.Key_0:
                v.reset_zoom()
                return True
        if modifiers == Qt.KeyboardModifier.NoModifier and len(text) == 1 and text in self._bound_keys:
            return True
        return None

    def handle_key(self, key: str) -> None:
        handler = self._key_dispatch.get(key)
        if handler is not None:
            handler()
        elif key in self._location_paths:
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
            self.log(f"Scan failed: {error}", "error")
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
        self.path_input.setText(str(self.current_dir))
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
                self.log("Cannot browse outside the source directory.", "error")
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
            self.log("No file selected.", "error")
            return
        for path in paths:
            try:
                st = path.stat()
            except OSError as error:
                self.log(f"Cannot stat {path.name}: {error}", "error")
                continue
            created = getattr(st, "st_birthtime", None)
            if created is None:
                created = st.st_ctime
            self.log(f"Properties: {path.name}", "properties")
            self.log(f"   Path: {path}", "properties")
            self.log(f"   Size: {format_size(st.st_size, config.unit)}", "properties")
            self.log(f"   Created: {format_ts(created)}", "properties")
            self.log(f"   Modified: {format_ts(st.st_mtime)}", "properties")
            if path.is_file() and mime_of(path).startswith("image/"):
                taken = exif_datetime(path)
                self.log(f"   Photo taken: {taken if taken else '(none)'}", "properties")
            self.log("", "properties")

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
            self.log("Directory is loading or no files remain.", "error")
            return
        if len(selected_files) > 1:
            self.move_selected(key, selected_files)
            return
        source = selected_files[0] if selected_files else self.file_queue[0]
        destination_dir = self._location_paths[key]
        if not destination_dir.is_dir():
            self.log(f"Not a directory: {destination_dir}", "error")
            return
        if not os.path.lexists(source):
            self.log(f"File is no longer available: {source.name}", "error")
            self.scan_token += 1
            self.remove_entry(source)
            self.update_count()
            return
        destination = destination_dir / source.name
        renamed = False
        if os.path.lexists(destination):
            if not config.collision_handling:
                self.log(f"Already exists: {destination.name}", "error")
                return
            if files_identical(source, destination):
                self.log(f"Identical file at destination: {source.name} (deleting source)", "delete")
                if self.move_to_trash(source):
                    self.scan_token += 1
                    try:
                        self.file_queue.remove(source)
                    except ValueError:
                        pass
                    self.remove_entry(source)
                    self.update_count()
                    self.prefetch_viewer()
                return
            destination = numbered_path(destination_dir, source.name)
            renamed = True
        try:
            move_path(source, destination)
        except FileExistsError:
            self.log(f"Already exists: {destination.name}", "error")
            return
        except OSError as error:
            self.log(f"Move failed: {error}", "error")
            return
        self.scan_token += 1
        try:
            self.file_queue.remove(source)
        except ValueError:
            pass
        self.history.append((source, destination))
        self.remove_entry(source)
        self.update_count()
        if renamed:
            self.log(f"Moved {source.name} -> {destination.name} into {destination_dir}", "move", key)
        else:
            self.log(f"Moved {source.name} into {destination_dir}", "move", key)
        self.prefetch_viewer()

    def move_selected(self, key: str, paths: list[Path]) -> None:
        destination_dir = self._location_paths[key]
        if not destination_dir.is_dir():
            self.log(f"Not a directory: {destination_dir}", "error")
            return
        self.scan_token += 1
        moved_paths = []
        for source in paths:
            if not os.path.lexists(source):
                self.log(f"File is no longer available: {source.name}", "error")
                self.selected.discard(source)
                continue
            destination = destination_dir / source.name
            renamed = False
            if os.path.lexists(destination):
                if not config.collision_handling:
                    self.log(f"Already exists: {destination.name}", "error")
                    continue
                if files_identical(source, destination):
                    self.log(f"Identical file at destination: {source.name} (deleting source)", "delete")
                    if self.move_to_trash(source):
                        moved_paths.append(source)
                        self.selected.discard(source)
                    continue
                destination = numbered_path(destination_dir, source.name)
                renamed = True
            try:
                move_path(source, destination)
            except FileExistsError:
                self.log(f"Already exists: {destination.name}", "error")
                continue
            except OSError as error:
                self.log(f"Move failed for {source.name}: {error}", "error")
                continue
            self.history.append((source, destination))
            moved_paths.append(source)
            self.selected.discard(source)
            if renamed:
                self.log(f"Moved {source.name} -> {destination.name} into {destination_dir}", "move", key)
            else:
                self.log(f"Moved {source.name} into {destination_dir}", "move", key)
        if moved_paths:
            self.scan_token += 1
            moved = set(moved_paths)
            self.file_queue = deque(path for path in self.file_queue if path not in moved)
            self.remove_entries(moved_paths)
            self.update_count()
            self.canvas.update()
            self.update_watches()
            self.schedule_thumbnails()
            self.prefetch_viewer()

    def move_to_trash(self, source: Path) -> bool:
        trash_dir = config.trash_dir
        if trash_dir is None:
            self.log("Trash directory is not configured.", "error")
            return False
        if not trash_dir.is_dir():
            self.log(f"Trash directory does not exist: {trash_dir}", "error")
            return False
        destination = trash_dir / source.name
        if os.path.lexists(destination):
            if config.collision_perm_del:
                if files_identical(source, destination):
                    try:
                        source.unlink()
                    except OSError as error:
                        self.log(f"Permanent delete failed: {error}", "error")
                        return False
                    self.log(f"Permanently deleted {source.name} (identical to trash copy, cannot undo)", "delete")
                    return True
                self.log(f"Trash copy differs from source: {destination.name}, nothing done", "delete")
                return False
            self.log(f"Already exists in trash: {destination.name}", "delete")
            return False
        try:
            move_path(source, destination)
        except FileExistsError:
            self.log(f"Already exists in trash: {destination.name}", "delete")
            return False
        except OSError as error:
            self.log(f"Delete failed: {error}", "error")
            return False
        self.history.append((source, destination))
        self.log(f"Deleted {source.name}", "delete")
        return True

    def delete_next(self) -> None:
        selected_files = [entry[0] for entry in self.entries if entry[0] in self.selected and not entry[1]]
        if not self.ready or (not selected_files and not self.file_queue):
            self.log("Directory is loading or no files remain.", "error")
            return
        if len(selected_files) > 1:
            self.delete_selected(selected_files)
            return
        source = selected_files[0] if selected_files else self.file_queue[0]
        if not os.path.lexists(source):
            self.log(f"File is no longer available: {source.name}", "error")
            self.scan_token += 1
            self.remove_entry(source)
            self.update_count()
            return
        if not self.move_to_trash(source):
            return
        self.scan_token += 1
        try:
            self.file_queue.remove(source)
        except ValueError:
            pass
        self.selected.discard(source)
        self.remove_entry(source)
        self.update_count()
        self.prefetch_viewer()

    def delete_selected(self, paths: list[Path]) -> None:
        self.scan_token += 1
        deleted = []
        for source in paths:
            if not os.path.lexists(source):
                self.log(f"File is no longer available: {source.name}", "error")
                self.selected.discard(source)
                continue
            if self.move_to_trash(source):
                deleted.append(source)
                self.selected.discard(source)
        if deleted:
            self.scan_token += 1
            deleted_set = set(deleted)
            self.file_queue = deque(path for path in self.file_queue if path not in deleted_set)
            self.remove_entries(deleted)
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
            self.log("Nothing to undo.", "undo")
            return
        original, moved = self.history[-1]
        if not os.path.lexists(moved):
            self.log(f"Cannot undo: source no longer exists: {moved.name}", "error")
            self.history.pop()
            return
        destination = original
        if os.path.lexists(original):
            if files_identical(moved, original):
                self.log(f"Undo: {original.name} already exists with identical content, nothing to restore", "undo")
                self.history.pop()
                return
            destination = numbered_path(original.parent, original.name)
            self.log(f"Undo: destination occupied, using {destination.name}", "undo")
        try:
            move_path(moved, destination)
        except FileExistsError:
            self.log(f"Cannot undo: destination already exists: {destination.name}", "error")
            return
        except OSError as error:
            self.log(f"Undo failed: {error}", "error")
            return
        self.scan_token += 1
        self.history.pop()
        if destination.parent.resolve() == self.root_dir and destination not in self.file_queue:
            self.file_queue.appendleft(destination)
        self.selected = {destination}
        self.add_entry(destination)
        self.canvas.update()
        self.update_count()
        if destination != original:
            self.log(f"Restored: {destination.name} (renamed from {original.name})", "undo")
        else:
            self.log(f"Restored: {destination.name}", "undo")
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

    # ---[ Viewer ]--- #
    def screen_size(self) -> QSize:
        screen = QApplication.primaryScreen()
        if screen is None:
            return QSize(1920, 1080)
        rect, ratio = screen.geometry(), screen.devicePixelRatio()
        return QSize(int(rect.width() * ratio), int(rect.height() * ratio))

    def _viewer_target_size(self) -> QSize:
        s = self.screen_size()
        area = s.width() * s.height()
        factor = min(2.0, (VIEWER_MAX_PIXELS / area) ** 0.5) if area > 0 else 2.0
        return QSize(int(s.width() * factor), int(s.height() * factor))

    def queue_viewer_load(self, path: Path, key: tuple) -> None:
        if key in self.viewer_cache or key in self.viewer_pending:
            return
        self.viewer_pending.add(key)
        self.pool.start(ViewerJob(path, key, self._viewer_target, self.signals), 10)

    def prefetch_viewer(self) -> None:
        if self.file_queue:
            path = self.file_queue[0]
            if not mime_of(path).startswith("video/"):
                key = self.file_key(path)
                if key is not None:
                    self.queue_viewer_load(path, key)

    def view_image(self, path: Path) -> None:
        key = self.file_key(path)
        if key is None:
            self.log(f"File is no longer available: {path.name}", "error")
            return
        first = not self.viewer_active
        if first:
            screen = QApplication.primaryScreen()
            if screen:
                self.viewer_window.setGeometry(screen.geometry())
            self.viewer_window.show()
            self.viewer_window.raise_()
            self.viewer_window.activateWindow()
            self.viewer_active = True
        self.viewer_key = key
        image = self.viewer_cache.get(key)
        if image is None:
            image = self.thumbnail_cache.get(key)
        if image is not None:
            self.viewer.set_pixmap(QPixmap.fromImage(image))
        else:
            self.viewer.show_message("Loading image...")
        self.queue_viewer_load(path, key)
        if first:
            QTimer.singleShot(0, lambda: (
                self.viewer_window.activateWindow(),
                self.viewer.setFocus(Qt.FocusReason.ActiveWindowFocusReason),
            ))

    def viewer_neighbors(self, direction: int) -> None:
        files = [entry[0] for entry in self.entries if not entry[1]]
        if not files:
            return
        current = Path(self.viewer_key[0]) if self.viewer_key else None
        try:
            index = files.index(current)
        except ValueError:
            index = -1 if direction > 0 else len(files)
        index += direction
        while 0 <= index < len(files):
            candidate = files[index]
            if candidate.is_file() and mime_of(candidate).startswith("image/"):
                self.view_image(candidate)
                return
            index += direction

    def viewer_finished(self, key: tuple, image: QImage) -> None:
        self.viewer_pending.discard(key)
        if image.isNull():
            if self.viewer_active and self.viewer_key == key:
                self.viewer.show_message("Unable to load image")
            return
        self.viewer_cache[key] = image
        self.viewer_cache.move_to_end(key)
        while len(self.viewer_cache) > VIEW_CACHE_LIMIT:
            self.viewer_cache.popitem(last=False)
        if self.viewer_active and self.viewer_key == key:
            self.viewer.set_pixmap(QPixmap.fromImage(image))

    def close_viewer(self) -> None:
        if not self.viewer_active:
            return
        self.viewer_active = False
        self.viewer_key = None
        self.viewer.clear()
        self.viewer_window.hide()
        self.raise_()
        self.activateWindow()
        self.canvas.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        self.schedule_thumbnails()

    def play_video(self, path: Path) -> None:
        if not VLC:
            self.log("VLC is not installed or is not on PATH.", "error")
            return
        try:
            kwargs: dict[str, Any] = {
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = (
                    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
                )
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen([VLC, str(path)], **kwargs)
        except OSError as error:
            self.log(f"Could not start VLC: {error}", "error")
            return
        self.log(f"Opened VLC with {path.name}", "info")

    def show_file(self, path: Path) -> None:
        if not path.is_file():
            self.log(f"File is no longer available: {path.name}", "error")
            return
        mime = mime_of(path)
        if mime.startswith("video/"):
            self.play_video(path)
        elif mime.startswith("image/"):
            self.view_image(path)
        else:
            self.log(f"Unsupported file type: {mime} ({path.name})", "error")

    # ---[ Zoom / Layout ]--- #
    def _apply_zoom(self) -> None:
        self.canvas.set_zoom(self.zoom_size)
        pct = round(self.zoom_size / INITIAL_ZOOM * 100)
        self.zoom_input.setText(str(pct))
        self.reflow()

    def set_zoom(self, size: int) -> None:
        self.zoom_size = max(MIN_ZOOM, min(MAX_ZOOM, size))
        self._apply_zoom()

    def change_zoom(self, direction: int) -> None:
        if direction > 0:
            new_size = int(round(self.zoom_size * 1.15))
        else:
            new_size = int(round(self.zoom_size / 1.15))
        self.set_zoom(new_size)

    def reflow(self) -> None:
        if hasattr(self, "scroll"):
            self.canvas.reflow(self.scroll.viewport().width())
            self.schedule_thumbnails()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.reflow()
        self._clamp_log_panel()

    # ---[ Lifecycle ]--- #
    def closeEvent(self, event) -> None:
        self.thumb_timer.stop()
        self.watch_timer.stop()
        self.poll_timer.stop()
        self.pool.clear()
        self.pool.waitForDone(500)
        self.log_sink.close()
        try:
            self.viewer_window.close()
        except Exception:
            pass
        event.accept()


# ---[ Config Discovery ]--- #
def find_config() -> Path | None:
    """Search multiple locations; returns None if no config exists."""
    candidates: list[Path] = []
    try:
        candidates.append(Path(__file__).resolve().with_name("config.toml"))
    except OSError:
        pass
    try:
        candidates.append(Path.cwd() / "config.toml")
    except OSError:
        pass
    try:
        candidates.append(Path.home() / ".config" / "movemaker" / "config.toml")
    except OSError:
        pass
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "movemaker" / "config.toml")
    elif sys.platform == "darwin":
        try:
            candidates.append(
                Path.home() / "Library" / "Application Support" / "movemaker" / "config.toml"
            )
        except OSError:
            pass
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


# ---[ Main ]--- #
def main() -> int:
    global CONFIG_FILE
    CONFIG_FILE = find_config()
    if CONFIG_FILE is None:
        print("No config.toml found in: script dir, CWD, or user config dir.")
        print("Create one before running MoveMaker.")
        return 1
    try:
        with CONFIG_FILE.open("rb") as file:
            config.full_config = tomllib.load(file)
        config.settings = config.full_config.get("settings", {}) or {}
        config.unit = str(config.settings.get("unit", "mb"))
        config.controls = config.full_config["controls"]
        config.locations = config.full_config["locations"]
        config.source_dir = Path(config.locations["source_dir"]).expanduser().resolve()
        config.trash_dir = (Path(config.locations["trash_dir"]).expanduser().resolve()
                            if "trash_dir" in config.locations else None)
        config.collision_handling = _to_bool(
            config.settings.get("collision_handling", False), False)
        config.collision_perm_del = _to_bool(
            config.settings.get("collision_perm_del", False), False)

        colors = config.full_config.get("colors", {}) or {}
        config.display_colors = _to_bool(colors.get("display", False), False)
        fg_raw = colors.get("foreground")
        if fg_raw is None:
            fg_raw = config.full_config.get("foreground")
        bg_raw = colors.get("background")
        if bg_raw is None:
            bg_raw = config.full_config.get("background")
        config.foreground = _normalize_color_section(fg_raw)
        config.background = _normalize_color_section(bg_raw)

        log_cfg = config.full_config.get("log", {}) or {}
        config.log_enable = _to_bool(log_cfg.get("enable", True), True)
        config.log_file = str(log_cfg.get("logfile", "") or "")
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