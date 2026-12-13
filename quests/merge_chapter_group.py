"""Insert the generated SkufAddon group into a Community Pack chapter_groups.snbt."""

import re
import sys
from pathlib import Path


def merge_group(source: Path, target: Path) -> None:
    # The generator emits exactly one { id, title } entry. Leave pack SNBT intact.
    template = source.read_bytes()
    entry = re.search(rb'\{ id: "([0-9A-F]{16})", title: "[^\r\n]+" \}', template)
    if not entry:
        raise ValueError(f"Missing generated group in {source}")
    if not target.exists():
        target.write_bytes(template)
        return

    data = target.read_bytes()
    if re.search(rb'\bid\s*:\s*"' + entry[1] + rb'"', data):
        return
    header = re.search(rb'\bchapter_groups\s*:\s*\[', data)
    if not header or b"]" not in data[header.end():]:
        raise ValueError(f"Cannot find chapter_groups list in {target}")
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    rest = data[header.end():]
    insert = newline + b"\t\t" + entry[0]
    if not rest.startswith(newline):
        insert += newline
    target.write_bytes(data[:header.end()] + insert + rest)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: merge_chapter_group.py GENERATED_GROUP_FILE PACK_GROUP_FILE")
    merge_group(Path(sys.argv[1]), Path(sys.argv[2]))
