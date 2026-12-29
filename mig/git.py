"""Serves the local git mirror to the browser.

Endpoints (all GET, all JSON):
  /catalog                     repos, refs, the root's default branch, tags and
                               the overall commit span
  /log?ref=&since=&until=      commits on one ref, newest first
  /checkout?at=&ref=           the folders the page reads, at the newest commit
                               before `at`, on a ref of the root
  /todos?ref=                  every TODO marker in the code and every line of
                               a TODO.md, on one ref of the root
  /updates?fresh=              every image pin of the root's roles tree against
                               the newest tag its registry lists
  /artifact?id=&repo=          a Playwright artifact of the root or a mirrored
                               fork, unpacked under /artifacts/<id>/, and its
                               results

Args:
  fetch                        fetches the root and the forks once, then ends,
                               with 1 when that failed
  forks                        prints the forks GitHub lists for the root, one
                               owner/name per line, then ends, with 1 when
                               GitHub did not answer
"""

import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from contextlib import closing, contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from weakref import WeakValueDictionary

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
REF_NAME = re.compile(r"(?!.*(?:\.\.|@\{))[^\x00-\x20\x7f~^:?*\[\\]+")
DATED = ("--date=iso-strict-local",)
LONGEST = 900
PIECE = 1 << 16
NOTHING_FOUND = 1
NO_FILES = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
WRITING = threading.Lock()
TREE_SEATS = threading.BoundedSemaphore(4)
TREE_LOCKS = WeakValueDictionary()
NAMING = threading.Lock()
OUTGOING = "outgoing."
INCOMING = "incoming."
PATIENCE = 120
GLANCE = 1
SEATS = {route: threading.BoundedSemaphore(4) for route in ("/catalog", "/checkout", "/todos", "/artifact")}
SEATS["/log"] = threading.BoundedSemaphore(2)
PLACES = {route: threading.BoundedSemaphore(20) for route in (*SEATS, "/updates")}
CROWDED = "too many visitors ask for this at once, try again later"
LOG_BYTES = 8 * 1024 * 1024
SERVED = ("roles", "meta", "tests")
IDLE = 1800
MOST = 20 * KEEP
GRACE = 60
WRITTEN = {}
FORK_SECONDS = 120
FORK_REFS = 500
FORK_KIB = 1024 * 1024
MIRROR_KIB = 8 * 1024 * 1024
REF_KIB = 4
TRIED = Counter()
GROWN = Counter()


class Failed(Exception):
    pass


class Busy(Failed):
    pass


class Visitor(threading.local):
    connection = None

    def left(self):
        """Returns: whether the visitor this thread works for has closed the connection."""
        if self.connection is None:
            return False
        try:
            return not self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except BlockingIOError:
            return False
        except OSError:
            return True


VISITOR = Visitor()


@contextmanager
def turn(seats):
    """Args:
        seats: the lock or semaphore this work needs.
    Raises:
        Busy: when none is free within PATIENCE, or the visitor has left.
    """
    ends = time.monotonic() + PATIENCE
    while not seats.acquire(timeout=max(0, min(GLANCE, ends - time.monotonic()))):
        if VISITOR.left() or time.monotonic() >= ends:
            raise Busy(CROWDED)
    try:
        if VISITOR.left():
            raise Busy("the visitor has left")
        yield
    finally:
        seats.release()


def git(*args, check=True, **env):
    done = subprocess.run(
        ["git", "--git-dir", MIRROR, *args],
        capture_output=True, timeout=LONGEST, env={**os.environ, "TZ": "UTC", **env},
    )
    if check and done.returncode != 0:
        raise Failed(done.stderr.decode(errors="replace").strip() or f"git {' '.join(args)} failed")
    return done.stdout.decode(errors="replace")


def streamed(args, seconds=None):
    """Args:
        args: the arguments of one git command.
        seconds: how long it may run; None for LONGEST.

    Returns: a generator of the bytes git writes, at most PIECE at once;
        closing it ends git and whatever git started.
    """
    with subprocess.Popen(["git", "--git-dir", MIRROR, *args], start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env={**os.environ, "TZ": "UTC"}) as running:
        overdue = threading.Timer(seconds or LONGEST, os.killpg, (running.pid, signal.SIGTERM))
        overdue.start()
        try:
            while piece := running.stdout.read1(PIECE):
                yield piece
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
    if not REF_NAME.fullmatch(ref):
        raise Failed("this mirror holds no such ref")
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
    newest = [] if remote == "origin" else ["--sort=-committerdate", f"--count={FORK_REFS}"]
    out = git("for-each-ref", *newest, "--format=%(refname:short)" + UNIT + "%(objectname)"
              + UNIT + "%(committerdate:iso-strict-local)", where)
    found = []
    for line in lines(out):
        name, sha, date = line.split(UNIT)
        short = name[strip:]
        if not short or short == "HEAD":
            continue
        found.append({"name": short, "ref": name, "tip": sha, "date": date})
    return sorted(found, key=lambda one: one["name"])


def default_branch():
    """Returns: the branch HEAD names, written as refs_of lists it, or '' when the mirror holds none."""
    branches = git("for-each-ref", "--format=%(refname)" + UNIT + "%(refname:short)", "refs/heads")
    named = git("symbolic-ref", "--quiet", HEAD, check=False).strip()
    return dict(line.split(UNIT) for line in lines(branches)).get(named, "")


def tags():
    out = git("for-each-ref", "--format=%(refname:short)" + UNIT + "%(objectname)"
              + UNIT + "%(creatordate:iso-strict-local)", "refs/tags")
    listed = []
    for line in lines(out):
        name, sha, date = line.split(UNIT)
        listed.append({"name": name, "sha": sha, "date": date})
    return listed


def span():
    """Returns: the first commit of the root and the newest commit of all up to now."""
    newest = git("log", "--all", "-1", "--before=now", *DATED, "--format=%cd").strip()
    # --reverse would walk the whole graph before printing; sorting the roots is
    # the same answer for a fraction of the work.
    oldest = min(
        lines(git("log", "--branches", "--tags", "--max-parents=0", *DATED, "--format=%cd")),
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
    return {"root": ROOT, "default": default_branch(), "repos": repos, "tags": tags(), "span": span()}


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
    args = ["log", *DATED, f"--format=%H{UNIT}%P{UNIT}%cd{UNIT}%s", f"--max-count={limit}"]
    if since:
        args.append(f"--since={since}")
    if until:
        args.append(f"--until={until}")
    args += ["--end-of-options", ref]
    written = bytearray()
    with closing(streamed(args)) as pieces:
        for piece in pieces:
            written += piece
            if len(written) > LOG_BYTES:
                raise Failed("the commits of this ref are too large to list, ask for fewer")
    walked = []
    for line in lines(written.decode(errors="replace")):
        sha, parents, date, message = line.split(UNIT, 3)
        walked.append({
            "sha": sha,
            "parents": parents.split() if parents else [],
            "date": date,
            "message": message,
        })
    return walked


def checkout(at, ref):
    with turn(SEATS["/checkout"]):
        found = own_commit_of(ref)
        if at:
            found = git("rev-list", "-1", f"--before={at}", "--end-of-options", found).strip()
        if not found:
            raise Failed(f"{ref} has no commit before {at}")
        date = git("log", "-1", *DATED, "--format=%cd", found).strip()
    where = os.path.join(TREES, found)
    if not renewed(where):
        with turn(tree_lock(found)):
            if not renewed(where):
                with turn(TREE_SEATS):
                    write(found, where)
    return {"sha": found, "date": date, "path": f"/at/{found}/"}


def fetch_contents(sha):
    """Args:
        sha: the commit whose files are read next; those the mirror lacks come in one fetch, where git grep may start one per file.
    """
    listed = git("rev-list", "--objects", "--missing=print", "--no-object-names", f"{sha}^{{tree}}")
    if "?" in listed:
        list(streamed(["diff-tree", "--shortstat", NO_FILES, sha]))


def renewed(tree):
    """Returns: whether the tree is there; if so, a visitor has asked for it just now."""
    with suppress(FileNotFoundError):
        os.utime(tree)
        return True
    return False


def tree_lock(sha):
    """Returns: the lock of the tree of that commit, the same one for all who hold it or wait for it."""
    with NAMING:
        return TREE_LOCKS.setdefault(sha, threading.Lock())


def write(sha, where):
    """Args:
        sha: the commit whose SERVED folders are written.
        where: the folder that only ever holds the finished tree.
    """
    os.makedirs(TREES, exist_ok=True)
    outgoing = tempfile.TemporaryDirectory(prefix=OUTGOING, dir=TREES, ignore_cleanup_errors=True)
    with outgoing as gone, turn(WRITING):
        if os.path.isdir(where):
            return
        if make_room(gone) >= MOST and sha != commit_of(HEAD):
            raise Busy("too many revisions are being read at once, try again later")
        incoming = tempfile.TemporaryDirectory(prefix=INCOMING, dir=TREES, ignore_cleanup_errors=True)
    with incoming as held:
        unfinished = os.path.join(held, sha)
        os.mkdir(unfinished)
        for folder in lines(git("ls-tree", "-d", "--name-only", sha, "--", *SERVED)):
            git("--work-tree", unfinished, "read-tree", f"--prefix={folder}/", "-u", f"{sha}:{folder}",
                GIT_INDEX_FILE=os.path.join(held, "index"))
        os.utime(unfinished)
        WRITTEN[sha] = time.monotonic()
        os.rename(unfinished, where)


def asked_for(tree):
    """Returns: when a visitor asked for the tree last; one that has just left counts as new."""
    with suppress(FileNotFoundError):
        return os.path.getmtime(tree)
    return float("inf")


def moved(tree, gone, idle):
    """Returns: whether the tree is in gone; one asked for after idle, until the last moment, is not."""
    if asked_for(tree) > idle:
        return False
    aside = os.path.join(gone, os.path.basename(tree))
    os.rename(tree, aside)
    if asked_for(aside) <= idle:
        return True
    os.rename(aside, tree)
    return False


def displaced(trees, gone):
    """Args:
        trees: the trees that stay although they take every place.
        gone: the folder in TREES that takes those written longest ago.

    Returns: how many were taken; HEAD's, one written within GRACE and one still being written stay.
    """
    settled, stay = time.monotonic() - GRACE, (commit_of(HEAD), INCOMING)
    written = {tree: WRITTEN.get(os.path.basename(tree), float("-inf")) for tree in trees
               if not os.path.basename(tree).startswith(stay)}
    oldest = sorted((tree for tree in written if written[tree] <= settled),
                    key=written.__getitem__)[:len(trees) - MOST + 1]
    for tree in oldest:
        os.rename(tree, os.path.join(gone, os.path.basename(tree)))
    return len(oldest)


def make_room(gone):
    """Args:
        gone: the folder in TREES that takes the trees that have to leave.

    Returns: how many trees stay; what another clean-up took is none of them.
    """
    others = [os.path.join(TREES, name) for name in os.listdir(TREES) if name != os.path.basename(gone)]
    taken = [tree for tree in others if os.path.basename(tree).startswith(OUTGOING)]
    trees = sorted(set(others) - set(taken), key=asked_for, reverse=True)
    idle = time.time() - IDLE
    for left in taken:
        moved(left, gone, idle)
    staying = trees[:KEEP - 1] + [tree for tree in trees[KEEP - 1:] if not moved(tree, gone, idle)]
    return len(staying) - (displaced(staying, gone) if len(staying) >= MOST else 0)


def held():
    """Returns: the KiB the objects and refs of the mirror take, those of a broken off fetch included."""
    counted = dict(line.split(": ", 1) for line in lines(git("count-objects", "-v")))
    refs = lines(git("for-each-ref", "--format=%(refname)"))
    folders = {name[:cut.start()] for name in refs for cut in re.finditer("/", name)}
    return (sum(int(counted[key]) for key in ("size", "size-pack", "size-garbage"))
            + (len(refs) + len(folders)) * REF_KIB)


def remove_broken_off_packs():
    packs = os.path.join(MIRROR, "objects", "pack")
    for left in (os.path.join(packs, name) for name in os.listdir(packs) if name.startswith("tmp_")):
        with suppress(FileNotFoundError):
            if os.path.getmtime(left) < time.time() - LONGEST:
                os.remove(left)


def follow_default_branch():
    for line in lines(git("ls-remote", "--symref", "origin", HEAD, check=False)):
        if line.startswith("ref: "):
            branch = line.split()[1]
            if git("show-ref", "--verify", branch, check=False):
                git("symbolic-ref", HEAD, branch)


def counted_growth():
    """Returns: the file that shares GROWN between the first fetch and the server."""
    return os.path.join(HOME, "grown.json")


def read_growth():
    with suppress(FileNotFoundError), open(counted_growth(), encoding="utf-8") as kept:
        for name, added in json.load(kept).items():
            GROWN[name] = max(GROWN[name], added)


def write_growth():
    unfinished = f"{counted_growth()}.new"
    with open(unfinished, "w", encoding="utf-8") as out:
        json.dump(GROWN, out)
    os.replace(unfinished, counted_growth())


def fetch_forks():
    read_growth()
    ends = time.monotonic() + REFRESH
    forks = [name for name in remotes() if name != "origin" and GROWN[name] <= FORK_KIB]
    for name in sorted(forks, key=TRIED.__getitem__):
        before = held()
        if before > MIRROR_KIB:
            raise Failed(f"the mirror holds more than {MIRROR_KIB} KiB, no fork is fetched; "
                         f"remove {MIRROR} and restart to clone it anew")
        TRIED[name] = time.monotonic()
        try:
            list(streamed(["fetch", "--prune", "--no-tags", "--no-auto-maintenance", name], FORK_SECONDS))
        except Failed as error:
            print(f"mig-git: fetching {name} failed, a later round tries again: {error}", file=sys.stderr)
        GROWN[name] += max(0, held() - before)
        write_growth()
        if time.monotonic() > ends:
            break


def fetch():
    """Raises:
        Failed: when the root could not be fetched, once the forks had their turn.
    """
    with open(os.path.join(HOME, "fetch.lock"), "w", encoding="utf-8") as alone:
        fcntl.flock(alone, fcntl.LOCK_EX)
        remove_broken_off_packs()
        try:
            git("fetch", "--prune", "origin", "+refs/heads/*:refs/heads/*")
            follow_default_branch()
        except (Failed, subprocess.TimeoutExpired) as error:
            print(f"mig-git: fetching the root failed, the forks still have their turn: {error}", file=sys.stderr)
            raise
        finally:
            fetch_forks()


def refetch(seconds, rounds=None):
    """Args:
        seconds: the pause before each fetch.
        rounds: how many fetches before returning; None never returns.
    Returns: whether the last fetch worked.
    """
    worked = False
    while rounds is None or rounds > 0:
        time.sleep(seconds)
        try:
            fetch()
            worked = True
        except (Failed, subprocess.TimeoutExpired, OSError, RuntimeError) as error:
            print(f"mig-git: refetch failed: {error}", file=sys.stderr)
            worked = False
        if rounds is not None:
            rounds -= 1
    return worked


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        asked = urlparse(self.path)
        route = "/catalog" if asked.path == "/catalog/" else asked.path
        query = {key: value[0] for key, value in parse_qs(asked.query).items()}
        if route not in (*SEATS, "/updates") or (route == "/artifact" and not query.get("id", "").isdigit()):
            return self._answer(404, {"error": f"no route {asked.path}"})
        if not PLACES[route].acquire(blocking=False):
            return self._answer(503, {"error": CROWDED})
        try:
            VISITOR.connection = self.connection
            return self._answer(*self._outcome(route, query))
        finally:
            PLACES[route].release()

    def _outcome(self, route, query):
        try:
            return 200, self._read(route, query)
        except (Busy, artifacts.Busy) as error:
            return 503, {"error": str(error)}
        except (Failed, artifacts.Failed) as error:
            return 502, {"error": str(error)}
        except Exception as error:  # noqa: BLE001
            print(f"mig-git: {route} failed: {type(error).__name__}", file=sys.stderr)
            return 500, {"error": "the server could not answer this"}

    def _read(self, route, query):
        ref = query.get("ref", HEAD)
        if route == "/checkout":
            return checkout(query.get("at", ""), ref)
        if route == "/updates":
            return updates.cached(HOME, lambda: services(HEAD), turn, fresh=query.get("fresh") == "true")
        if route == "/artifact":
            repo = mirrored(query.get("repo", ROOT))
            with turn(artifacts.lock(query["id"])):
                return artifacts.fetch(repo, query["id"], os.environ.get("MIG_GITHUB_TOKEN", ""), UNPACKED,
                                       lambda: turn(SEATS[route]))
        with turn(SEATS[route]):
            if route == "/catalog":
                return catalog()
            if route == "/todos":
                found = own_commit_of(ref)
                fetch_contents(found)
                return todos.collect(streamed, found)
            return log(
                commit_of(ref),
                query.get("since", ""),
                query.get("until", ""),
                max(1, min(int(query.get("limit", "20000")), 50000)),
            )

    def _answer(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main():
    if sys.argv[1:] == ["forks"]:
        try:
            print("\n".join(artifacts.forks(ROOT, os.environ.get("MIG_GITHUB_TOKEN", ""))))
        except updates.BROKEN as error:
            print(f"mig-git: listing the forks failed: {type(error).__name__}", file=sys.stderr)
            return 1
        return 0
    if not os.path.isdir(MIRROR):
        print(f"mig-git: no mirror at {MIRROR}", file=sys.stderr)
        return 1
    if sys.argv[1:] == ["fetch"]:
        return 0 if refetch(0, rounds=1) else 1
    threading.Thread(target=refetch, args=(REFRESH,), daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
