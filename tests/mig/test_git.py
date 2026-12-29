import fcntl
import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mig"))

updates = importlib.import_module("updates")
CACHED = updates.cached


@pytest.fixture
def server(monkeypatch, tmp_path):
    for key, value in {
        "MIG_GIT_ROOT": "infinito-nexus/core",
        "MIG_GIT_HOME": str(tmp_path),
        "MIG_GIT_PORT": "0",
        "MIG_GIT_KEEP": "3",
        "MIG_GIT_REFRESH": "900",
    }.items():
        monkeypatch.setenv(key, value)
    module = importlib.import_module("git")
    monkeypatch.setattr(module, "ROOT", "infinito-nexus/core")
    monkeypatch.setattr(module, "TRIED", Counter())
    monkeypatch.setattr(module, "GROWN", Counter())
    monkeypatch.setattr(module, "remotes", lambda: {
        "origin": "https://github.com/infinito-nexus/core.git",
        "f1": "https://github.com/someone/core.git",
    })
    return module


def test_the_root_and_its_mirrored_forks_may_lend_the_token(server):
    assert server.mirrored("infinito-nexus/core") == "infinito-nexus/core"
    assert server.mirrored("someone/core") == "someone/core"


def test_a_stranger_never_gets_the_server_token(server):
    with pytest.raises(server.Failed, match="not a repository of this mirror"):
        server.mirrored("stranger/anything")


def test_the_mirror_keeps_fetching_after_a_failed_fetch(server, monkeypatch):
    calls = []

    def fetch():
        calls.append(len(calls))
        if len(calls) == 1:
            raise server.Failed("network down")
        if len(calls) == 2:
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(server, "fetch", fetch)
    monkeypatch.setattr(server.time, "sleep", lambda seconds: None)
    server.refetch(900, rounds=3)
    assert calls == [0, 1, 2]


@pytest.fixture
def ask(server, monkeypatch, tmp_path):
    source = tmp_path / "source"
    who = ["-c", "user.name=probe", "-c", "user.email=probe@example.invalid", "-c", "commit.gpgsign=false"]

    def run(*args):
        subprocess.run(["git", *args], cwd=source, check=True, capture_output=True)

    def commit(version):
        services = source / "roles" / "probe" / "meta" / "services.yml"
        services.parent.mkdir(parents=True, exist_ok=True)
        services.write_text(f"probe:\n  image: probe\n  version: {version}\n", encoding="utf-8")
        (source / "locale").mkdir(exist_ok=True)
        (source / "locale" / "de.po").write_text(version, encoding="utf-8")
        run("add", "roles", "locale")
        run(*who, "commit", "--no-verify", "-m", f"TODO {version}")

    source.mkdir()
    run("init", "-b", "main")
    commit("1.0")
    run("switch", "-c", "side")
    commit("2.0")
    run("switch", "main")
    monkeypatch.setattr(server, "MIRROR", str(tmp_path / "mirror.git"))
    monkeypatch.setattr(server, "TREES", str(tmp_path / "worktrees"))
    monkeypatch.setattr(server, "HOME", str(tmp_path))
    monkeypatch.setattr(server.updates, "cached", lambda _home, read, _wait, **_: read())
    run("config", "uploadpack.allowFilter", "true")
    run("config", "uploadpack.allowAnySHA1InWant", "true")
    subprocess.run(["git", "clone", "--bare", "--filter=blob:none", source.as_uri(), server.MIRROR],
                   check=True, capture_output=True)
    run("switch", "-c", "pull-request")
    commit("3.0")
    listening = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=listening.serve_forever, daemon=True).start()

    def answer(route, **query):
        url = f"http://127.0.0.1:{listening.server_port}{route}?{urllib.parse.urlencode(query)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as answered:
                return answered.status, json.load(answered)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    answer.port = listening.server_port
    yield answer
    listening.shutdown()
    listening.server_close()


def test_a_branch_a_sha_and_no_ref_are_all_answered(ask):
    status, side = ask("/log", ref="side")
    assert status == 200
    assert [one["message"] for one in side] == ["TODO 2.0", "TODO 1.0"]
    assert ask("/log", ref=side[0]["sha"]) == (200, side)
    assert [one["message"] for one in ask("/log")[1]] == ["TODO 1.0"]
    assert ask("/checkout", ref="side")[1]["sha"] == side[0]["sha"]
    assert ask("/todos", ref="side")[0] == 200


@pytest.mark.parametrize("ref", ["^main", "main..side", "main...side", "main:roles", "main\n--all", "gone",
                                 ":/TODO", "main^{/TODO}", "side~1", "main@{0}", "ma*n", "x" * 9000])
def test_only_a_name_for_one_commit_is_a_ref(ask, ref):
    assert ask("/log", ref=ref) == (502, {"error": "this mirror holds no such ref"})


@pytest.mark.parametrize("route", ["/log", "/checkout", "/todos"])
def test_a_commit_the_mirror_does_not_hold_is_not_fetched_for_a_visitor(ask, tmp_path, route):
    foreign = subprocess.run(["git", "rev-parse", "pull-request"], cwd=tmp_path / "source",
                             check=True, capture_output=True, text=True).stdout.strip()
    assert ask(route, ref=foreign) == (502, {"error": "this mirror holds no such ref"})
    assert ask(route, ref="side")[0] == 200


@pytest.fixture
def mirror(server):
    who = {"GIT_AUTHOR_NAME": "probe", "GIT_AUTHOR_EMAIL": "probe@example.invalid",
           "GIT_COMMITTER_NAME": "probe", "GIT_COMMITTER_EMAIL": "probe@example.invalid"}

    def run(*args, **fed):
        return subprocess.run(["git", "--git-dir", server.MIRROR, *args], check=True, capture_output=True,
                              env={**os.environ, **who}, **fed).stdout.decode().strip()

    return run


def test_the_search_starts_once_every_file_is_there(ask, server, mirror, monkeypatch):
    def lacking(ref):
        listed = mirror("rev-list", "--objects", "--missing=print", "--no-object-names", f"{ref}^{{tree}}")
        return [one for one in listed.split("\n") if one.startswith("?")]

    def packs():
        return len([name for name in os.listdir(os.path.join(server.MIRROR, "objects", "pack")) if name.endswith(".pack")])

    assert len(lacking("side")) == 2
    before, collect, seen = packs(), server.todos.collect, []

    def watched(grep, ref):
        seen.append((lacking(ref), packs() - before))
        return collect(grep, ref)

    monkeypatch.setattr(server.todos, "collect", watched)
    assert ask("/todos", ref="side")[0] == 200
    assert seen == [([], 1)], "one fetch brings both files"

    started, streamed = [], server.streamed
    monkeypatch.setattr(server, "streamed", lambda args, *rest: started.append(args[0]) or streamed(args, *rest))
    assert ask("/todos", ref="side")[0] == 200
    assert started == ["grep", "grep"], "nothing is compared once every file is there"


class Watched:
    """Args:
        lock: the lock somebody waits for; asked is set once somebody does.
    """

    def __init__(self, lock):
        self.lock = lock
        self.asked = threading.Event()
        self.locked = lock.locked
        self.release = lock.release

    def acquire(self, timeout):
        self.asked.set()
        return self.lock.acquire(timeout=timeout)


def test_the_files_of_a_fork_are_neither_written_nor_searched(ask, mirror, tmp_path):
    sha = mirror("commit-tree", "-m", "probe", "main^{tree}")
    mirror("update-ref", "refs/remotes/f1/main", sha)
    assert ask("/log", ref="f1/main")[1][0]["sha"] == sha
    refused = (502, {"error": "no branch or tag of the root holds this commit"})
    assert ask("/checkout", ref="f1/main") == refused
    assert ask("/checkout", ref=sha) == refused
    assert ask("/todos", ref="f1/main") == refused
    assert not (tmp_path / "worktrees").exists()
    mirror("update-ref", "refs/tags/v1", sha)
    assert ask("/checkout", ref=sha)[0] == 200


def test_a_checkout_that_broke_off_is_never_reported_as_finished(ask, server, monkeypatch, tmp_path):
    whole = server.git

    def broken(*args, **how):
        if "read-tree" in args:
            os.makedirs(os.path.join(args[1], "roles"))
            raise subprocess.TimeoutExpired("git", 900)
        return whole(*args, **how)

    monkeypatch.setattr(server, "git", broken)
    assert ask("/checkout", ref="side")[0] == 500
    assert list((tmp_path / "worktrees").iterdir()) == []
    monkeypatch.setattr(server, "git", whole)
    status, body = ask("/checkout", ref="side")
    assert status == 200
    tree = tmp_path / "worktrees" / body["sha"]
    assert "version: 2.0" in (tree / "roles" / "probe" / "meta" / "services.yml").read_text(encoding="utf-8")
    assert [folder.name for folder in tree.iterdir()] == ["roles"], "the page reads nothing else of a commit"


def test_a_tree_on_the_disk_is_answered_while_everything_is_busy(ask, server, monkeypatch):
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    written = ask("/checkout", ref="side")
    assert written[0] == 200
    with server.WRITING:
        assert ask("/checkout", ref="side") == written


def test_the_checkout_asked_for_last_is_the_last_to_go(ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 2)
    monkeypatch.setattr(server, "IDLE", 0)
    mirror("update-ref", "refs/heads/third", mirror("commit-tree", "-m", "probe", "main^{tree}"))
    kept = {ref: ask("/checkout", ref=ref)[1]["sha"] for ref in ("main", "side", "main", "third")}
    assert {tree.name for tree in (tmp_path / "worktrees").iterdir()} == {kept["main"], kept["third"]}
    shutil.rmtree(tmp_path / "worktrees" / kept["third"])
    assert ask("/checkout", ref="third")[0] == 200, "a tree lost in a crash is written again"


def test_no_visitor_takes_the_tree_another_one_reads(ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 1)
    monkeypatch.setattr(server, "MOST", 2)
    for name in ("third", "fourth"):
        mirror("update-ref", f"refs/heads/{name}", mirror("commit-tree", "-m", name, "main^{tree}"))
    trees = tmp_path / "worktrees"
    read = {ref: ask("/checkout", ref=ref)[1]["sha"] for ref in ("side", "third")}
    status, body = ask("/checkout", ref="fourth")
    assert (status, body) == (503, {"error": "too many revisions are being read at once, try again later"})
    assert {tree.name for tree in trees.iterdir()} == set(read.values())
    assert ask("/checkout", ref="third")[0] == 200
    assert ask("/checkout", ref="main")[0] == 200, "what every visitor sees first is always served"

    for tree in trees.iterdir():
        os.utime(tree, (time.time() - server.IDLE - 60,) * 2)
    fourth = ask("/checkout", ref="fourth")[1]["sha"]
    assert [tree.name for tree in trees.iterdir()] == [fourth]


def test_a_new_revision_takes_the_place_of_the_one_written_longest_ago(
        ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 1)
    monkeypatch.setattr(server, "MOST", 3)
    monkeypatch.setattr(server, "GRACE", 0)
    for name in ("third", "fourth"):
        mirror("update-ref", f"refs/heads/{name}", mirror("commit-tree", "-m", name, "main^{tree}"))
    trees = tmp_path / "worktrees"
    read = {ref: ask("/checkout", ref=ref)[1]["sha"] for ref in ("main", "side", "third")}
    assert ask("/checkout", ref="side")[0] == 200
    status, fourth = ask("/checkout", ref="fourth")
    assert status == 200
    assert {tree.name for tree in trees.iterdir()} == {read["main"], read["third"], fourth["sha"]}, \
        "asking again saves no place, and what every visitor sees first is never taken"
    assert (trees / fourth["sha"] / "roles").is_dir()

    monkeypatch.setattr(server, "GRACE", 60)
    assert ask("/checkout", ref="side")[0] == 503, "who was just sent to a tree may still read it"
    assert (trees / read["third"]).is_dir()

    server.WRITTEN.clear()
    unfinished = trees / "incoming.one"
    unfinished.mkdir()
    assert ask("/checkout", ref="side")[0] == 200, "a tree of an earlier start keeps its place from nobody"
    assert unfinished.is_dir(), "a tree still being written stays"


def test_a_route_that_stays_busy_says_so_and_keeps_no_other_one_waiting(ask, server, monkeypatch):
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    monkeypatch.setitem(server.SEATS, "/log", threading.BoundedSemaphore(1))
    with server.SEATS["/log"]:
        assert ask("/log") == (503, {"error": "too many visitors ask for this at once, try again later"})
        assert ask("/catalog")[0] == 200
    assert ask("/log")[0] == 200
    assert ask("/log", ref="gone")[0] == 502
    assert ask("/log")[0] == 200, "a refused question gives its seat back"


def test_a_full_route_answers_at_once_and_keeps_no_other_one_waiting(ask, server, monkeypatch):
    seat, places = Watched(threading.Lock()), threading.BoundedSemaphore(1)
    monkeypatch.setitem(server.SEATS, "/log", seat)
    monkeypatch.setitem(server.PLACES, "/log", places)
    with ThreadPoolExecutor(1) as visitor:
        with seat.lock:
            waiting = visitor.submit(ask, "/log")
            assert seat.asked.wait(10)
            assert ask("/log") == (503, {"error": "too many visitors ask for this at once, try again later"})
            assert ask("/catalog")[0] == 200
            assert not waiting.done()
        assert waiting.result(30)[0] == 200
    assert places.acquire(timeout=10), "an answered visitor gives the place back"
    places.release()
    assert ask("/log", ref="gone")[0] == 502
    assert places.acquire(timeout=10), "a refused one does too"


@pytest.fixture
def visitor(ask, server, monkeypatch):
    """Returns: (connection, places, read): a visitor of /log, whose one place is
        free again once the request is over, and the refs that were read.
    """
    places, read = threading.BoundedSemaphore(1), []
    monkeypatch.setitem(server.PLACES, "/log", places)
    monkeypatch.setattr(server, "log", lambda ref, *_: read.append(ref) or [])
    with socket.create_connection(("127.0.0.1", ask.port)) as connection:
        yield connection, places, read


REQUEST = b"GET /log HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"


def test_who_has_left_waits_no_longer(server, monkeypatch, visitor):
    connection, places, read = visitor
    seat = Watched(threading.Lock())
    monkeypatch.setitem(server.SEATS, "/log", seat)
    with seat.lock:
        connection.sendall(REQUEST)
        assert seat.asked.wait(10)
        assert not places.acquire(timeout=1.5 * server.GLANCE), "who is still there keeps waiting"
        connection.close()
        assert places.acquire(timeout=20)
    assert read == []


@pytest.mark.parametrize("stays", [True, False])
def test_nothing_is_read_for_who_left_before_the_turn_came(server, monkeypatch, visitor, stays):
    connection, places, read = visitor
    begun = threading.Event()

    class Seat:
        def acquire(self, timeout):
            if not stays:
                connection.close()
            begun.set()
            return True

        def release(self):
            pass

    monkeypatch.setitem(server.SEATS, "/log", Seat())
    connection.sendall(REQUEST)
    assert begun.wait(10)
    assert places.acquire(timeout=20)
    assert len(read) == stays


def test_an_artifact_somebody_else_fetches_is_waited_for_only_so_long(ask, server, monkeypatch):
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    with server.artifacts.lock("7"):
        assert ask("/artifact", id="7")[0] == 503


def test_an_artifact_without_room_beside_the_others_is_asked_for_again_later(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "UNPACKED", str(tmp_path / "artifacts"))
    monkeypatch.setenv("MIG_GITHUB_TOKEN", "probe")
    monkeypatch.setattr(server.artifacts, "_meta", lambda *_: {"name": "playwright-probe", "size_in_bytes": 1})
    monkeypatch.setattr(server.artifacts, "RESERVED", {"1": server.artifacts.BUDGET})
    assert ask("/artifact", id="7") == (
        503, {"error": "too many artifacts are being unpacked at once, try again later"})


def test_an_unexpected_error_tells_the_visitor_nothing_of_the_settings(ask, server, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(server, "UNPACKED", str(tmp_path / "artifacts"))
    monkeypatch.setenv("MIG_GITHUB_TOKEN", "dummy-value\n")
    assert ask("/artifact", id="7") == (500, {"error": "the server could not answer this"})
    told = capsys.readouterr().err
    assert "/artifact failed: ValueError" in told
    assert "dummy-value" not in told


def test_the_forks_are_printed_one_per_line(server, monkeypatch, capsys):
    monkeypatch.setattr(server.sys, "argv", ["git.py", "forks"])
    monkeypatch.setenv("MIG_GITHUB_TOKEN", "dummy-value")
    monkeypatch.setattr(server.artifacts, "forks", lambda root, token: [f"{root}-of-{token}", "b/two"])
    assert server.main() == 0
    assert capsys.readouterr().out == "infinito-nexus/core-of-dummy-value\nb/two\n"


def test_forks_that_cannot_be_listed_are_an_error_and_no_empty_list(server, monkeypatch, capsys):
    monkeypatch.setattr(server.sys, "argv", ["git.py", "forks"])
    monkeypatch.setenv("MIG_GITHUB_TOKEN", "dummy-value\n")
    assert server.main() == 1
    told = capsys.readouterr()
    assert told.out == ""
    assert "ValueError" in told.err
    assert "dummy-value" not in told.err


def test_a_checkout_waits_only_so_long_for_the_one_being_written(ask, server, monkeypatch):
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    with server.WRITING:
        assert ask("/checkout", ref="side")[0] == 503
    assert ask("/checkout", ref="side")[0] == 200


def test_a_slow_checkout_holds_up_no_other_commit(ask, server, monkeypatch):
    whole, started, over, written = server.git, threading.Event(), threading.Event(), []
    slow, tree = ask("/log", ref="side")[1][0]["sha"], Watched(threading.Lock())

    def git(*args, **how):
        if args[-1] == f"{slow}:roles":
            written.append(slow)
            started.set()
            assert over.wait(30)
        return whole(*args, **how)

    monkeypatch.setattr(server, "git", git)
    monkeypatch.setitem(server.TREE_LOCKS, slow, tree)
    with ThreadPoolExecutor(2) as visitors:
        try:
            same = [visitors.submit(ask, "/checkout", ref="side")]
            assert started.wait(10)
            tree.asked.clear()
            same.append(visitors.submit(ask, "/checkout", ref="side"))
            assert tree.asked.wait(10)
            with monkeypatch.context() as impatient:
                impatient.setattr(server, "PATIENCE", 0.5)
                assert ask("/checkout", ref="main")[0] == 200
            assert not any(one.done() for one in same)
        finally:
            over.set()
        assert [one.result(30)[1]["sha"] for one in same] == [slow, slow]
    assert written == [slow], "two visitors of one commit share its tree"


def test_only_so_many_trees_are_written_at_once(ask, server, monkeypatch):
    held = ask("/checkout", ref="main")
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    monkeypatch.setattr(server, "TREE_SEATS", threading.BoundedSemaphore(1))
    with server.TREE_SEATS:
        assert ask("/checkout", ref="side")[0] == 503
        assert ask("/checkout", ref="main") == held
    assert ask("/checkout", ref="side")[0] == 200


def test_a_tree_somebody_else_finished_needs_no_place(ask, server, monkeypatch, tmp_path):
    side, tree = ask("/log", ref="side")[1][0]["sha"], Watched(threading.Lock())
    monkeypatch.setattr(server, "TREE_SEATS", threading.BoundedSemaphore(1))
    monkeypatch.setitem(server.TREE_LOCKS, side, tree)
    with ThreadPoolExecutor(1) as visitor, server.TREE_SEATS:
        with tree.lock:
            waiting = visitor.submit(ask, "/checkout", ref="side")
            assert tree.asked.wait(10)
            server.write(side, str(tmp_path / "worktrees" / side))
            monkeypatch.setattr(server, "PATIENCE", 0.5)
        assert waiting.result(30)[0] == 200


def test_a_tree_nobody_waits_for_keeps_no_lock(ask, server, monkeypatch):
    monkeypatch.setattr(server, "TREE_LOCKS", type(server.TREE_LOCKS)())
    assert [ask("/checkout", ref=ref)[0] for ref in ("main", "side", "side")] == [200] * 3
    assert list(server.TREE_LOCKS) == []


def test_what_others_clean_up_costs_no_tree_its_place(ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 2)
    monkeypatch.setattr(server, "MOST", 2)
    mirror("update-ref", "refs/heads/third", mirror("commit-tree", "-m", "third", "side^{tree}"))
    trees = tmp_path / "worktrees"
    kept = trees / ask("/checkout", ref="side")[1]["sha"]
    os.utime(kept, (time.time() - server.IDLE - 60,) * 2)
    for name in ("outgoing.one", "outgoing.two"):
        (trees / name).mkdir()
    assert ask("/checkout", ref="third")[0] == 200
    assert kept.is_dir()


def test_a_clean_up_that_broke_off_is_finished_by_a_later_one(ask, server, tmp_path):
    left = tmp_path / "worktrees" / "outgoing.dead"
    left.mkdir(parents=True)
    os.utime(left, (time.time() - server.IDLE - 60,) * 2)
    assert ask("/checkout", ref="side")[0] == 200
    assert not left.exists()


def test_a_long_clean_up_holds_up_no_other_visitor(ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 1)
    mirror("update-ref", "refs/heads/third", mirror("commit-tree", "-m", "third", "main^{tree}"))
    stale = tmp_path / "worktrees" / ask("/checkout", ref="side")[1]["sha"]
    os.utime(stale, (time.time() - server.IDLE - 60,) * 2)
    remove, started, over = shutil.rmtree, threading.Event(), threading.Event()

    def slow(folder, *args, **how):
        if (Path(folder) / stale.name).exists():
            started.set()
            assert over.wait(30)
        return remove(folder, *args, **how)

    monkeypatch.setattr(shutil, "rmtree", slow)
    with ThreadPoolExecutor(1) as visitor:
        try:
            cleaning = visitor.submit(ask, "/checkout", ref="main")
            assert started.wait(10)
            with monkeypatch.context() as impatient:
                impatient.setattr(server, "PATIENCE", 0.5)
                assert ask("/checkout", ref="third")[0] == 200
            assert not cleaning.done()
        finally:
            over.set()
        assert cleaning.result(30)[0] == 200
    assert len(list((tmp_path / "worktrees").iterdir())) == 2


def test_a_tree_that_took_long_to_write_is_new_once_it_is_there(ask, server, monkeypatch, tmp_path):
    whole = server.git

    def slow(*args, **how):
        answer = whole(*args, **how)
        if "read-tree" in args:
            os.utime(args[1], (time.time() - server.IDLE - 60,) * 2)
        return answer

    monkeypatch.setattr(server, "git", slow)
    tree = tmp_path / "worktrees" / ask("/checkout", ref="side")[1]["sha"]
    assert tree.stat().st_mtime > time.time() - server.IDLE


def test_a_write_that_ends_during_the_clean_up_breaks_nothing(ask, server, monkeypatch):
    listed = os.listdir
    monkeypatch.setattr(server.os, "listdir", lambda folder: [*listed(folder), "incoming.over"])
    assert ask("/checkout", ref="side")[0] == 200


def test_a_tree_asked_for_during_the_clean_up_stays(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 1)
    read, move = ask("/checkout", ref="side"), os.rename
    tree = tmp_path / "worktrees" / read[1]["sha"]
    os.utime(tree, (time.time() - server.IDLE - 60,) * 2)
    renewed = []

    def rename(source, target):
        if source == str(tree) and not renewed:
            renewed.append(ask("/checkout", ref="side"))
        move(source, target)

    monkeypatch.setattr(server.os, "rename", rename)
    assert ask("/checkout", ref="main")[0] == 200
    assert renewed == [read]
    assert (tree / "roles" / "probe" / "meta" / "services.yml").is_file()


def test_no_date_a_fork_writes_moves_the_time_line(ask, mirror):
    whole = ask("/catalog")[1]["span"]
    tree = mirror("rev-parse", "main^{tree}")
    dates = {"early": "86400 +0000", "late": "4102444800 +0000", "odd": "99999999999999999999 +0000",
             "zone": "1700000000 +9999"}
    for name, date in dates.items():
        who = f"probe <probe@example.invalid> {date}"
        raw = f"tree {tree}\nauthor {who}\ncommitter {who}\n\nprobe\n"
        sha = mirror("hash-object", "-t", "commit", "-w", "--stdin", "--literally", input=raw.encode())
        mirror("update-ref", f"refs/remotes/f1/{name}", sha)
    status, listed = ask("/catalog")
    assert status == 200
    told = {ref["name"]: ref["date"] for repo in listed["repos"] if repo["remote"] == "f1" for ref in repo["refs"]}
    assert set(told) == set(dates)
    assert datetime.fromisoformat(told["zone"]).timestamp() == 1700000000
    assert datetime.fromisoformat(ask("/log", ref="f1/zone")[1][0]["date"]).timestamp() == 1700000000
    assert listed["span"] == whole


def test_a_fork_lists_its_newest_refs_only(ask, server, mirror, monkeypatch):
    monkeypatch.setattr(server, "FORK_REFS", 2)
    for name in ("a", "b", "c"):
        mirror("update-ref", f"refs/remotes/f1/{name}", "main")
        mirror("update-ref", f"refs/heads/{name}", "main")
    mirror("update-ref", "refs/remotes/f1/c", "side")
    repos = {repo["remote"]: [ref["name"] for ref in repo["refs"]] for repo in ask("/catalog")[1]["repos"]}
    assert len(repos["f1"]) == 2
    assert repos["origin"] == ["a", "b", "c", "main", "side"]


@pytest.fixture
def forks(ask, server, monkeypatch, tmp_path):
    config = ["git", "--git-dir", server.MIRROR, "config"]
    for name in ("f1", "f2"):
        subprocess.run([*config, f"remote.{name}.url", (tmp_path / "source").as_uri()], check=True)
        subprocess.run([*config, f"remote.{name}.fetch", f"+refs/heads/*:refs/remotes/{name}/*"], check=True)
    subprocess.run([*config, "remote.f1.uploadpack", "sleep 30;"], check=True)
    monkeypatch.setattr(server, "remotes", lambda: {"origin": "", "f1": "", "f2": ""})
    return lambda: {name for name in ("f1", "f2") if server.refs_of(name)}


@pytest.fixture
def first_fetch(server, tmp_path):
    def run():
        return subprocess.run([sys.executable, server.__file__, "fetch"], capture_output=True, text=True,
                              env={**os.environ, "MIG_GIT_HOME": str(tmp_path)}, timeout=60)

    return run


@pytest.mark.usefixtures("forks")
def test_a_first_fetch_that_missed_the_root_ends_with_an_error(server, first_fetch):
    config = ["git", "--git-dir", server.MIRROR, "config"]
    subprocess.run([*config, "--unset", "remote.f1.uploadpack"], check=True)
    assert first_fetch().returncode == 0
    subprocess.run([*config, "remote.origin.url", "file:///nowhere"], check=True)
    subprocess.run(["git", "--git-dir", server.MIRROR, "update-ref", "-d", "refs/remotes/f2/side"], check=True)
    failed = first_fetch()
    assert failed.returncode == 1
    assert "nowhere" in failed.stderr
    assert "side" in {ref["name"] for ref in server.refs_of("f2")}, "the forks still have their turn"


def test_a_root_that_hangs_costs_the_forks_no_round(server, monkeypatch, forks, capsys):
    config = ["git", "--git-dir", server.MIRROR, "config"]
    subprocess.run([*config, "--unset", "remote.f1.uploadpack"], check=True)
    subprocess.run([*config, "remote.origin.uploadpack", "sleep 30;"], check=True)
    subprocess.run(["git", "--git-dir", server.MIRROR, "update-ref", "-d", "refs/remotes/f2/side"], check=True)
    monkeypatch.setattr(server, "LONGEST", 2)
    monkeypatch.setattr(server, "MIRROR_KIB", 0)
    with pytest.raises(server.Failed, match="no fork is fetched"):
        server.fetch()
    assert "fetching the root failed" in capsys.readouterr().err, "the forks hide no cause"
    monkeypatch.setattr(server, "MIRROR_KIB", 1 << 30)
    with pytest.raises(subprocess.TimeoutExpired):
        server.fetch()
    assert forks() == {"f1", "f2"}
    assert "side" in {ref["name"] for ref in server.refs_of("f2")}


def test_a_root_that_ran_out_of_time_is_an_error_too(server, monkeypatch):
    def fetch():
        raise subprocess.TimeoutExpired("git", server.LONGEST)

    monkeypatch.setattr(server, "fetch", fetch)
    assert server.refetch(0, rounds=1) is False
    monkeypatch.setattr(server, "fetch", lambda: None)
    assert server.refetch(0, rounds=1) is True


@pytest.mark.usefixtures("forks")
def test_a_fork_that_grew_too_much_in_the_first_fetch_is_not_fetched_again(
        server, monkeypatch, tmp_path, first_fetch):
    fork = tmp_path / "fork"
    who = ["-c", "user.name=probe", "-c", "user.email=probe@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "clone", str(tmp_path / "source"), str(fork)], check=True, capture_output=True)
    (fork / "large").write_bytes(os.urandom(200 * 1024))
    subprocess.run(["git", "add", "large"], cwd=fork, check=True)
    subprocess.run(["git", *who, "commit", "--no-verify", "-m", "large"], cwd=fork, check=True, capture_output=True)
    config = ["git", "--git-dir", server.MIRROR, "config"]
    subprocess.run([*config, "--unset", "remote.f1.uploadpack"], check=True)
    subprocess.run([*config, "remote.f1.url", fork.as_uri()], check=True)
    monkeypatch.setattr(server, "remotes", lambda: {"origin": "", "f1": ""})
    assert first_fetch().returncode == 0
    subprocess.run(["git", "branch", "later"], cwd=fork, check=True)
    monkeypatch.setattr(server, "FORK_KIB", 100)
    server.fetch()
    assert "later" not in {ref["name"] for ref in server.refs_of("f1")}
    monkeypatch.setattr(server, "FORK_KIB", 1000)
    server.fetch()
    assert "later" in {ref["name"] for ref in server.refs_of("f1")}


@pytest.mark.usefixtures("forks")
def test_a_count_that_cannot_be_written_stops_no_later_round(server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "FORK_SECONDS", 1)
    (tmp_path / "grown.json").mkdir()
    assert server.refetch(0, rounds=1) is False
    (tmp_path / "grown.json").rmdir()
    assert server.refetch(0, rounds=1) is True


def test_one_slow_fork_costs_the_others_only_its_own_time(server, monkeypatch, forks):
    monkeypatch.setattr(server, "FORK_SECONDS", 5)
    begun = time.monotonic()
    server.fetch()
    assert time.monotonic() - begun < 25
    assert forks() == {"f2"}


def test_a_round_that_ran_out_of_time_goes_on_with_the_fork_that_waited_longest(server, monkeypatch, forks):
    monkeypatch.setattr(server, "FORK_SECONDS", 5)
    monkeypatch.setattr(server, "REFRESH", 0)
    server.fetch()
    assert forks() == set()
    server.fetch()
    assert forks() == {"f2"}


def test_a_fork_that_grew_too_much_is_left_out(server, monkeypatch, forks):
    monkeypatch.setattr(server, "GROWN", {"f1": server.FORK_KIB + 1, "f2": server.FORK_KIB + 1})
    server.fetch()
    assert forks() == set()
    assert server.TRIED == {}


def test_what_a_fork_adds_is_counted(server, monkeypatch, forks):
    sizes = iter((10, 10, 10, 25, 25, 25, 25, 5))
    monkeypatch.setattr(server, "FORK_SECONDS", 1)
    monkeypatch.setattr(server, "held", lambda: next(sizes))
    server.fetch()
    assert server.GROWN == {"f1": 0, "f2": 15}
    server.fetch()
    assert server.GROWN == {"f1": 0, "f2": 15}, "what a fork takes back buys it no new room"


def test_the_branches_of_a_fork_count_towards_its_room(server, monkeypatch, forks, tmp_path):
    config = ["git", "--git-dir", server.MIRROR, "config"]
    subprocess.run([*config, "--unset", "remote.f1.uploadpack"], check=True)
    monkeypatch.setattr(server, "remotes", lambda: {"origin": "", "f1": ""})
    monkeypatch.setattr(server, "FORK_KIB", 100)

    def branches(*names):
        subprocess.run(["git", "update-ref", "--stdin"], cwd=tmp_path / "source", check=True,
                       input="".join(f"create refs/heads/{name} side\n" for name in names).encode())

    def fetched():
        server.fetch()
        return {ref["name"] for ref in server.refs_of("f1")}

    branches("few")
    assert "few" in fetched()
    branches(*(f"b{number}/a" for number in range(50)))
    assert "b49/a" in fetched()
    branches("later")
    assert "later" not in fetched()
    monkeypatch.setattr(server, "FORK_KIB", 10_000)
    assert "later" in fetched()


@pytest.mark.usefixtures("ask")
def test_branches_count_the_same_once_git_has_packed_them(server):
    before = server.held()
    subprocess.run(["git", "update-ref", "--stdin"], cwd=server.MIRROR, check=True,
                   input="".join(f"create refs/remotes/f1/b{number}/a HEAD\n" for number in range(50)).encode())
    loose = server.held()
    assert loose >= before + 100 * server.REF_KIB, "each branch and the folder it needs"
    subprocess.run(["git", "pack-refs", "--all", "--no-prune"], cwd=server.MIRROR, check=True)
    assert server.held() == loose, "a branch that lies there twice counts once"
    subprocess.run(["git", "pack-refs", "--all"], cwd=server.MIRROR, check=True)
    assert server.held() == loose


def test_a_fetch_moves_the_branches_of_the_root(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "remotes", lambda: {"origin": ""})
    before = ask("/log", ref="side")[1]
    source = tmp_path / "source"
    subprocess.run(["git", "branch", "--force", "side", "pull-request"], cwd=source, check=True, capture_output=True)
    subprocess.run(["git", "branch", "--delete", "--force", "main"], cwd=source, check=True, capture_output=True)
    server.fetch()
    assert before[0]["message"] == "TODO 2.0"
    assert ask("/log", ref="side")[1][0]["message"] == "TODO 3.0"
    assert ask("/log", ref="main")[0] == 502


def test_a_renamed_default_branch_is_followed(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "remotes", lambda: {"origin": ""})
    newest = ask("/log")[1][0]["sha"]
    assert ask("/catalog")[1]["default"] == "main"
    source = tmp_path / "source"
    subprocess.run(["git", "branch", "--move", "main", "trunk"], cwd=source, check=True, capture_output=True)
    subprocess.run(["git", "switch", "trunk"], cwd=source, check=True, capture_output=True)
    server.fetch()
    assert ask("/log")[1][0]["sha"] == newest
    assert ask("/log", ref="main")[0] == 502
    assert ask("/catalog")[1]["default"] == "trunk"


def test_the_default_branch_is_named_as_the_catalogue_lists_it(ask, mirror):
    mirror("update-ref", "refs/tags/main", "side")
    listed = ask("/catalog")[1]
    [root] = [repo for repo in listed["repos"] if repo["remote"] == "origin"]
    assert [ref["name"] for ref in root["refs"] if ref["ref"] == listed["default"]] == [listed["default"]]
    assert ask("/log", ref=listed["default"])[1] == ask("/log", ref="refs/heads/main")[1]


def test_a_default_branch_the_mirror_lost_is_named_by_nobody(ask, mirror):
    mirror("symbolic-ref", "HEAD", "refs/heads/gone")
    assert ask("/catalog")[1]["default"] == ""


def test_a_lost_default_branch_is_not_mistaken_for_one_below_its_name(ask, mirror):
    mirror("update-ref", "refs/heads/gone/a", "side")
    mirror("symbolic-ref", "HEAD", "refs/heads/gone")
    assert ask("/catalog")[1]["default"] == ""


def test_a_mirror_that_stands_on_a_commit_names_no_default_branch(ask, mirror):
    mirror("update-ref", "--no-deref", "HEAD", "side")
    status, listed = ask("/catalog")
    assert (status, listed["default"]) == (200, "")


def test_only_what_a_dead_fetch_left_behind_is_removed(ask, server):
    packs = Path(server.MIRROR, "objects", "pack")
    old, young = packs / "tmp_pack_old", packs / "tmp_pack_young"
    kept = {path.name for path in packs.iterdir()}
    for left in (old, young):
        left.write_bytes(b"half")
    os.utime(old, (time.time() - server.LONGEST - 60,) * 2)
    server.remove_broken_off_packs()
    assert {path.name for path in packs.iterdir()} == {*kept, young.name}


def test_two_fetches_never_run_at_once(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "remotes", lambda: {"origin": ""})
    with open(tmp_path / "fetch.lock", "w", encoding="utf-8") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        second = threading.Thread(target=server.fetch, daemon=True)
        second.start()
        second.join(1)
        assert second.is_alive()
        fcntl.flock(other, fcntl.LOCK_UN)
        second.join(30)
        assert not second.is_alive()


def test_a_full_mirror_follows_the_root_alone(server, monkeypatch, forks):
    monkeypatch.setattr(server, "MIRROR_KIB", 0)
    with pytest.raises(server.Failed, match="no fork is fetched"):
        server.fetch()
    assert forks() == set()


def test_no_name_or_subject_of_a_fork_breaks_the_answers(ask, mirror):
    subject = "one\u2028two\rthree\x85four"
    sha = mirror("commit-tree", "main^{tree}", input=subject.encode())
    mirror("update-ref", "refs/remotes/f1/odd\u2028name", sha)
    mirror("update-ref", b"refs/remotes/f1/raw\xffbyte", sha)
    status, listed = ask("/catalog")
    assert status == 200
    assert [ref["name"] for repo in listed["repos"] if repo["remote"] == "f1" for ref in repo["refs"]] == [
        "odd\u2028name", "raw\ufffdbyte"]
    assert [one["message"] for one in ask("/log", ref=sha)[1]] == [subject]


def test_a_branch_whose_name_lost_bytes_is_read_by_the_tip_of_the_catalog(ask, mirror):
    written = {}
    for name, subject in ((b"raw\xffbyte", "broken name"), ("raw\ufffdbyte".encode(), "real name")):
        sha = mirror("commit-tree", "main^{tree}", "-m", subject)
        mirror("update-ref", b"refs/remotes/f1/" + name, sha)
        written[sha] = [subject]
    listed = [ref for repo in ask("/catalog")[1]["repos"] if repo["remote"] == "f1" for ref in repo["refs"]]
    assert [ref["name"] for ref in listed] == ["raw\ufffdbyte"] * 2
    assert {ref["tip"]: [one["message"] for one in ask("/log", ref=ref["tip"])[1]] for ref in listed} == written


def test_commits_too_large_to_list_are_refused_and_the_others_are_read(ask, server, mirror, monkeypatch):
    monkeypatch.setattr(server, "LOG_BYTES", 5000)
    sha = mirror("commit-tree", "main^{tree}", input=b"x" * 6000)
    mirror("update-ref", "refs/remotes/f1/long", sha)
    assert ask("/log", ref="f1/long") == (
        502, {"error": "the commits of this ref are too large to list, ask for fewer"})
    assert [one["message"] for one in ask("/log", ref="side")[1]] == ["TODO 2.0", "TODO 1.0"]


def test_every_commit_is_dated_in_utc_wherever_the_server_runs(ask, monkeypatch):
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    dates = [datetime.fromisoformat(one["date"]) for one in ask("/log", ref="side")[1]]
    assert [date.utcoffset() for date in dates] == [timedelta(0)] * 2


def test_no_limit_lifts_the_cap(ask):
    assert len(ask("/log", ref="side", limit="-1")[1]) == 1


@pytest.mark.parametrize("route", ["/log", "/checkout", "/todos"])
def test_a_ref_never_reaches_git_as_an_option(ask, tmp_path, route):
    written = tmp_path / "written"
    status, body = ask(route, ref=f"--output={written}")
    assert status == 502
    assert body == {"error": "this mirror holds no such ref"}
    assert not written.exists()


def test_no_visitor_chooses_whose_pins_everybody_sees(ask):
    status, roles = ask("/updates", ref="side", fresh="true")
    assert status == 200
    assert "version: 1.0" in roles["probe"]


def test_an_older_list_of_updates_is_shown_while_the_registries_are_asked(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server.updates, "cached", CACHED)
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    with server.updates.ASKING:
        assert ask("/updates")[0] == 503
        (tmp_path / "updates.json").write_text(json.dumps({"at": 1, "items": ["old"]}), encoding="utf-8")
        assert ask("/updates") == (200, {"at": 1, "items": ["old"], "running": True})


def test_the_pins_are_those_of_the_branch_once_the_wait_is_over(ask, server, mirror, monkeypatch, tmp_path):
    asking = Watched(threading.Lock())
    monkeypatch.setattr(server.updates, "cached", CACHED)
    monkeypatch.setattr(server.updates, "ASKING", asking)
    monkeypatch.setattr(server.updates, "tags", lambda *_: [])
    with ThreadPoolExecutor(1) as visitor:
        asking.lock.acquire()
        try:
            waiting = visitor.submit(ask, "/updates")
            assert asking.asked.wait(10)
            mirror("update-ref", "refs/heads/main", "refs/heads/side")
        finally:
            asking.lock.release()
        assert waiting.result(30)[0] == 200
    stored = json.loads((tmp_path / "updates.json").read_text(encoding="utf-8"))
    assert [one["version"] for one in stored["items"]] == ["2.0"]


def test_a_report_on_the_disk_needs_no_seat(ask, server, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "PATIENCE", 0.1)
    monkeypatch.setattr(server, "UNPACKED", str(tmp_path / "artifacts"))
    monkeypatch.setitem(server.SEATS, "/artifact", threading.BoundedSemaphore(1))
    monkeypatch.setenv("MIG_GITHUB_TOKEN", "probe")
    asked = []
    monkeypatch.setattr(server.artifacts, "_meta", lambda *_: asked.append(_))
    held = tmp_path / "artifacts" / "7"
    held.mkdir(parents=True)
    results = {"id": 7, "name": "probe", "bytes": 0, "reports": []}
    (held / server.artifacts.RESULTS).write_text(json.dumps(results), encoding="utf-8")
    with server.SEATS["/artifact"]:
        assert ask("/artifact", id="7") == (200, results)
        assert ask("/artifact", id="8")[0] == 503
    assert asked == [], "GitHub is not asked for a visitor who found no place"


@pytest.fixture
def noted(server, monkeypatch, tmp_path):
    names = ["a:7:b.py", "é.py", "z.py", "deep/TODO.md"]
    for name in names:
        written = tmp_path / name
        written.parent.mkdir(exist_ok=True)
        written.write_text("# TODO first\n" * 5000, encoding="utf-8")
    monkeypatch.setattr(server, "MIRROR", str(tmp_path / ".git"))
    who = ["-c", "user.name=probe", "-c", "user.email=probe@example.invalid", "-c", "commit.gpgsign=false"]
    for args in (["init", "-b", "main"], ["add", *names], [*who, "commit", "--no-verify", "-m", "notes"]):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    return names


def test_the_first_notes_by_path_are_kept_whatever_a_file_is_called(server, monkeypatch, noted):
    monkeypatch.setattr(server.todos, "LIMIT", 17_000)
    answer = server.todos.collect(server.streamed, "HEAD")
    assert answer["capped"] is True
    assert list(dict.fromkeys(one["path"] for one in answer["items"])) == ["a:7:b.py", "deep/TODO.md", "z.py", "é.py"]


@pytest.mark.parametrize("piece", [1, 7, 1 << 16])
def test_every_file_is_found_whatever_bytes_its_name_holds(server, monkeypatch, noted, tmp_path, piece):
    names = [b"line\nbreak.py", b"raw\xfe.py", b"raw\xff.py", "raw\U0001f600.py".encode()]
    for name in names:
        with open(os.path.join(os.fsencode(tmp_path), name), "wb") as odd:
            odd.write("# é FIXME one\n# TODO two\n".encode())
    subprocess.run(["git", "add", *names], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "rm", "-q", "--cached", *noted], cwd=tmp_path, check=True, capture_output=True)
    tree = subprocess.run(["git", "write-tree"], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(server, "PIECE", piece)

    def table():
        return [(os.fsencode(one["path"]), one["line"], one["kind"], one["text"])
                for one in server.todos.collect(server.streamed, tree)["items"]]

    every = [(name, *hit) for name in sorted(names) for hit in ((1, "fixme", "# é FIXME one"), (2, "todo", "# TODO two"))]
    assert table() == every
    monkeypatch.setattr(server.todos, "LIMIT", 5)
    assert table() == every[:5]


def test_git_ends_with_the_reader(server, monkeypatch, noted):
    started = []
    popen = subprocess.Popen

    def recorded(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(server.subprocess, "Popen", recorded)
    read = server.streamed(["grep", "-znI", "TODO", "HEAD"])
    assert next(read).startswith(b"HEAD:a:7:b.py\x001\0# TODO first\n")
    read.close()
    assert started[0].returncode is not None


def test_an_answer_cut_by_the_time_limit_is_no_answer(server, monkeypatch, tmp_path):
    never = tmp_path / "never"
    os.mkfifo(never)
    monkeypatch.setattr(server, "LONGEST", 0.2)
    with pytest.raises(server.Failed, match="ended before it was done"):
        list(server.streamed(["config", "--file", str(never), "--list"]))


def test_the_time_limit_also_ends_what_git_started(server, monkeypatch):
    monkeypatch.setattr(server, "LONGEST", 0.2)
    begun = time.monotonic()
    with pytest.raises(server.Failed, match="ended before it was done"):
        list(server.streamed(["-c", "alias.slow=!sleep 20; true", "slow"]))
    assert time.monotonic() - begun < 10


def test_an_answer_git_broke_off_is_no_answer(server, noted):
    with pytest.raises(server.Failed, match="ended before it was done"):
        list(server.streamed(["grep", "-n", "TODO", "no-such-ref"]))


def test_nothing_found_is_an_answer(server, noted):
    assert list(server.streamed(["grep", "-n", "nowhere-in-the-tree", "HEAD"])) == []
