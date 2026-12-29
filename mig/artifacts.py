"""Downloads a workflow run's Playwright artifact once and says what it holds.

GitHub hands the zip only to a token, even for a public repository, and only
as a redirect to blob storage a browser may not read. So the server fetches it,
unpacks it under <home>/<id>/ for nginx to serve, and answers with the JUnit
results of every report inside.
"""

import grp
import io
import json
import os
import re
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile
from functools import partial
from weakref import WeakValueDictionary
from xml.parsers import expat

API = "https://api.github.com"
PREFIX = "playwright-"
LIMIT = int(os.environ.get("MIG_ARTIFACT_LIMIT") or 2 * 1024 * 1024 * 1024)
# An artifact never changes once uploaded, so it stays until the disk budget
# runs out rather than until a count does: one deploy run alone uploads dozens.
BUDGET = int(os.environ.get("MIG_ARTIFACT_BUDGET") or 8 * 1024 * 1024 * 1024)
RESULTS_LIMIT = 4 * 1024 * 1024
ENTRIES_LIMIT = 20_000
XML_DEPTH_LIMIT = 100
LISTING_LIMIT = 8 * 1024 * 1024
PATHS_LIMIT = 200_000
FOLDER_DEPTH_LIMIT = 50
ANSWER_LIMIT = 8 * 1024 * 1024
DISK_BLOCK = 4096
GITHUB_PACKINGS = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
PIECE = 1 << 16
RESULTS = "results.json"
JUNIT = "playwright-junit.xml"
VIDEOS = "test-results"
PAGES = "playwright-report"
GROUP = os.environ.get("MIG_ARTIFACT_GROUP")
DIRECTORY = 0o710
FILE = 0o640
ATTACHMENT = re.compile(r"\[\[ATTACHMENT\|([^\[\]]{1,4096})\]\]")
GUARD = threading.Lock()
PRUNING = threading.Lock()
RESERVED = {}
LOCKS = WeakValueDictionary()
# The report reads localStorage, which throws in the sandbox nginx serves it
# in and leaves a blank page; an in-memory stand-in lets it run without ever
# getting the page's origin, and so without the visitor's token.
SHIM = (
    '<script id="mig-storage-shim">(function () {'
    'function memory() { var data = {}; return {'
    'getItem: function (key) { return Object.prototype.hasOwnProperty.call(data, key) ? data[key] : null; },'
    'setItem: function (key, value) { data[key] = String(value); },'
    'removeItem: function (key) { delete data[key]; },'
    'clear: function () { data = {}; },'
    'key: function (index) { return Object.keys(data)[index] || null; },'
    'get length() { return Object.keys(data).length; } }; }'
    '["localStorage", "sessionStorage"].forEach(function (name) {'
    'try { window[name].length; } catch (error) {'
    'Object.defineProperty(window, name, { value: memory(), configurable: true }); } });'
    '})();</script>'
)


def lock(artifact_id):
    """Returns: the lock of that artifact, the same one for all who hold it or wait for it."""
    with GUARD:
        return LOCKS.setdefault(str(int(artifact_id)), threading.Lock())


class Failed(Exception):
    pass


class Busy(Failed):
    pass


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def _open(url, token="", follow=True, timeout=120):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "meta-infinite-graph"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener() if follow else urllib.request.build_opener(_Stay)
    return opener.open(urllib.request.Request(url, headers=headers), timeout=timeout)


def _meta(root, artifact_id, token):
    try:
        with _open(f"{API}/repos/{root}/actions/artifacts/{artifact_id}", token) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        raise Failed(f"GitHub {error.code} for artifact {artifact_id}") from error


def forks(root, token):
    """Args:
        root: owner/name of the repository whose forks are asked for.
        token: the server's GitHub token, or "" for none.
    Returns: owner/name of its 100 oldest forks.
    """
    with _open(f"{API}/repos/{root}/forks?per_page=100&sort=oldest", token, timeout=30) as answer:
        return [fork["full_name"] for fork in json.load(answer)]


def _download(root, artifact_id, token, into, reserve):
    """Args:
        reserve: called with the bytes the zip takes, before that many are written.
    """
    try:
        _open(f"{API}/repos/{root}/actions/artifacts/{artifact_id}/zip", token, follow=False)
        raise Failed("GitHub answered the artifact zip without a redirect")
    except urllib.error.HTTPError as error:
        if error.code not in (301, 302, 303, 307, 308):
            raise Failed(f"GitHub {error.code} for the zip of artifact {artifact_id}") from error
        location = error.headers["Location"]
    # The signed blob URL refuses a request that also carries the bearer token.
    written = 0
    with _open(location, timeout=300) as answer:
        while chunk := answer.read(1 << 20):
            written += len(chunk)
            if written > LIMIT:
                raise Failed(f"artifact {artifact_id} is larger than {LIMIT} bytes")
            reserve(written)
            into.write(chunk)


def _inside(base, candidate):
    base, candidate = os.path.realpath(base), os.path.realpath(candidate)
    return os.path.commonpath([base, candidate]) == base


class _Cases:
    """Args:
        count: called for each test and each attachment.
        attached: called with each recorded attachment path, returns it relative
            to the artifact's root, or None when no such file is inside.
    """

    def __init__(self, count, attached):
        self.tests, self._count, self._attached = [], count, attached
        self._path, self._case, self._text = [], None, io.StringIO()

    def doctype(self, *_):
        raise Failed("the results of this artifact declare a document type")

    def start(self, tag, attributes):
        self._path.append(tag)
        if len(self._path) > XML_DEPTH_LIMIT:
            raise Failed("the results of this artifact are nested too deeply")
        self._text = io.StringIO()
        if tag == "testcase":
            self._count()
            self._case = {"name": attributes.get("name", ""), "time": float(attributes.get("time") or 0),
                          "attachments": {}}
        elif self._outcome(tag):
            self._case.setdefault(tag, attributes.get("message", ""))

    def _outcome(self, tag):
        return self._case is not None and self._path[-2:-1] == ["testcase"] and tag in ("failure", "error", "skipped")

    def data(self, text):
        self._text.write(text)

    def end(self, tag):
        text, self._text = self._text, io.StringIO()
        if self._outcome(tag):
            self._case[tag] = self._case[tag] or text.getvalue()
        self._path.pop()
        if self._case is None:
            return
        if tag == "testcase":
            self._close()
        elif tag == "system-out":
            for match in ATTACHMENT.finditer(text.getvalue()):
                self._count()
                if path := self._attached(match[1].strip()):
                    self._case["attachments"][path] = None

    def _close(self):
        case, self._case = self._case, None
        message = case["failure"] if "failure" in case else case.get("error")
        self.tests.append({
            "name": case["name"],
            "status": "failed" if message is not None else "skipped" if "skipped" in case else "passed",
            "time": case["time"],
            "message": (message or "").strip()[:500],
            "attachments": list(case["attachments"]),
        })


class _Results:
    """Args:
        base: the artifact's root, which every returned path is relative to.
    """

    def __init__(self, base):
        self._base, self._bytes, self._entries = base, 0, 0

    def read(self, folder):
        """Args:
            folder: a folder of the unpacked artifact that holds a playwright-junit.xml.
        Returns: [{name, status, time, message, attachments}], one per test case.
        """
        cases = _Cases(self.count, lambda raw: self._attached(folder, raw))
        parser = expat.ParserCreate()
        parser.StartDoctypeDeclHandler = cases.doctype
        parser.StartElementHandler, parser.EndElementHandler = cases.start, cases.end
        parser.CharacterDataHandler = cases.data
        with open(os.path.join(folder, JUNIT), "rb") as results:
            while piece := results.read(PIECE):
                self._bytes += len(piece)
                if self._bytes > RESULTS_LIMIT:
                    raise Failed(f"the results of this artifact are larger than {RESULTS_LIMIT} bytes")
                parser.Parse(piece)
        parser.Parse(b"", True)
        return cases.tests

    def count(self):
        self._entries += 1
        if self._entries > ENTRIES_LIMIT:
            raise Failed(f"this artifact holds more than {ENTRIES_LIMIT} reports, videos, tests and attachments")

    def _attached(self, folder, raw):
        relative = raw.split("/reports/", 1)[-1].lstrip("/")
        candidate = os.path.normpath(os.path.join(folder, relative))
        if _inside(self._base, candidate) and os.path.isfile(candidate):
            return os.path.relpath(candidate, self._base)
        return None


def reports(base):
    """Returns: one entry per report, from its path
    <distro>/<apps>/<application_id>/variant-<n>/<sync|async>/.
    """
    found, results = [], _Results(base)
    for folder, below, files in os.walk(base):
        if JUNIT not in files:
            continue
        below[:] = sorted(set(below) - {VIDEOS, PAGES})
        results.count()
        relative = os.path.relpath(folder, base)
        parts = relative.split(os.sep)
        variant = parts[-2] if len(parts) >= 2 else ""
        html = os.path.join(relative, PAGES, "index.html")
        videos = []
        for where, _, names in os.walk(os.path.join(folder, VIDEOS)):
            for name in names:
                if name.endswith(".webm"):
                    results.count()
                    videos.append(os.path.relpath(os.path.join(where, name), base))
        found.append({
            "app": parts[-3] if len(parts) >= 3 else "",
            "variant": int(variant[8:]) if re.fullmatch(r"variant-\d+", variant) else None,
            "phase": parts[-1],
            "report": html if os.path.isfile(os.path.join(base, html)) else None,
            "videos": sorted(videos),
            "tests": results.read(folder),
        })
    return sorted(found, key=lambda one: (one["app"], one["variant"] or 0, one["phase"]))


def _shim(where, results):
    shim = SHIM.encode()
    for report in results["reports"]:
        if not report["report"]:
            continue
        path = os.path.join(where, report["report"])
        with open(path, "rb") as page:
            first = page.read(PIECE)
            if b'id="mig-storage-shim"' in first:
                continue
            head = first.find(b"<head>", 0, PIECE - len(shim))
            at = head + 6 if head >= 0 else 0
            written, name = tempfile.mkstemp(dir=os.path.dirname(path))
            try:
                with open(written, "wb") as shimmed:
                    shimmed.write(first[:at] + shim + first[at:])
                    shutil.copyfileobj(page, shimmed)
                _grant(name, FILE)
                os.replace(name, path)
            except BaseException:
                os.unlink(name)
                raise


def _listed(archive):
    end = zipfile._EndRecData(archive)
    if end and end[zipfile._ECD_SIZE] > LISTING_LIMIT:
        raise Failed(f"the zip of this artifact lists its files in more than {LISTING_LIMIT} bytes")


def _grant(path, mode):
    """Args:
        path: the entry to open to the serving group.
        mode: DIRECTORY or FILE.
    """
    os.chmod(path, mode)
    if GROUP:
        try:
            os.chown(path, -1, grp.getgrnam(GROUP).gr_gid)
        except (KeyError, PermissionError):
            raise Failed(f"MIG_ARTIFACT_GROUP names no group of this service: {GROUP}") from None


def _readable(root):
    """Opens the unpacked tree to nginx, whose worker is not the user that wrote
    it: mkdtemp() makes the root 0700, and a zip may carry modes of its own."""
    _grant(root, DIRECTORY)
    for folder, folders, files in os.walk(root):
        for name in folders:
            _grant(os.path.join(folder, name), DIRECTORY)
        for name in files:
            _grant(os.path.join(folder, name), FILE)


def _bytes(folder):
    try:
        with open(os.path.join(folder, RESULTS), encoding="utf-8") as cached:
            return json.load(cached).get("bytes", 0)
    except (OSError, ValueError):
        return 0


def _moved_aside(folder, gone, read):
    """Args:
        folder: the artifact to take away; one that is being read stays.
        gone: the folder that takes it.
        read: when it was read last; one read since then stays.
    """
    own = lock(os.path.basename(folder))
    if own.acquire(blocking=False):
        try:
            if os.path.getmtime(folder) == read:
                os.rename(folder, os.path.join(gone, os.path.basename(folder)))
        finally:
            own.release()


def prune(home):
    """Args:
        home: where unpacked artifacts are kept; the least recently read ones leave
            until the rest fit BUDGET beside what is reserved, the newest one only
            while another one is being fetched.
    """
    with tempfile.TemporaryDirectory(dir=home, prefix=".gone-", ignore_cleanup_errors=True) as gone, PRUNING:
        kept = sorted(
            ((os.path.getmtime(folder), folder) for folder in
             (os.path.join(home, name) for name in os.listdir(home) if name.isdigit())),
            reverse=True,
        )
        with GUARD:
            total = reserved = sum(RESERVED.values())
        for index, (read, folder) in enumerate(kept):
            total += _bytes(folder)
            if (index or reserved) and total > BUDGET:
                _moved_aside(folder, gone, read)


def _reserve(home, artifact_id, size):
    """Args:
        home: where unpacked artifacts are kept; older ones leave to make room.
        artifact_id: the artifact being fetched.
        size: the bytes it takes on the disk from now on, its zip included.
    Raises:
        Busy: when the others being fetched leave no such room in BUDGET.
    """
    with GUARD:
        own = RESERVED.get(artifact_id, 0)
        if size <= own:
            return
        others = sum(RESERVED.values()) - own
        if others and others + size > BUDGET:
            raise Busy("too many artifacts are being unpacked at once, try again later")
        RESERVED[artifact_id] = size
    prune(home)


def _cached(where):
    os.utime(where)
    _grant(where, DIRECTORY)
    with open(os.path.join(where, RESULTS), encoding="utf-8") as cached:
        results = json.load(cached)
    _shim(where, results)
    return results


def _announced(root, artifact_id, token):
    """Returns: the name and the size in bytes GitHub states for the artifact."""
    if not token:
        raise Failed("downloading an artifact needs MIG_GITHUB_TOKEN on the server")
    meta = _meta(root, artifact_id, token)
    name = meta.get("name", "")
    if not name.startswith(PREFIX):
        raise Failed(f"{name or artifact_id} is not a Playwright artifact")
    if meta.get("expired"):
        raise Failed(f"GitHub has expired {name}")
    size = meta.get("size_in_bytes", 0)
    if size > LIMIT:
        raise Failed(f"{name} is larger than {LIMIT} bytes")
    return name, size


def _unpack(archive, name, into, reserve):
    """Args:
        reserve: called with the bytes the zip and all that comes out of it take,
            the copy _shim makes of a page included.
    Returns: the bytes the unpacked files and folders take on the disk, and
        those of the copy.
    """
    _listed(archive)
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        unpacked = sum(entry.file_size for entry in entries)
        folders = [entry.filename.count("/") for entry in entries]
        paths = sum(folders) + len(entries)
        for refused, why in (
            (unpacked > 4 * LIMIT, f"unpacks to more than {4 * LIMIT} bytes"),
            (paths > PATHS_LIMIT, f"unpacks to more than {PATHS_LIMIT} files and folders"),
            (max(folders, default=0) > FOLDER_DEPTH_LIMIT,
             f"holds more than {FOLDER_DEPTH_LIMIT} folders inside each other"),
            (any(entry.compress_type not in GITHUB_PACKINGS for entry in entries),
             "is packed in a way GitHub does not use"),
        ):
            if refused:
                raise Failed(f"{name} {why}")
        taken = unpacked + paths * DISK_BLOCK
        copied = max((entry.file_size for entry in entries), default=0)
        reserve(archive.seek(0, os.SEEK_END) + taken + copied)
        bundle.extractall(into)
    return taken, copied


def _store(results, folder, reserve):
    """Args:
        reserve: called with the bytes the artifact takes with its results, before they are written.
    """
    answer = json.dumps(results)
    if len(answer) > ANSWER_LIMIT:
        raise Failed(f"the results of {results['name']} make an answer of more than {ANSWER_LIMIT} bytes")
    results["bytes"] += len(answer) + len(results["reports"]) * len(SHIM) + DISK_BLOCK
    reserve(results["bytes"])
    with open(os.path.join(folder, RESULTS), "w", encoding="utf-8") as out:
        out.write(json.dumps(results))
    _shim(folder, results)
    _readable(folder)


def _fetched(root, artifact_id, token, home, where):
    name, size = _announced(root, artifact_id, token)
    os.makedirs(home, exist_ok=True)
    reserve = partial(_reserve, home, artifact_id)
    reserve(size)
    staging = tempfile.mkdtemp(dir=home, prefix=".staging-")
    try:
        with tempfile.TemporaryFile() as archive:
            _download(root, artifact_id, token, archive, reserve)
            taken, copied = _unpack(archive, name, staging, reserve)
        results = {"id": int(artifact_id), "name": name, "bytes": taken, "reports": reports(staging)}
        _store(results, staging, lambda size: reserve(size + copied))
        shutil.rmtree(where, ignore_errors=True)
        os.replace(staging, where)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return results


def fetch(root, artifact_id, token, home, seat):
    """Args:
        root: owner/name the artifact must belong to.
        artifact_id: the artifact's numeric id; the caller holds its lock.
        token: the server's GitHub token; the zip is refused without one.
        home: where unpacked artifacts are kept, one folder per id.
        seat: what a download and its reading enter first, so only so many run at once.
    Returns: {id, name, reports}, from the cache when it was fetched before.
    """
    where = os.path.join(home, str(int(artifact_id)))
    if os.path.isfile(os.path.join(where, RESULTS)):
        return _cached(where)
    with seat():
        try:
            results = _fetched(root, artifact_id, token, home, where)
        finally:
            with GUARD:
                RESERVED.pop(artifact_id, None)
    prune(home)
    return results
