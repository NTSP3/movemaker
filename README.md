# MoveMaker

Fast, keyboard-driven image organizer with a dockable log panel.
Built with PySide6. Runs on Linux, Windows, and macOS.

## License

GPLv3 or later. See `LICENSE.txt`.

## Install

    pip install movemaker

Or from source:

    pip install .
    movemaker

## Running

    movemaker                    # console script (after pip install)
    python -m movemaker          # module mode (same thing)
    python -m movemaker --config PATH

## Config

You need a `config.toml` file. See `docs/config.md` for the full schema.

Search order (first hit wins):

1. `--config PATH` if given on the command line
   (relative to the current working directory, or absolute)
2. `~/.config/movemaker/config.toml` (Linux)
   `%APPDATA%/movemaker/config.toml` (Windows)
   `~/Library/Application Support/movemaker/config.toml` (macOS)
3. `config.toml` next to the `movemaker` package directory
   (source checkouts only; skipped when installed under `site-packages`)

If none is found, MoveMaker prints an error to stderr and exits
without opening the GUI and without writing logs.

## Command-line

    movemaker                    # auto-discover config.toml
    movemaker --config PATH      # explicit path (relative to CWD or absolute)

`--config` falls back to the user config dir, then the app dir, before
erroring out.

## Optional external tools

- `ffmpegthumbnailer` - video thumbnails
- `exiftool` - EXIF date extraction (fallback when Pillow is absent)
- `vlc` - video playback
- `Pillow` (`pip install movemaker[exif]`) - faster EXIF

## Controls

Configurable via `[controls]` in `config.toml`. Defaults:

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

## Optional: log to disk

Enable via `[log]` in `config.toml`:

    [log]
    enable = true
    logfile = "logs/"          # relative -> CWD; trailing / -> auto-named

See `docs/config.md` for details.