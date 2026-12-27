"""Serves the local git mirror to the browser.

A mirror of the root repository plus one promisor remote per fork answers every
question the timeline used to spend GitHub requests on, and a worktree at a
chosen commit gives the tables the roles tree as it stood then.

Endpoints (all GET, all JSON):
  /catalog                     repos, refs, tags and the overall commit span
  /log?ref=&since=&until=      commits on one ref, newest first
  /checkout?at=&ref=           worktree at the newest commit before `at`, on a
                               ref of the root
  /todos?ref=                  every TODO marker in the code and every line of
                               a TODO.md, on one ref of the root
  /updates?fresh=              every image pin of the root's roles tree against
                               the newest tag its registry lists
  /artifact?id=&repo=          a Playwright artifact of the root or a mirrored
                               fork, unpacked under /artifacts/<id>/, and its
                               results

Every MIG_GIT_REFRESH seconds the mirror fetches every remote again.
"""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import artifacts
import todos
import updates

ROOT = os.environ["MIG_GIT_ROOT"]
HOME = os.environ["MIG_GIT_HOME"]
MIRROR = os.path.join(HOME, "mirror.git")
TREES = os.path.join(HOME, "worktrees")
UNPACKED = os.path.join(HOME, "artifacts")
PORT = int(os.environ["MIG_GIT_PORT"])
KEEP = int(os.environ["MIG_GIT_KEEP"])
REFRESH = int(os.environ["MIG_GIT_REFRESH"])
# A bare clone keeps the root's branches as refs/heads, so it has no
# refs/remotes/origin and "origin/HEAD" resolves to nothing.
HEAD = "HEAD"
UNIT = "\x1f"
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
LONGEST = 900
NOTHING_FOUND = 1
WRITING = threading.Lock()


class Failed(Exception):
    pass


def git(*args, check=True):
    done = subprocess.run(
        ["git", "--git-dir", MIRROR, *args],
        capture_output=True, timeout=LONGEST,
    )
    if check and done.returncode != 0:
        raise Failed(done.stderr.decode(errors="replace").strip() or f"git {' '.join(args)} failed")
    return done.stdout.decode(errors="replace")


def streamed(args):
    """Args:
        args: the arguments of one git command.

    Returns: a generator of the lines git writes; closing it ends git and
        whatever git started.
    """
    with subprocess.Popen(["git", "--git-dir", MIRROR, *args], start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as running:
        overdue = threading.Timer(LONGEST, os.killpg, (running.pid, signal.SIGKILL))
        overdue.start()
        try:
            for line in running.stdout:
                yield line.decode(errors="replace").rstrip("\n")
            if running.wait() not in (0, NOTHING_FOUND):
                raise Failed(f"git {args[0]} ended before it was done")
        finally:
            overdue.cancel()
            if running.returncode is None:
                os.killpg(running.pid, signal.SIGKILL)


def lines(text):
    """Returns: the lines of text, cut at the newline only: a name or subject may hold the others."""
    return [line for line in text.split("\n") if line]


def commit_of(ref):
    """Args:
        ref: the ref as a visitor names it.

    Returns: the sha of its commit, so no git call ever reads a visitor's
        words as an option, and never one that first had to be fetched: the
        root also hands out commits of forks this mirror does not follow.
    """
    found = git("--no-lazy-fetch", "rev-parse", "--verify", "--quiet", "--end-of-options",
                f"{ref}^{{commit}}", check=False).strip()
    if not SHA.fullmatch(found):
        raise Failed("this mirror holds no such ref")
    return found


def own_commit_of(ref):
    """Args:
        ref: the ref as a visitor names it.

    Returns: the sha of its commit once a branch or tag of the root holds it.
    """
    found = commit_of(ref)
    if not git("for-each-ref", "--count=1", "--contains", found, "refs/heads", "refs/tags").strip():
        raise Failed("no branch or tag of the root holds this commit")
    return found


def remotes():
    listed = {}
    for line in lines(git("remote", "-v")):
        name, rest = line.split("\t", 1)
        listed[name] = rest.split(" ")[0]
    return listed


def refs_of(remote):
    # The mirrored root keeps its branches in refs/heads; every fork is a remote
    # and keeps them under refs/remotes. Asking the wrong one returns nothing.
    where = "refs/heads" if remote == "origin" else f"refs/remotes/{remote}"
    strip = 0 if remote == "origin" else len(remote) + 1
    out = git("for-each-ref", "--format=%(refname:short)" + UNIT + "%(objectname)"
              + UNIT + "%(committerdate:iso-strict)", where)
    found = []
    for line in lines(out):
        name, sha, date = line.split(UNIT)
        short = name[strip:]
        if not short or short == "HEAD":
            continue
        found.append({"name": short, "ref": name, "tip": sha, "date": date})
    return found


def tags():
    out = git("for-each-ref", "--format=%(refname:short)" + UNIT + "%(objectname)"
              + UNIT + "%(creatordate:iso-strict)", "refs/tags")
    listed = []
    for line in lines(out):
        name, sha, date = line.split(UNIT)
        listed.append({"name": name, "sha": sha, "date": date})
    return listed


def span():
    newest = git("log", "--all", "-1", "--format=%cI").strip()
    # --reverse would walk the whole graph before printing; sorting the roots is
    # the same answer for a fraction of the work.
    oldest = min(
        lines(git("log", "--all", "--max-parents=0", "--format=%cI")),
        default=newest,
    )
    return {"from": oldest, "to": newest}


def full_name(url):
    return url.rstrip("/").removesuffix(".git").split("github.com/")[-1]


def mirrored(repo):
    """Returns: repo when it is the root or one of its mirrored forks.

    The server token downloads what this names, so a stranger's repository
    must never get through.
    """
    if repo == ROOT or repo in {full_name(url) for url in remotes().values()}:
        return repo
    raise Failed(f"{repo} is not a repository of this mirror")


def catalog():
    listed = remotes()
    repos = []
    for name, url in sorted(listed.items()):
        repos.append({
            "remote": name,
            "url": url,
            "full_name": full_name(url),
            "refs": refs_of(name),
        })
    return {"root": ROOT, "repos": repos, "tags": tags(), "span": span()}


# Args:
#   ref: the ref whose roles tree is read.
# Returns: role name -> its meta/services.yml as written on that ref.
def services(ref):
    found = {}
    for path in lines(git("ls-tree", "-r", "--name-only", ref, "--", "roles/")):
        if not path.endswith("/meta/services.yml"):
            continue
        found[path.split("/")[1]] = git("show", f"{ref}:{path}", check=False)
    return found


def log(ref, since, until, limit):
    args = ["log", f"--format=%H{UNIT}%P{UNIT}%cI{UNIT}%s", f"--max-count={limit}"]
    if since:
        args.append(f"--since={since}")
    if until:
        args.append(f"--until={until}")
    args += ["--end-of-options", ref]
    walked = []
    for line in lines(git(*args)):
        sha, parents, date, message = line.split(UNIT, 3)
        walked.append({
            "sha": sha,
            "parents": parents.split() if parents else [],
            "date": date,
            "message": message,
        })
    return walked


def checkout(at, ref):
    found = git("rev-list", "-1", f"--before={at}", "--end-of-options", ref).strip() if at else git(
        "rev-parse", "--verify", "--end-of-options", ref).strip()
    if not found:
        raise Failed(f"{ref} has no commit before {at}")
    where = os.path.join(TREES, found)
    try:
        os.utime(where)
    except FileNotFoundError:
        with WRITING:
            if not os.path.isdir(where):
                write(found, where)
                prune(found)
    date = git("log", "-1", "--format=%cI", found).strip()
    return {"sha": found, "date": date, "path": f"/at/{found}/"}


def write(sha, where):
    """Args:
        sha: the commit whose tree is written.
        where: the folder that only ever holds the finished tree.
    """
    os.makedirs(TREES, exist_ok=True)
    git("worktree", "prune")
    with tempfile.TemporaryDirectory(prefix="incoming.", dir=TREES, ignore_cleanup_errors=True) as held:
        unfinished = os.path.join(held, sha)
        git("worktree", "add", "--detach", "--force", unfinished, sha)
        git("worktree", "move", unfinished, where)


def prune(asked):
    """Args:
        asked: the sha whose tree stays, however often the others are asked for.
    """
    kept = sorted(
        (os.path.join(TREES, name) for name in os.listdir(TREES) if name != asked),
        key=os.path.getmtime, reverse=True,
    )
    with tempfile.TemporaryDirectory(prefix="outgoing.", dir=TREES, ignore_cleanup_errors=True) as held:
        for stale in kept[KEEP - 1:]:
            os.rename(stale, os.path.join(held, os.path.basename(stale)))


def fetch():
    listed = [name for name in remotes() if name != "origin"]
    git("fetch", "--prune", "origin", check=False)
    if listed:
        git("fetch", "--multiple", "--prune", "--no-tags", *listed, check=False)


def refetch(seconds, rounds=None):
    """Args:
        seconds: the pause before each fetch.
        rounds: how many fetches before returning; None never returns.
    """
    while rounds is None or rounds > 0:
        time.sleep(seconds)
        try:
            fetch()
        except (Failed, subprocess.TimeoutExpired) as error:
            print(f"mig-git: refetch failed: {error}", file=sys.stderr)
        if rounds is not None:
            rounds -= 1


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        route = urlparse(self.path)
        query = {key: value[0] for key, value in parse_qs(route.query).items()}
        ref = query.get("ref", HEAD)
        try:
            if route.path in ("/catalog", "/catalog/"):
                body = catalog()
            elif route.path == "/log":
                body = log(
                    commit_of(ref),
                    query.get("since", ""),
                    query.get("until", ""),
                    max(1, min(int(query.get("limit", "20000")), 50000)),
                )
            elif route.path == "/checkout":
                body = checkout(query.get("at", ""), own_commit_of(ref))
            elif route.path == "/todos":
                body = todos.collect(streamed, own_commit_of(ref))
            elif route.path == "/updates":
                body = updates.cached(HOME, services(HEAD),
                                      fresh=query.get("fresh", "") == "true")
            elif route.path == "/artifact" and query.get("id", "").isdigit():
                body = artifacts.fetch(mirrored(query.get("repo", ROOT)), query["id"],
                                       os.environ.get("MIG_GITHUB_TOKEN", ""), UNPACKED)
            else:
                return self._answer(404, {"error": f"no route {route.path}"})
        except (Failed, artifacts.Failed) as error:
            return self._answer(502, {"error": str(error)})
        except Exception as error:  # noqa: BLE001
            return self._answer(500, {"error": f"{type(error).__name__}: {error}"})
        return self._answer(200, body)

    def _answer(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main():
    if not os.path.isdir(MIRROR):
        print(f"mig-git: no mirror at {MIRROR}", file=sys.stderr)
        return 1
    threading.Thread(target=refetch, args=(REFRESH,), daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
