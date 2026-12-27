import importlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mig"))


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
        run("add", "roles")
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
    monkeypatch.setattr(server.updates, "cached", lambda _home, roles, **_: roles)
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


@pytest.mark.parametrize("ref", ["^main", "main..side", "main...side", "main:roles", "main\n--all", "gone"])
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
        if args[:2] == ("worktree", "add"):
            os.makedirs(os.path.join(args[-2], "roles"))
            raise subprocess.TimeoutExpired("git", 900)
        return whole(*args, **how)

    monkeypatch.setattr(server, "git", broken)
    assert ask("/checkout", ref="side")[0] == 500
    assert list((tmp_path / "worktrees").iterdir()) == []
    monkeypatch.setattr(server, "git", whole)
    status, body = ask("/checkout", ref="side")
    assert status == 200
    assert (tmp_path / "worktrees" / body["sha"] / "roles" / "probe" / "meta" / "services.yml").is_file()


def test_the_checkout_asked_for_last_is_the_last_to_go(ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 2)
    mirror("update-ref", "refs/heads/third", mirror("commit-tree", "-m", "probe", "main^{tree}"))
    kept = {ref: ask("/checkout", ref=ref)[1]["sha"] for ref in ("main", "side", "main", "third")}
    assert {tree.name for tree in (tmp_path / "worktrees").iterdir()} == {kept["main"], kept["third"]}
    shutil.rmtree(tmp_path / "worktrees" / kept["third"])
    assert ask("/checkout", ref="third")[0] == 200, "a tree lost in a crash is written again"


def test_a_new_checkout_stays_while_the_others_are_asked_for(ask, server, mirror, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "KEEP", 2)
    mirror("update-ref", "refs/heads/third", mirror("commit-tree", "-m", "probe", "main^{tree}"))
    trees = tmp_path / "worktrees"
    for ref in ("main", "side"):
        os.utime(trees / ask("/checkout", ref=ref)[1]["sha"], (time.time() + 60,) * 2)
    assert (trees / ask("/checkout", ref="third")[1]["sha"]).is_dir()
    assert len(list(trees.iterdir())) == 2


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


def test_git_ends_with_the_reader(server, monkeypatch, noted):
    started = []
    popen = subprocess.Popen

    def recorded(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(server.subprocess, "Popen", recorded)
    read = server.streamed(["grep", "-znI", "TODO", "HEAD"])
    assert next(read) == "HEAD:a:7:b.py\x001\0# TODO first"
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
