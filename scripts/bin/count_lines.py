#!/usr/bin/env python3
"""Count Git working-tree lines, with an optional directory explorer."""
import argparse
from collections import Counter
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unicodedata


DEFAULT_EXTENSIONS = ("rs", "py", "js", "ts", "jsx", "tsx", "html", "css")
ICONS = {
    "rs": "\ue7a8", "py": "\ue73c", "js": "\ue74e", "jsx": "\ue7ba",
    "ts": "\ue628", "tsx": "\ue7ba", "html": "\ue736", "css": "\ue749",
    "md": "\ue73e", "json": "\ue60b", "sh": "\ue795",
}
VIEWS = ("total", "dirs", "files", "types", "overview")


@dataclass
class Directory:
    parent: "Directory" = field(default=None, repr=False)
    dirs: dict = field(default_factory=dict)
    files: dict = field(default_factory=dict)
    types: Counter = field(default_factory=Counter)
    lines: int = 0


def count_newlines(path):
    # Match wc -l, including files with no final newline.
    with path.open("rb") as stream:
        return sum(block.count(b"\n") for block in iter(lambda: stream.read(1024 * 1024), b""))


def scan(directory, extensions):
    # Git supplies scope and ignore rules. NUL separation handles all legal names.
    result = subprocess.run(
        ["git", "-C", str(directory), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
    )
    root = Directory()
    nodes = {(): root}
    safe_dirs = {(): True}
    for raw in dict.fromkeys(result.stdout.split(b"\0")):
        if not raw:
            continue
        relative = os.fsdecode(raw)
        parts = tuple(relative.split("/"))
        name = parts[-1]
        ext = relative.rsplit(".", 1)[-1]
        if extensions is None:
            ext = Path(name).suffix.lstrip(".")
        elif ext not in extensions:
            continue
        # A tracked directory can have been replaced with a symlink.
        valid = True
        for depth in range(1, len(parts)):
            prefix = parts[:depth]
            if prefix not in safe_dirs:
                try:
                    safe_dirs[prefix] = stat.S_ISDIR(directory.joinpath(*prefix).lstat().st_mode)
                except (FileNotFoundError, NotADirectoryError):
                    safe_dirs[prefix] = False
            if not safe_dirs[prefix]:
                valid = False
                break
        if not valid:
            continue
        path = directory.joinpath(*parts)
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                continue
            lines = count_newlines(path)
        except (FileNotFoundError, NotADirectoryError):
            continue  # Tracked in the index but absent from the working tree.
        for depth in range(len(parts)):
            prefix = parts[:depth]
            if prefix not in nodes:
                parent = nodes[prefix[:-1]]
                node = nodes[prefix] = Directory(parent=parent)
                parent.dirs[prefix[-1]] = node
            node = nodes[prefix]
            node.lines += lines
            node.types[ext] += lines
        node.files[name] = lines
    return root


def display(value):
    """Make control characters in Git paths harmless in terminal output."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in str(value))


def cell_width(char):
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def fit(value, width):
    used = sum(map(cell_width, value))
    if used <= width:
        return value + " " * (width - used)
    output = []
    used = 0
    for char in value:
        size = cell_width(char)
        if used + size >= width:
            break
        output.append(char)
        used += size
    return "".join(output) + "…" + " " * (width - used - 1)


def ordered(values, count):
    return sorted(values, key=lambda name: (-count(values[name]), name.casefold(), name))


def breakdown(node, icons):
    for ext in ordered(node.types, int):
        count = node.types[ext]
        glyph = ICONS.get(ext, "\uf15b") + " " if icons else ""
        percent = count * 100 / node.lines if node.lines else 0
        yield glyph + ("." + display(ext) if ext else "(no extension)"), f"{count:,}  {percent:5.1f}%"


def panels(left, right, width):
    if width < 72:
        for rows in (left, right):
            for name, count in rows:
                print(f"{name}  {count}".rstrip())
            if rows is left:
                print()
        return
    left_width = (width - 3) // 2
    right_width = width - 3 - left_width

    def format_row(rows, index, available):
        if index >= len(rows):
            return " " * available
        name, count = rows[index]
        if not count:
            return fit(name, available)
        return fit(name, available - len(count) - 2) + "  " + count

    for index in range(max(len(left), len(right))):
        print((format_row(left, index, left_width) + " | " +
               format_row(right, index, right_width)).rstrip())


def render(node, view, icons, width, numbered=False):
    dirs = ordered(node.dirs, lambda child: child.lines)
    files = ordered(node.files, int)
    folder_icon = "\uf115 " if icons else ""
    file_icon = "\uf15b " if icons else ""
    left = []
    if view in ("dirs", "overview"):
        left.append(("Subdirectories (recursive)", "Lines"))
        for index, name in enumerate(dirs, 1):
            prefix = f"{index:>3}. " if numbered else ""
            left.append((prefix + folder_icon + display(name) + "/", f"{node.dirs[name].lines:,}"))
        if not dirs:
            left.append(("(none)", ""))
    if view in ("files", "overview"):
        if left:
            left.append(("", ""))
        left.append(("Direct files", "Lines"))
        left.extend((file_icon + display(name), f"{node.files[name]:,}") for name in files)
        if not files:
            left.append(("(none)", ""))
    right = [("File types (recursive)", "Lines   Share"), *breakdown(node, icons)]
    if not node.types:
        right.append(("(none)", ""))
    if view == "overview" or numbered:
        panels(left, right, width)
    else:
        for name, value in right if view == "types" else left:
            print(f"{name}\t{value}".rstrip())
    return dirs


def explore(root, directory, icons):
    node = root
    relative = []
    view = "overview"
    tty = sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb"
    message = ""
    while True:
        if tty:
            print("\033[2J\033[H", end="")
        print(f"\n{display(directory.joinpath(*relative))}  ({node.lines:,} lines)\n")
        dirs = render(node, view, icons, shutil.get_terminal_size((100, 24)).columns, numbered=True)
        open_hint = "Number: open directory   " if view != "files" else ""
        print("\n" + open_hint + "0/..: up   d: directories   f: files   a: both   q: quit")
        if message:
            print(message)
            message = ""
        try:
            choice = input(">> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if choice == "q":
            return
        if choice in ("0", ".."):
            if node.parent is not None:
                node = node.parent
                relative.pop()
        elif choice in ("d", "f", "a"):
            view = {"d": "dirs", "f": "files", "a": "overview"}[choice]
        else:
            try:
                index = int(choice)
            except ValueError:
                index = 0
            if 1 <= index <= len(dirs) and view != "files":
                name = dirs[index - 1]
                node = node.dirs[name]
                relative.append(name)
            else:
                message = "Choose a directory number shown on screen."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("-i", "--interactive", action="store_true",
                       help="browse counts in the terminal (default)")
    modes.add_argument("--view", choices=VIEWS,
                       help="print one view and exit")
    parser.add_argument("-p", "--path", default=".", help="start in this Git directory (default: cwd)")
    icon_options = parser.add_mutually_exclusive_group()
    icon_options.add_argument("--icons", dest="icons", action="store_true",
                              help="show Nerd Font icons (default in the browser)")
    icon_options.add_argument("--no-icons", dest="icons", action="store_false",
                              help="use plain text instead of Nerd Font icons")
    parser.set_defaults(icons=None)
    extensions = parser.add_mutually_exclusive_group()
    extensions.add_argument("--all", action="store_true", help="include all regular files Git lists")
    extensions.add_argument("extensions", metavar="EXT", nargs="*",
                            help="file extensions (default: %(default)s)", default=DEFAULT_EXTENSIONS)
    args = parser.parse_args()
    interactive = args.interactive or args.view is None
    icons = interactive if args.icons is None else args.icons
    try:
        directory = Path(args.path).expanduser().resolve(strict=True)
        selected = set(ext.lstrip(".") for ext in args.extensions)
        root = scan(directory, selected if not args.all else None)
        if interactive:
            explore(root, directory, icons)
        elif args.view == "total":
            print(root.lines)
        else:
            render(root, args.view, icons, shutil.get_terminal_size((100, 24)).columns)
    except subprocess.CalledProcessError as error:
        print(f"count_lines: {error.stderr.decode(errors='replace').strip()}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"count_lines: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
