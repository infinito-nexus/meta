import sys
import tracemalloc
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mig"))

import todos  # noqa: E402

LINES = {
    ("grep", "HEAD"): [
        "HEAD:roles/web-app-x/tasks/main.yml\x0012\x00  # TODO: drop the workaround",
        "HEAD:utils/handler/ci.py\x004\x00# FIXME(kevin): the mirror lags",
        "HEAD:roles/dev-npm/TODO.md\x003\x00- [ ] pin the lockfile",
        "HEAD:roles/web-app-y/tasks/main.yml\x009\x00  # TODO",
    ],
    ("notes", "HEAD"): [
        "HEAD:roles/dev-npm/TODO.md\x001\x00# Open points",
        "HEAD:roles/dev-npm/TODO.md\x003\x00- [ ] pin the lockfile",
        "HEAD:roles/dev-npm/TODO.md\x004\x00* rewrite the install step",
    ],
}


def fake(args):
    ref, _, *paths = args[args.index("HEAD"):]
    yield from (f"{line}\n".encode() for line in LINES[("notes" if paths else "grep", ref)])


def test_markers_and_note_files_land_in_one_list():
    answer = todos.collect(fake, "HEAD")
    assert answer["ref"] == "HEAD"
    found = {(one["path"], one["line"]): one for one in answer["items"]}

    assert found[("roles/web-app-x/tasks/main.yml", 12)]["kind"] == "todo"
    assert found[("roles/web-app-x/tasks/main.yml", 12)]["text"] == "# TODO: drop the workaround"
    assert found[("utils/handler/ci.py", 4)]["kind"] == "fixme"
    assert found[("roles/dev-npm/TODO.md", 3)]["kind"] == "note"
    assert found[("roles/dev-npm/TODO.md", 3)]["text"] == "pin the lockfile", "the bullet is furniture"
    assert found[("roles/dev-npm/TODO.md", 4)]["text"] == "rewrite the install step", \
        "a TODO.md line counts even without a marker word"
    assert ("roles/dev-npm/TODO.md", 1) not in found, "a heading is not an item"
    assert found[("roles/web-app-y/tasks/main.yml", 9)]["text"] == "# TODO", "a bare marker still counts"
    assert len([one for one in answer["items"] if one["path"].endswith("TODO.md") and one["line"] == 3]) == 1, \
        "a marker line inside a TODO.md is listed once"
    assert answer["capped"] is False


def test_no_more_is_read_than_the_answer_can_hold():
    read = []

    def endless(args):
        number = 0
        while args[-1] != "--":
            number += 1
            read.append(number)
            yield f"HEAD:a/TODO.md\x00{number}\x00- point {number}\n".encode()
        yield b"HEAD:b.py\x001\x00# TODO later\n"

    answer = todos.collect(endless, "HEAD")
    assert [one["line"] for one in answer["items"]] == list(range(1, todos.LIMIT + 1))
    assert answer["capped"] is True
    assert len(read) == todos.LIMIT + 1


def test_a_line_break_in_a_name_cuts_no_hit():
    def odd(args):
        yield from [b"HEAD:odd\nname/TODO.md\x001\x00- a point\n"] if args[-1] != "--" else []

    assert todos.collect(odd, "HEAD")["items"] == [
        {"path": "odd\nname/TODO.md", "line": 1, "kind": "note", "text": "a point"}]


@pytest.mark.parametrize("cut", [b"", b"FIX", b"FIXM", "é".encode()[:1]])
def test_one_very_long_line_keeps_only_its_start(cut):
    piece = b"x" * todos.KEPT

    def endless(args):
        if args[-1] != "--":
            return
        yield b"HEAD:long.js\x001\x00  - the start " + piece
        yield from (piece for _ in range(2000))
        yield b" " + cut
        yield b"FIXME the end\nHEAD:next.js\x002\x00// HACK\n".removeprefix(cut)

    tracemalloc.start()
    try:
        long, after = todos.collect(endless, "HEAD")["items"]
        most = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert (long["kind"], long["text"]) == ("fixme", ("the start " + "x" * 300)[:300])
    assert (after["path"], after["kind"], after["text"]) == ("next.js", "hack", "// HACK")
    assert most < 20 * todos.KEPT


@pytest.mark.parametrize("split", range(1, 24))
def test_a_marker_counts_as_a_word_of_the_whole_line(split):
    written = b"HEAD:a.py\x001\x00" + b"TODOS xFIXME HACK: XXX\n"

    def cut(args):
        yield from [written[:-split], written[-split:]] if args[-1] == "--" else []

    assert [one["kind"] for one in todos.collect(cut, "HEAD")["items"]] == ["hack"]


@pytest.mark.parametrize("size", [1, 4200, 1 << 16])
def test_what_follows_a_bullet_is_found_after_any_blank(size):
    written = b"".join(b"HEAD:TODO.md\x00%d\x00%s\n" % (number, text) for number, text in enumerate(
        [b"-", b"- ", b"- [ ] " + b" " * 9000 + b"far", b" " * 9000 + b"-near"], 1))

    def cut(args):
        yield from (written[at:at + size] for at in range(0, len(written), size)) if args[-1] != "--" else []

    assert [(one["line"], one["text"]) for one in todos.collect(cut, "HEAD")["items"]] == [
        (1, "-"), (3, "far"), (4, "-near")]
