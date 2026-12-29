import importlib
import io
import os
import sys
import tempfile
import threading
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mig"))

import artifacts  # noqa: E402

REPORT = "debian/web-app-nextcloud/web-app-nextcloud/variant-1/sync"

JUNIT = """<?xml version="1.0"?>
<testsuites>
  <testsuite name="playwright.spec.js">
    <testcase name="admin: nextcloud oidc login and logout" classname="playwright.spec.js" time="12.5">
      <failure message="expected 200, got 502">stack</failure>
      <system-out>
[[ATTACHMENT|test-results/login-admin/video.webm]]
[[ATTACHMENT|/reports/test-results/login-admin/trace.zip]]
[[ATTACHMENT|../../../../../../etc/passwd]]
</system-out>
    </testcase>
    <testcase name="user: files load" classname="playwright.spec.js" time="3"/>
    <testcase name="talk: call starts" classname="playwright.spec.js" time="0"><skipped/></testcase>
  </testsuite>
</testsuites>
"""
PAGE = "<html><head></head><body></body></html>"
PACKING = zipfile.ZIP_DEFLATED


def bundle():
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, "w", PACKING) as archive:
        archive.writestr(f"{REPORT}/playwright-junit.xml", JUNIT)
        archive.writestr(f"{REPORT}/playwright-report/index.html", PAGE)
        archive.writestr(f"{REPORT}/test-results/login-admin/video.webm", b"webm")
        archive.writestr(f"{REPORT}/test-results/login-admin/trace.zip", b"zip")
    return raw.getvalue()


def ask(number, home):
    return artifacts.fetch("infinito-nexus/core", number, "token", str(home), nullcontext)


@pytest.fixture
def github(monkeypatch):
    calls = []

    def meta(root, artifact_id, token):
        calls.append(("meta", root, artifact_id))
        return {"name": f"playwright-compose-web-app-nextcloud-1-debian-{artifact_id}", "size_in_bytes": 10}

    def download(root, artifact_id, token, into, reserve):
        calls.append(("zip", root, artifact_id))
        into.write(bundle())

    monkeypatch.setattr(artifacts, "_meta", meta)
    monkeypatch.setattr(artifacts, "_download", download)
    return calls


def test_an_artifact_is_unpacked_parsed_and_then_answered_from_disk(github, tmp_path):
    first = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    second = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)

    assert second == first
    assert [call[0] for call in github] == ["meta", "zip"], "the second visit reads the cache"
    [report] = first["reports"]
    assert (report["app"], report["variant"], report["phase"]) == ("web-app-nextcloud", 1, "sync")
    assert report["report"] == f"{REPORT}/playwright-report/index.html"
    assert report["videos"] == [f"{REPORT}/test-results/login-admin/video.webm"]
    failed, passed, skipped = report["tests"]
    assert (failed["status"], failed["message"]) == ("failed", "expected 200, got 502")
    assert failed["attachments"] == [
        f"{REPORT}/test-results/login-admin/video.webm",
        f"{REPORT}/test-results/login-admin/trace.zip",
    ], "a relative and a /reports path resolve; one leaving the artifact is dropped"
    assert (passed["status"], skipped["status"]) == ("passed", "skipped")
    video = tmp_path / "7" / REPORT / "test-results/login-admin/video.webm"
    assert video.is_file()
    assert (tmp_path / "7").stat().st_mode & 0o777 == 0o710, "the serving group enters the tree, nothing wider"
    assert video.stat().st_mode & 0o777 == 0o640


def test_results_below_a_folder_with_results_are_read_too(tmp_path):
    kept_inside = Path("test-results", "login-admin")
    for folder in (Path(), Path(REPORT), kept_inside, Path("playwright-report"), Path(REPORT) / kept_inside):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "playwright-junit.xml").write_text(JUNIT, encoding="utf-8")
    found = artifacts.reports(str(tmp_path))
    assert [(one["app"], one["variant"], one["phase"]) for one in found] == [
        ("", None, "."), ("web-app-nextcloud", 1, "sync")]
    assert [len(one["tests"]) for one in found] == [3, 3]


def test_the_report_gets_a_storage_stand_in_once_even_when_it_was_cached_without(github, tmp_path):
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    page = tmp_path / "7" / REPORT / "playwright-report/index.html"
    assert page.read_text(encoding="utf-8").count('id="mig-storage-shim"') == 1
    assert page.read_text(encoding="utf-8").startswith("<html><head><script"), "it runs before the report's own script"

    page.write_text("<html><head></head></html>", encoding="utf-8")
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    assert page.read_text(encoding="utf-8").count('id="mig-storage-shim"') == 1


def test_a_cached_tree_left_closed_by_an_older_server_is_opened_on_the_next_read(github, tmp_path):
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    (tmp_path / "7").chmod(0o700)
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    assert (tmp_path / "7").stat().st_mode & 0o777 == 0o710


DOCTYPE = '<!DOCTYPE t [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;">]><t>&b;</t>'


@pytest.fixture
def limited(github, monkeypatch):
    """Returns: limited(results, limits), which puts the results into the artifact and sets the limits."""
    def limit(results, limits):
        monkeypatch.setattr(sys.modules[__name__], "JUNIT", results)
        for name, value in limits.items():
            monkeypatch.setattr(artifacts, name, value)

    return limit


@pytest.mark.parametrize(("results", "limit", "why"), [
    (JUNIT, {"RESULTS_LIMIT": len(JUNIT) - 1}, "larger than"),
    (JUNIT, {"ENTRIES_LIMIT": 7}, "more than 7 reports, videos, tests and attachments"),
    (JUNIT, {"LISTING_LIMIT": 10}, "lists its files in more than 10 bytes"),
    (JUNIT, {"PATHS_LIMIT": 28}, "more than 28 files and folders"),
    (JUNIT, {"FOLDER_DEPTH_LIMIT": 6}, "more than 6 folders inside each other"),
    (JUNIT, {"ANSWER_LIMIT": 100}, "an answer of more than 100 bytes"),
    (JUNIT, {"XML_DEPTH_LIMIT": 3}, "nested too deeply"),
    (DOCTYPE, {}, "document type"),
])
def test_results_that_would_fill_the_memory_are_refused_and_leave_nothing(limited, tmp_path, results, limit, why):
    limited(results, limit)

    with pytest.raises(artifacts.Failed, match=why):
        artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("packing", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_a_zip_packed_in_a_way_github_does_not_use_is_refused(github, tmp_path, monkeypatch, packing):
    monkeypatch.setattr(sys.modules[__name__], "PACKING", packing)

    with pytest.raises(artifacts.Failed, match="packed in a way"):
        artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    assert not list(tmp_path.iterdir())


def test_a_namespace_changes_no_name_in_the_results(github, tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "JUNIT", JUNIT.replace("<testsuites", '<testsuites xmlns="urn:x"', 1))

    (report,) = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)["reports"]
    assert [test["status"] for test in report["tests"]] == ["failed", "passed", "skipped"]


def test_results_at_their_limits_are_read(limited, tmp_path):
    limited(JUNIT, {"RESULTS_LIMIT": len(JUNIT), "ENTRIES_LIMIT": 8, "XML_DEPTH_LIMIT": 4, "PATHS_LIMIT": 29, "FOLDER_DEPTH_LIMIT": 7})

    (report,) = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)["reports"]
    assert [test["status"] for test in report["tests"]] == ["failed", "passed", "skipped"]


def test_an_attachment_path_too_long_to_look_up_is_dropped(github, tmp_path, monkeypatch):
    video = "test-results/login-admin/video.webm"
    monkeypatch.setattr(sys.modules[__name__], "JUNIT", JUNIT.replace(f"|{video}", f"|{'./' * 2048}{video}"))

    (report,) = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)["reports"]
    assert report["tests"][0]["attachments"] == [f"{REPORT}/test-results/login-admin/trace.zip"]


def test_an_opening_that_is_never_closed_hides_no_later_attachment(github, tmp_path, monkeypatch):
    monkeypatch.setattr(sys.modules[__name__], "JUNIT", JUNIT.replace("[[ATT", "[[ATTACHMENT|[[ATT"))

    (report,) = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)["reports"]
    assert len(report["tests"][0]["attachments"]) == 2


def test_a_cached_page_that_cannot_be_replaced_stays_and_leaves_no_copy(github, tmp_path, monkeypatch):
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    page = tmp_path / "7" / REPORT / "playwright-report/index.html"
    page.write_text(PAGE, encoding="utf-8")

    def refuse(_, mode):
        if mode == artifacts.FILE:
            raise artifacts.Failed("no such group")

    monkeypatch.setattr(artifacts, "_grant", refuse)
    with pytest.raises(artifacts.Failed, match="no such group"):
        artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    assert [entry.name for entry in page.parent.iterdir()] == ["index.html"]
    assert page.read_text(encoding="utf-8") == PAGE


@pytest.mark.parametrize("before", ["", "x" * artifacts.PIECE])
def test_a_page_longer_than_one_piece_keeps_every_byte_and_gets_one_stand_in(github, tmp_path, monkeypatch, before):
    whole = f"{before}<head></head>" + "y" * (2 * artifacts.PIECE)
    monkeypatch.setattr(sys.modules[__name__], "PAGE", whole)

    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    page = tmp_path / "7" / REPORT / "playwright-report/index.html"
    shim = artifacts.SHIM
    assert page.read_text(encoding="utf-8").count(shim) == 1
    assert page.read_text(encoding="utf-8").replace(shim, "") == whole
    assert page.stat().st_mode & 0o777 == artifacts.FILE
    assert [entry.name for entry in page.parent.iterdir()] == ["index.html"]


@pytest.mark.parametrize(("inside", "status", "message"), [
    ('<error message="gone"/>', "failed", "gone"),
    ('<error>late</error><failure>first</failure>', "failed", "first"),
    ('<failure/>', "failed", ""),
    ('<properties><failure message="no"/></properties>', "passed", ""),
])
def test_a_case_says_how_it_ended(limited, tmp_path, inside, status, message):
    limited(f'<t><testcase name="n">{inside}</testcase></t>', {})

    (report,) = artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)["reports"]
    (test,) = report["tests"]
    assert (test["name"], test["status"], test["message"]) == ("n", status, message)


def test_no_token_no_download(github, tmp_path):
    with pytest.raises(artifacts.Failed, match="MIG_GITHUB_TOKEN"):
        artifacts.fetch("infinito-nexus/core", "7", "", str(tmp_path), nullcontext)
    assert github == []


def test_only_playwright_artifacts_are_fetched(monkeypatch, tmp_path):
    monkeypatch.setattr(artifacts, "_meta", lambda *_: {"name": "inventory-compose-x", "size_in_bytes": 1})
    with pytest.raises(artifacts.Failed, match="not a Playwright artifact"):
        artifacts.fetch("infinito-nexus/core", "8", "token", str(tmp_path), nullcontext)
    assert not (tmp_path / "8").exists()


def test_the_zip_follows_its_redirect_without_the_token(monkeypatch):
    seen = []

    def fake_open(url, token="", follow=True, timeout=120):
        seen.append((url, token, follow))
        if not follow:
            raise urllib.error.HTTPError(url, 302, "Found", {"Location": "https://blob.example/zip?sig=x"}, None)
        return io.BytesIO(b"zipbytes")

    monkeypatch.setattr(artifacts, "_open", fake_open)
    out, reserved = io.BytesIO(), []
    artifacts._download("infinito-nexus/core", 5, "secret", out, lambda size: reserved.append((size, out.tell())))
    assert out.getvalue() == b"zipbytes"
    assert reserved == [(len(b"zipbytes"), 0)], "a zip larger than announced finds its room before it is written"
    assert seen == [
        ("https://api.github.com/repos/infinito-nexus/core/actions/artifacts/5/zip", "secret", False),
        ("https://blob.example/zip?sig=x", "", True),
    ], "the signed blob URL never sees the bearer token"


def test_a_recorded_run_fits_and_the_operator_can_move_the_ceilings(monkeypatch):
    assert artifacts.LIMIT >= 1024 * 1024 * 1024, "a run that records video ships hundreds of megabytes"
    monkeypatch.setenv("MIG_ARTIFACT_LIMIT", "123")
    monkeypatch.setenv("MIG_ARTIFACT_BUDGET", "456")
    try:
        moved = importlib.reload(artifacts)
        assert (moved.LIMIT, moved.BUDGET) == (123, 456)
    finally:
        monkeypatch.delenv("MIG_ARTIFACT_LIMIT")
        monkeypatch.delenv("MIG_ARTIFACT_BUDGET")
        importlib.reload(artifacts)


def test_the_least_recently_read_artifacts_leave_once_the_budget_is_spent(github, tmp_path, monkeypatch):
    size = artifacts.fetch("infinito-nexus/core", "1", "token", str(tmp_path), nullcontext)["bytes"]
    entries = sum(1 for _ in (tmp_path / "1").rglob("*"))
    assert size >= 4096 * entries, "a folder without content takes its place on the disk too"
    monkeypatch.setattr(artifacts, "BUDGET", 2 * size + len(JUNIT))
    artifacts.fetch("infinito-nexus/core", "2", "token", str(tmp_path), nullcontext)
    artifacts.fetch("infinito-nexus/core", "1", "token", str(tmp_path), nullcontext)
    artifacts.fetch("infinito-nexus/core", "3", "token", str(tmp_path), nullcontext)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["1", "3"], "2 was read longest ago"
    assert [call[2] for call in github if call[0] == "zip"] == ["1", "2", "3"], "a cached one is never fetched again"


def test_an_artifact_that_is_being_read_outlasts_the_clean_up(github, tmp_path, monkeypatch):
    artifacts.fetch("infinito-nexus/core", "1", "token", str(tmp_path), nullcontext)
    artifacts.fetch("infinito-nexus/core", "2", "token", str(tmp_path), nullcontext)
    monkeypatch.setattr(artifacts, "BUDGET", 1)
    with artifacts.lock("1"):
        artifacts.fetch("infinito-nexus/core", "3", "token", str(tmp_path), nullcontext)
    assert sorted(path.name for path in tmp_path.iterdir()) == ["1", "3"], "1 is being read, 2 is not"


def test_one_read_while_the_clean_up_counts_stays(github, tmp_path, monkeypatch):
    size = ask("1", tmp_path)["bytes"]
    ask("2", tmp_path)
    os.utime(tmp_path / "1", (1, 1))
    os.utime(tmp_path / "2", (2, 2))
    monkeypatch.setattr(artifacts, "BUDGET", 2 * size + len(JUNIT))
    count, read = artifacts._bytes, []

    def counting(folder):
        if not read:
            read.append(True)
            visitor = threading.Thread(target=ask, args=("1", tmp_path))
            visitor.start()
            visitor.join(5)
            assert not visitor.is_alive()
        return count(folder)

    monkeypatch.setattr(artifacts, "_bytes", counting)
    ask("3", tmp_path)
    assert (tmp_path / "1").is_dir(), "a visitor has just been sent to its pages"


def test_deleting_old_artifacts_holds_up_no_other_request(github, tmp_path, monkeypatch):
    held = []

    class Watched(tempfile.TemporaryDirectory):
        def cleanup(self):
            held.append((artifacts.GUARD.locked(), artifacts.PRUNING.locked(), os.listdir(self.name)))
            super().cleanup()

    artifacts.fetch("infinito-nexus/core", "1", "token", str(tmp_path), nullcontext)
    monkeypatch.setattr(artifacts, "BUDGET", 1)
    monkeypatch.setattr(artifacts.tempfile, "TemporaryDirectory", Watched)
    artifacts.fetch("infinito-nexus/core", "2", "token", str(tmp_path), nullcontext)
    assert [one for one in held if one[2]] == [(False, False, ["1"])]
    assert [path.name for path in tmp_path.iterdir()] == ["2"]


def test_an_answer_larger_than_the_artifact_counts_towards_the_budget(limited, tmp_path):
    limited(f"<t>{'<testcase name=\"n\"/>' * 2000}</t>", {})
    counted = ask("7", tmp_path)["bytes"]
    entries = [entry.stat() for entry in (tmp_path / "7").rglob("*")]
    assert (tmp_path / "7" / artifacts.RESULTS).stat().st_size > sum(entry.st_size for entry in entries) / 2
    assert counted >= sum(-(-entry.st_size // 4096) * 4096 for entry in entries)


@pytest.fixture
def held_up(monkeypatch):
    """Returns: held_up(owner, name), which makes the first call of that function
        wait, and gives (started, over): set once it does, and to let it go on.
    """
    def hold(owner, name):
        whole, started, over = getattr(owner, name), threading.Event(), threading.Event()

        def waiting(*args, **how):
            if not started.is_set():
                started.set()
                assert over.wait(30)
            return whole(*args, **how)

        monkeypatch.setattr(owner, name, waiting)
        return started, over

    return hold


@pytest.mark.parametrize(("where", "announced", "asked"), [
    ("_download", 130_000, ["meta", "meta"]), ("extractall", 10, ["meta", "zip", "meta", "zip"])])
def test_two_artifacts_at_once_never_need_more_than_the_budget(
        github, held_up, tmp_path, monkeypatch, where, announced, asked):
    named = artifacts._meta
    monkeypatch.setattr(artifacts, "_meta", lambda *one: {**named(*one), "size_in_bytes": announced})
    monkeypatch.setattr(artifacts, "BUDGET", 250_000)
    monkeypatch.setattr(sys.modules[__name__], "PAGE", "<head></head>" + "y" * 20_000)
    owner = (artifacts, "_download") if where == "_download" else (zipfile.ZipFile, "extractall")
    started, over = held_up(*owner)
    with ThreadPoolExecutor(1) as visitor:
        try:
            first = visitor.submit(ask, "1", tmp_path)
            assert started.wait(10)
            with pytest.raises(artifacts.Busy, match="try again later"):
                ask("2", tmp_path)
            assert [call[0] for call in github] == asked
            assert len(list(tmp_path.iterdir())) == 1, "the refused one leaves nothing"
        finally:
            over.set()
        assert first.result(30)["id"] == 1
    assert ask("2", tmp_path)["id"] == 2, "the room is free again"
    assert artifacts.RESERVED == {}


def test_the_room_of_an_artifact_holds_its_results_too(github, tmp_path, monkeypatch):
    cases = '<testcase name="a"/>' * 2000
    monkeypatch.setattr(sys.modules[__name__], "JUNIT", f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    written, room = artifacts._shim, []

    def watched(folder, results):
        taken = sum(path.stat().st_size for path in Path(folder).rglob("*") if path.is_file())
        room.append(artifacts.RESERVED["1"] - taken - len(PAGE) - len(artifacts.SHIM))
        written(folder, results)

    monkeypatch.setattr(artifacts, "_shim", watched)
    ask("1", tmp_path)
    assert room[0] >= 0, "what is reserved covers all files and the copy of a page"


def test_a_fetch_that_failed_gives_its_room_back(github, tmp_path, monkeypatch):
    def broken(*_):
        raise OSError("network down")

    monkeypatch.setattr(artifacts, "_download", broken)
    with pytest.raises(OSError, match="network down"):
        ask("1", tmp_path)
    assert artifacts.RESERVED == {}


def test_older_artifacts_leave_before_a_new_one_is_unpacked(github, tmp_path, monkeypatch):
    size, unpack, beside = ask("1", tmp_path)["bytes"], zipfile.ZipFile.extractall, []

    def watched(bundle, into):
        beside.extend(name for name in os.listdir(tmp_path) if name.isdigit())
        return unpack(bundle, into)

    monkeypatch.setattr(artifacts, "BUDGET", size + 10)
    monkeypatch.setattr(zipfile.ZipFile, "extractall", watched)
    ask("2", tmp_path)
    assert beside == []
    assert [path.name for path in tmp_path.iterdir()] == ["2"]


def test_the_forks_are_asked_for_with_the_token_of_the_server(monkeypatch):
    seen = []

    def fake_open(url, token="", follow=True, timeout=120):
        seen.append((url.partition("?")[0], token))
        return io.BytesIO(b'[{"full_name": "a/one", "owner": {"login": "a"}}, {"full_name": "b/two"}]')

    monkeypatch.setattr(artifacts, "_open", fake_open)
    assert artifacts.forks("owner/name", "probe") == ["a/one", "b/two"]
    assert seen == [("https://api.github.com/repos/owner/name/forks", "probe")]


def test_an_artifact_nobody_waits_for_keeps_no_lock(github, tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "LOCKS", type(artifacts.LOCKS)())
    artifacts.fetch("infinito-nexus/core", "1", "token", str(tmp_path), nullcontext)
    assert artifacts.lock("1") is not artifacts.lock("2")
    assert list(artifacts.LOCKS) == []


def test_one_artifact_has_one_lock_however_its_number_is_written():
    with artifacts.lock("007"):
        assert artifacts.lock("7").locked()


@pytest.mark.parametrize("group", ["no-such-group", "root"])
def test_a_group_the_service_cannot_open_the_files_to_is_named(github, tmp_path, monkeypatch, group):
    def refuse(*_):
        raise PermissionError

    monkeypatch.setattr(artifacts, "GROUP", group)
    monkeypatch.setattr(artifacts.os, "chown", refuse)
    with pytest.raises(artifacts.Failed, match=group):
        artifacts.fetch("infinito-nexus/core", "7", "token", str(tmp_path), nullcontext)
    assert not list(tmp_path.iterdir())
