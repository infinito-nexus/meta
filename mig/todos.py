"""What the repository still owes itself, read out of the mirror.

The browser cannot walk a repository file by file, so `git grep` answers the
markers in the code and the lines of every TODO.md at once, on any ref the
mirror carries.
"""

import re
from contextlib import closing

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
#   lines: what one `git grep -zn` writes on ref, line by line in the order of
#     the paths; it is closed as soon as nothing more is needed.
#   note: whether the lines are those of the TODO.md files, headings included.
# Returns: {(path, line): item}, at most one more than LIMIT.
def _read(lines, ref, note):
    found = {}
    with closing(lines):
        for raw in lines:
            parts = raw.removeprefix(f"{ref}:").split("\0", 2)
            if not raw.startswith(f"{ref}:") or len(parts) != 3 or not parts[1].isdigit():
                continue
            path, line, text = parts[0], int(parts[1]), _clean(parts[2])
            if not text or (note and text.startswith("#")):
                continue
            found[(path, line)] = {"path": path, "line": line, "kind": _kind(path, text), "text": text[:300]}
            if len(found) > LIMIT:
                break
    return found


# Args:
#   grep: (args) -> a generator of the lines `git grep` writes, so the caller
#     decides which ref is read and how git is reached.
#   ref: the ref to read, as the caller names it.
# Returns: {ref, items: [{path, line, kind, text}], capped}
def collect(grep, ref):
    notes = _read(grep(["grep", "-znI", "-E", "[^[:space:]]", ref, "--", f"*{NOTES}"]), ref, True)
    marked = _read(grep(["grep", "-znI", "-E", r"\b(TODO|FIXME|XXX|HACK)\b", ref, "--"]), ref, False)
    items = [one for _, one in sorted({**notes, **marked}.items())]
    return {"ref": ref, "items": items[:LIMIT], "capped": len(items) > LIMIT}
