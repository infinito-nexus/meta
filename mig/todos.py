"""What the repository still owes itself, read out of the mirror.

The browser cannot walk a repository file by file, so `git grep` answers the
markers in the code and the lines of every TODO.md at once, on any ref the
mirror carries.
"""

import codecs
import re
from contextlib import closing

MARKER = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b[:( ]?", re.IGNORECASE)
NOTES = "TODO.md"
LIMIT = 2000
KEPT = 4096
LOOK_BACK = 7
ENDS = (b"\0", b"\0", b"\n")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(?:\[[ xX]\]\s*)?")


def _clean(text):
    return BULLET.sub("", text).strip()


class _Text:
    def __init__(self):
        self.start = self.marker = ""
        self.before = "\n"
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")

    def extend(self, piece):
        """Args:
            piece: the next bytes of one line; start keeps how the line begins,
                marker the first one in all of it.
        """
        text = self.decoder.decode(piece)
        if len(self.start) < KEPT:
            self.start = (self.start + text.removesuffix("\n")).lstrip()
            if self.start[-1:].isspace() and not _clean(self.start):
                self.start = f"{self.start.rstrip()} "
        if not self.marker:
            text = self.before + text
            found = MARKER.search(text, 1)
            if found and found.end(1) < len(text):
                self.marker = found.group(1).lower()
            self.before = text[-LOOK_BACK:]


# Args:
#   pieces: the bytes one `git grep -zn` writes, cut anywhere.
# Returns: a generator of (name, line, text) per hit, each with its end mark.
def _hits(pieces):
    hit, place = [bytearray(), bytearray(), _Text()], 0
    for piece in pieces:
        while piece:
            part, end, piece = piece.partition(ENDS[place])
            hit[place].extend(part + end)
            place += bool(end)
            if place == len(ENDS):
                yield hit
                hit, place = [bytearray(), bytearray(), _Text()], 0


# Args:
#   pieces: what one `git grep -zn` writes on ref in the order of the paths; it
#     is closed as soon as nothing more is needed.
#   note: whether the lines are those of the TODO.md files, headings included.
# Returns: {(path in bytes, line): item}, at most one more than LIMIT.
def _read(pieces, ref, note):
    found = {}
    with closing(pieces):
        for name, line, written in _hits(pieces):
            path, line, text = bytes(name[len(ref) + 1:-1]), int(line[:-1]), _clean(written.start)
            if not text or (note and text.startswith("#")):
                continue
            shown = path.decode(errors="surrogateescape")
            kind = "note" if shown.endswith(NOTES) else written.marker or "todo"
            found[(path, line)] = {"path": shown, "line": line, "kind": kind, "text": text[:300]}
            if len(found) > LIMIT:
                break
    return found


# Args:
#   grep: (args) -> a generator of the bytes `git grep` writes, so the caller
#     decides which ref is read and how git is reached.
#   ref: the ref to read, as the caller names it.
# Returns: {ref, items: [{path, line, kind, text}], capped}; a byte of a path
#   that is no UTF-8 is a lone surrogate, as os.fsdecode writes it.
def collect(grep, ref):
    notes = _read(grep(["grep", "-znI", "-E", "[^[:space:]]", ref, "--", f"*{NOTES}"]), ref, True)
    marked = _read(grep(["grep", "-znI", "-E", r"\b(TODO|FIXME|XXX|HACK)\b", ref, "--"]), ref, False)
    items = [one for _, one in sorted({**notes, **marked}.items())]
    return {"ref": ref, "items": items[:LIMIT], "capped": len(items) > LIMIT}
