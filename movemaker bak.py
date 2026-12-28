#
# MoveMaker
# 18/12/2026 8:32pm
#

# ---[ Libraries ]--- #
import sys, subprocess, tty, termios, shutil, tomllib
from PySide6.QtCore import QCollator, Qt
from functools import cmp_to_key
from typing import Any
from pathlib import Path

# ---[ Variables ]--- #
CONFIG_FILE: Path = Path(__file__).resolve().parent / "config.toml"
history: list[tuple[Path, Path]] = []
collator = QCollator()

# ---[ Functions ]--- #
def print_dict(dictionary: dict[str, str]) -> None:
    for key, action in dictionary.items():
        print(f"   {key}: {action}")

def get_char() -> str:
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)

    try:
        tty.setraw(fd)
        return sys.stdin.read(1)
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)

def natural_compare(a: Path, b: Path) -> int:
    def split_name(name: str) -> tuple[str, str]:
        dot = name.find(".", 1 if name.startswith(".") else 0)

        if dot == -1:
            return name, ""

        return name[:dot], name[dot:]

    a_base, a_extension = split_name(a.name)
    b_base, b_extension = split_name(b.name)

    result = collator.compare(a_base, b_base)

    if result != 0 or (not a_extension and not b_extension):
        return result

    return collator.compare(a_extension, b_extension)

def get_ascending_file() -> Path:
    return next(
        f for f in sorted(
            (f for f in config.source_dir.iterdir() if f.is_file()),
            key=cmp_to_key(natural_compare)
        )
    )


# ---[ Classes ]--- #
class VERSION:
    MAJOR: int = 0
    MINOR: int = 2
    PATCH: int = 0
    VERSION: str = f"{MAJOR}.{MINOR}.{PATCH}"
    IDENTIFIER: str = "-alpha"
    CODENAME: str = "+Waza"
    TAG: str = f"{VERSION}{IDENTIFIER}{CODENAME}"
    DATE_OF_LAST_CHANGE: str = "26/12/2026"
    TIME_OF_LAST_CHANGE: str = "9:27am"

class config:
    full_config: dict[str, Any]
    # controls contains stuff like {"stop":"x"}
    controls: dict[str, str] = {}
    # locations contains stuff like {"d":"/trash", "e":"/home"}
    locations: dict[str, str] = {}
    source_dir: Path

# ---[ Main ]--- #
def main() -> int:
    print("MoveMaker")
    print(f"Version {VERSION.TAG}")
    print(f"Last modified on {VERSION.DATE_OF_LAST_CHANGE} at {VERSION.TIME_OF_LAST_CHANGE}\n")

    try:
        with CONFIG_FILE.open("rb") as file:
            config.full_config = tomllib.load(file)

    except Exception as e:
        print(f"Failed to load '{CONFIG_FILE}':", e)
        return -1

    config.controls = config.full_config["controls"]
    config.locations = config.full_config["locations"]
    config.source_dir = Path(config.locations["source_dir"])

    if not config.source_dir.is_dir():
        print(f"Not a directory: {config.source_dir}")
        return -1

    print("Controls:")
    print_dict(config.controls)
    print("\nLocations:")
    print_dict(config.locations)
    print(f"\nSource directory: {config.source_dir}")

    print(f"\nPress {config.controls["stop"]} anytime to stop.")

    collator.setNumericMode(True)
    collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
    collator.setIgnorePunctuation(False)

    char: str = ""
    while char != config.controls["stop"]:
        char = get_char()

        if char == config.controls["view"]:
            try:
                file: Path = get_ascending_file()
            except StopIteration:
                print("No files to view.")
                continue
            except OSError as e:
                print(f"Could not read source directory: {e}")
                continue

            try:
                subprocess.run([
                    "imv-wayland",
                    "-f",
                    "-c", "bind <Escape> quit",
                    str(file)
                ])
            except FileNotFoundError:
                print("imv is not installed.")

        elif char == config.controls["undo"]:
            if not history:
                print("Nothing to undo.")
                continue

            original_file, moved_file = history[-1]

            try:
                shutil.move(str(moved_file), str(original_file))
                history.pop()
                print(f"Restored: {original_file.name}")
            except OSError as e:
                print(f"Undo failed: {e}")

        elif char in config.locations:
            try:
                file: Path = get_ascending_file()
            except StopIteration:
                print("No files to move.")
                continue
            except OSError as e:
                print(f"Could not read source directory: {e}")
                continue

            destination_dir: Path = Path(config.locations[char])
            destination_file: Path = destination_dir / file.name

            if not destination_dir.is_dir():
                print(f"Not a directory: {destination_dir}")
                continue

            if destination_file.exists():
                print(f"Already exists: {destination_file.name}")
                continue

            try:
                shutil.move(str(file), str(destination_file))
                history.append((file, destination_file))
                print(f"Moved {file.name} into {destination_dir}")
            except OSError as e:
                print(f"Move failed: {e}")

    return 0

# ---[ Entry Point ]--- #
if __name__ == "__main__":
    return_code: int = main()
    print(f"Stopped (return code: {return_code})")
    sys.exit(return_code)
