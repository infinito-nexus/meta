import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mig"))

import todos  # noqa: E402

LINES = {
    ("grep", "HEAD"): [
        "HEAD:roles/web-app-x/tasks/main.yml\x0012\x00  # TODO: drop the workaround",
        "HEAD:utils/handler/ci.py\x004\x00# FIXME(kevin): the mirror lags",
        "HEAD:roles/dev-npm/TODO.md\x003\x00- [ ] pin the lockfile",
        "HEAD:broken line without numbers",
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
    yield from LINES[("notes" if paths else "grep", ref)]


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
            yield f"HEAD:a/TODO.md\x00{number}\x00- point {number}"
        yield "HEAD:b.py\x001\x00# TODO later"

    answer = todos.collect(endless, "HEAD")
    assert [one["line"] for one in answer["items"]] == list(range(1, todos.LIMIT + 1))
    assert answer["capped"] is True
    assert len(read) == todos.LIMIT + 1


def test_half_a_file_name_is_no_path():
    def broken(args):
        yield from ["HEAD:odd", "name/TODO.md\x001\x00- a point"] if args[-1] != "--" else []

    assert todos.collect(broken, "HEAD")["items"] == []
