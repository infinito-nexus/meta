import importlib
import json
import os
import subprocess
import sys
import threading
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


def test_no_name_or_subject_of_a_fork_breaks_the_answers(ask, server):
    who = {"GIT_AUTHOR_NAME": "probe", "GIT_AUTHOR_EMAIL": "probe@example.invalid",
           "GIT_COMMITTER_NAME": "probe", "GIT_COMMITTER_EMAIL": "probe@example.invalid"}

    def mirror(*args, said=None):
        return subprocess.run(["git", "--git-dir", server.MIRROR, *args], check=True, capture_output=True,
                              input=said, env={**os.environ, **who}).stdout.decode().strip()

    subject = "one\u2028two\rthree\x85four"
    sha = mirror("commit-tree", "main^{tree}", said=subject.encode())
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
