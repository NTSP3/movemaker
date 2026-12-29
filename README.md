# MoveMaker

Fast, keyboard-driven image organizer with a dockable log panel.
Built with PySide6. Runs on Linux, Windows, and macOS.

## Install

    pip install movemaker

Or from source:

    pip install .
    movemaker

You also need a `config.toml` file. MoveMaker searches, in order:

1. Next to the script/module (`movemaker.py`)
2. Current working directory
3. `~/.config/movemaker/config.toml` (Linux)
4. `%APPDATA%/movemaker/config.toml` (Windows)
5. `~/Library/Application Support/movemaker/config.toml` (macOS)

## Optional external tools

- `ffmpegthumbnailer` - video thumbnails
- `exiftool` - EXIF date extraction (fallback when Pillow is absent)
- `vlc` - video playback
- `Pillow` (`pip install movemaker[exif]`) - faster EXIF

## Controls

Configurable via `[controls]`. Defaults:

| Action             | Key |
|--------------------|-----|
| view               | v   |
| undo               | z   |
| delete             | d   |
| stop               | ,   |
| refresh            | r   |
| directory_toggle   | /   |
| properties         | p   |

Single-character location keys from `[locations]` move the selected file(s)
to that destination. `delete` moves into `trash_dir`.

## Log panel

The Log panel can be docked at the top, bottom, left, or right edge of the
file view, or floated freely. Drag its titlebar to move it; drop near an
edge to dock. Small buttons on the titlebar do the same.

The panel has a block cursor you can navigate with arrow keys. Shift +
arrow selects. PageUp / PageDown move by one page.

## Config

See `docs/config.md` for the full schema.
