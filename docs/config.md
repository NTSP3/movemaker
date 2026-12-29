# MoveMaker configuration

MoveMaker reads a TOML file named `config.toml`. Discovery order:

1. Next to the script/module
2. Current working directory
3. `~/.config/movemaker/config.toml`
4. `%APPDATA%/movemaker/config.toml` (Windows)
5. `~/Library/Application Support/movemaker/config.toml` (macOS)

All sections except `[locations]` are optional and default as documented
below.

## `[settings]`

| Key                 | Type    | Default | Description                                                                                                   |
|---------------------|---------|---------|---------------------------------------------------------------------------------------------------------------|
| `unit`              | string  | `"mb"`  | Size display unit. One of `b`, `kb`, `mb`, `gb`, `tb`.                                                        |
| `collision_handling`| bool    | `false` | When a file with the same name exists at the destination: compare data; if identical, delete source; else add `(n)` before extensions. |
| `collision_perm_del`| bool    | `false` | Only used when a file with the same name exists in `trash_dir`. If true: identical data -> permanently delete source (no undo); different data -> do nothing. If false: do nothing. |

## `[controls]`

Maps an action name to a single-key binding. All keys are single
characters.

Action names:

- `view` - open the first selected image (or first file in queue) in viewer
- `undo` - undo the last move
- `delete` - move selected (or first queued) file to `trash_dir`
- `stop` - close the application
- `refresh` - rescan source and current directory
- `directory_toggle` - show/hide subdirectories in the file list
- `properties` - print file properties to the log

Example:

    [controls]
    view = "v"
    undo = "z"
    delete = "d"
    stop = ","
    refresh = "r"
    directory_toggle = "/"
    properties = "p"

## `[locations]`

Two special keys plus any number of single-character destination keys.

| Key         | Description                                                                 |
|-------------|-----------------------------------------------------------------------------|
| `source_dir`| Root directory MoveMaker scans. Files shown and moved come from here.       |
| `trash_dir` | Destination for the `delete` action. Optional.                              |
| (single char)| Destination for moving the selected file(s). Use one character, e.g. `a`. |

Example:

    [locations]
    source_dir = "/home/user/Pictures/"
    trash_dir = "/home/user/Pictures/??DELETED/"
    a = "/home/user/Pictures/Animals/"
    b = "/home/user/Pictures/Birthdays/"

## `[colors]`

| Key          | Type | Default | Description                                                         |
|--------------|------|---------|---------------------------------------------------------------------|
| `display`    | bool | `false` | If true, print the active foreground/background table after Locations. |

### `[colors.foreground]`

Map of category name (or single-character location key) to a color name.
Category defaults are used when no per-location color is defined.

Categories: `info`, `move`, `delete`, `undo`, `error`, `properties`.

Available color names (standard 16 ANSI palette):

`black`, `red`, `green`, `yellow`, `brown`, `blue`, `magenta`, `purple`,
`cyan`, `white`, `light_black`, `gray`, `grey`, `light_red`, `light_green`,
`light_yellow`, `light_blue`, `light_magenta`, `light_purple`, `light_cyan`,
`light_white`.

Prefix any name with `bold_` to make it bold (e.g. `bold_red`,
`bold_white`).

Example:

    [colors.foreground]
    undo = "light_green"
    move = "purple"
    delete = "light_red"
    error = "bold_red"
    properties = "bold_white"
    a = "brown"

### `[colors.background]`

Same color name set as `foreground` (bold prefix is ignored). Category
defaults apply as above; per-location overrides work the same way.

Example:

    [colors.background]
    error = "white"

## `[log]`

| Key       | Type   | Default | Description                                                                                                                       |
|-----------|--------|---------|-----------------------------------------------------------------------------------------------------------------------------------|
| `enable`  | bool   | `true`  | When false, the log panel is hidden and all log calls are no-ops (no panel writes, no file writes).                               |
| `logfile` | string | `""`    | Empty disables file logging. Relative paths are resolved against the process's current working directory. Trailing `/` or `\` (or an existing directory) triggers auto-named `movemaker_DDMMYYYY-HHMM.log` inside. Parent directories are created; failures are logged and disable file logging without crashing. |

Example:

    [log]
    enable = true
    logfile = "logs/"

## Full example

    [settings]
    unit = "kb"
    collision_handling = true
    collision_perm_del = false

    [controls]
    view = "v"
    undo = "z"
    delete = "d"
    stop = ","
    refresh = "r"
    directory_toggle = "/"
    properties = "p"

    [colors]
    display = true

    [colors.foreground]
    undo = "light_green"
    move = "purple"
    delete = "light_red"
    error = "bold_red"
    properties = "bold_white"
    a = "brown"

    [colors.background]
    error = "white"

    [log]
    enable = true
    logfile = "logs/"

    [locations]
    source_dir = "/home/user/Pictures/"
    trash_dir = "/home/user/Pictures/??DELETED/"
    a = "/home/user/Pictures/Animals/"
    b = "/home/user/Pictures/Birthdays/"