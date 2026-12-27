"""What the repository still owes itself, read out of the mirror.

The browser cannot walk a repository file by file, so `git grep` answers the
markers in the code and the lines of every TODO.md at once, on any ref the
mirror carries.
"""

import re

MARKER = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b[:( ]?", re.IGNORECASE)
NOTES = "TODO.md"
LIMIT = 2000
BULLET = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s*)?")


def _clean(text):
    return BULLET.sub("", text).strip()


def _kind(path, text):
    if path.endswith(NOTES):
        return "note"
    found = MARKER.search(text)
    return (found.group(1).lower() if found else "todo")


# Args:
#   lines: what one `git grep -n` wrote on ref.
#   note: whether the lines are those of the TODO.md files, headings included.
# Returns: {(path, line): item}, at most one more than LIMIT.
def _read(lines, ref, note):
    found = {}
    for raw in lines.splitlines():
        parts = raw.removeprefix(f"{ref}:").split(":", 2)
        if len(parts) != 3 or not parts[1].isdigit():
            continue
        path, line, text = parts[0], int(parts[1]), _clean(parts[2])
        if not text or (note and text.startswith("#")):
            continue
        found[(path, line)] = {"path": path, "line": line, "kind": _kind(path, text), "text": text[:300]}
        if len(found) > LIMIT:
            break
    return found


# Args:
#   grep: (args) -> the lines `git grep` wrote, so the caller decides which
#     ref is read and how git is reached.
#   ref: the ref to read, as the caller names it.
# Returns: {ref, items: [{path, line, kind, text}], capped}
def collect(grep, ref):
    notes = _read(grep(["grep", "-nI", "-E", "[^[:space:]]", ref, "--", f"*{NOTES}"]), ref, True)
    marked = _read(grep(["grep", "-nI", "-E", r"\b(TODO|FIXME|XXX|HACK)\b", ref, "--"]), ref, False)
    items = [one for _, one in sorted({**notes, **marked}.items())]
    return {"ref": ref, "items": items[:LIMIT], "capped": len(items) > LIMIT}
