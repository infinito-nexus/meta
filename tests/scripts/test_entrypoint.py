import os
import pathlib
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "docker_entrypoint" / "20-mig-git.sh"


def fake(bin_dir, name, body):
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def start(tmp_path, git, python3):
    """Args:
        tmp_path: where the home, the fakes and the written configuration go.
        git: the shell body standing in for git.
        python3: the shell body standing in for the git service.

    Returns: (home, configuration) once the entrypoint has returned.
    """
    home = tmp_path / "mig"
    conf = tmp_path / "mig-git.conf"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake(bin_dir, "git", git)
    fake(bin_dir, "python3", python3)
    script = tmp_path / "entrypoint.sh"
    script.write_text(
        SCRIPT.read_text(encoding="utf-8").replace("/etc/nginx/mig-git.conf", str(conf)),
        encoding="utf-8",
    )
    subprocess.run(
        ["sh", str(script)],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "MIG_GIT_ROOT": "owner/name",
             "MIG_GIT_HOME": str(home), "MIG_GIT_FORKS": "off", "MIG_GIT_PORT": "8399"},
        check=True,
    )
    return home, conf


def test_the_git_service_starts_only_once_a_fresh_clone_is_in_place(tmp_path):
    marker = tmp_path / "started"
    start(
        tmp_path,
        'case "$1" in clone) sleep 1 ;; esac',
        f'[ -d "{tmp_path}/mig/mirror.git" ] && echo up > "{marker}" || echo down > "{marker}"',
    )
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.1)

    assert marker.read_text(encoding="utf-8").strip() == "up"


@pytest.fixture
def worktrees(tmp_path):
    home, conf = start(tmp_path, ":", ":")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    whole = tmp_path / "nginx.conf"
    temporary = " ".join(
        f"{kind}_temp_path {tmp_path}/{kind};" for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    whole.write_text(
        f"daemon off; pid {tmp_path}/nginx.pid; error_log stderr; events {{}}\n"
        f"http {{ access_log off; {temporary} server {{ listen 127.0.0.1:{port};\ninclude {conf};\n}} }}\n",
        encoding="utf-8",
    )
    running = subprocess.Popen(["nginx", "-p", str(tmp_path), "-c", str(whole)])

    def ask(path):
        deadline = time.monotonic() + 10
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as answered:
                    return answered.status, answered.headers, answered.read().decode()
            except urllib.error.HTTPError as error:
                return error.code, error.headers, ""
            except urllib.error.URLError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    yield home / "worktrees", ask
    running.terminate()
    running.wait(timeout=10)


@pytest.mark.skipif(shutil.which("nginx") is None and "CI" not in os.environ, reason="needs the nginx binary")
def test_a_worktree_is_served_without_its_links_and_without_scripts(tmp_path, worktrees):
    trees, ask = worktrees
    (tmp_path / "private").write_text("outside", encoding="utf-8")
    tree = trees / "abc"
    tree.mkdir()
    (tree / "page.html").write_text("<p>inside</p>", encoding="utf-8")
    (tree / "file").symlink_to(tmp_path / "private")
    (tree / "folder").symlink_to(tmp_path)

    status, headers, body = ask("/at/abc/page.html")
    assert (status, body) == (200, "<p>inside</p>")
    assert headers["Content-Security-Policy"] == "sandbox"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert ask("/at/abc/")[0] == 200
    assert ask("/at/abc/file")[0] == 403
    assert ask("/at/abc/folder/")[0] == 404
    assert ask("/at/abc/folder/private")[0] == 404
