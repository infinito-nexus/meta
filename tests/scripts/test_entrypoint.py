import http.server
import os
import pathlib
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "docker_entrypoint" / "20-mig-git.sh"
LISTEN_SCRIPT = SCRIPT.with_name("05-mig-listen.sh")
SERVE = ROOT / "mig" / "serve.sh"


def fake(bin_dir, name, body):
    path = bin_dir / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def start(tmp_path, git, python3, **settings):
    """Args:
        tmp_path: where the home, the fakes and the written configuration go.
        git: the shell body standing in for git.
        python3: the shell body standing in for the git service.
        settings: variables that differ from those of the image.

    Returns: (home, configuration) once the entrypoint has returned.
    """
    home = tmp_path / "mig"
    conf = tmp_path / "mig-git.conf"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake(bin_dir, "git", git)
    fake(bin_dir, "python3", python3)
    fake(bin_dir, "id", 'case "$2" in mig) echo nginx reports ;; nginx) echo nginx web ;; esac')
    fake(bin_dir, "chown", f'echo "$*" >> "{tmp_path}/owned"')
    fake(bin_dir, "su", f'grep -qx -- "-hR $3 {home}" "{tmp_path}/owned" && RUNS_AS="$3" exec "$2" "$4" "$5"')
    script = tmp_path / "entrypoint.sh"
    script.write_text(
        SCRIPT.read_text(encoding="utf-8").replace("/etc/nginx/mig-git.conf", str(conf))
        .replace("/usr/local/lib/mig/serve.sh", str(SERVE)),
        encoding="utf-8",
    )
    subprocess.run(
        ["sh", str(script)],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "MIG_GIT_ROOT": "owner/name",
             "MIG_GIT_HOME": str(home), "MIG_GIT_FORKS": "off", "MIG_GIT_PORT": "8399",
             "MIG_ARTIFACT_GROUP": "nginx", **settings},
        check=True,
    )
    return home, conf


def test_the_git_service_starts_as_its_own_user_once_a_fresh_clone_is_in_place(tmp_path):
    marker = tmp_path / "started"
    cloned_as = tmp_path / "cloned"
    grown = tmp_path / "mig" / "grown.json"
    grown.parent.mkdir()
    grown.write_text('{"f1": 9999999}', encoding="utf-8")
    start(
        tmp_path,
        f'case "$1" in clone) sleep 1; echo "$RUNS_AS" > "{cloned_as}" ;; esac',
        f'[ "$2" = fetch ] && exit; '
        f'[ -d "{tmp_path}/mig/mirror.git" ] && echo "up as $RUNS_AS" > "{marker}" || echo down > "{marker}"',
    )
    deadline = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < deadline:
        time.sleep(0.1)

    assert marker.read_text(encoding="utf-8").strip() == "up as mig"
    assert cloned_as.read_text(encoding="utf-8").strip() == "mig"
    assert not grown.exists(), "a restart gives a fork that grew too much another chance"


@pytest.mark.parametrize(("group", "outsider"), [
    ("staff", "mig"), ("web", "mig"), ("reports", "nginx"), ("ngin", "mig"), ("nginx web", "mig")])
def test_a_serving_group_without_the_service_or_nginx_stops_the_start(tmp_path, capfd, group, outsider):
    with pytest.raises(subprocess.CalledProcessError):
        start(tmp_path, ":", ":", MIG_ARTIFACT_GROUP=group)
    assert f"MIG_ARTIFACT_GROUP is {group}, but the user {outsider} is not in it" in capfd.readouterr().err
    assert not (tmp_path / "mig-git.conf").exists()
    assert not (tmp_path / "mig").exists()


@pytest.mark.parametrize("has_ipv6, expected", [(True, "listen [::]:80 default_server;\n"), (False, "")])
def test_a_restart_listens_on_ipv6_only_where_the_kernel_offers_it(tmp_path, has_ipv6, expected):
    listen = tmp_path / "mig-listen.conf"
    listen.write_text("listen [::]:80 default_server;\n", encoding="utf-8")
    if_inet6 = tmp_path / "if_inet6"
    if has_ipv6:
        if_inet6.touch()
    script = tmp_path / "listen.sh"
    script.write_text(
        LISTEN_SCRIPT.read_text(encoding="utf-8")
        .replace("/etc/nginx/mig-listen.conf", str(listen))
        .replace("/proc/net/if_inet6", str(if_inet6)),
        encoding="utf-8",
    )

    subprocess.run(["sh", str(script)], check=True)

    assert listen.read_text(encoding="utf-8") == expected


@pytest.fixture
def serve(tmp_path):
    """Returns: serve(server) -> ask(path, **request), which answers from an nginx around that server block."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    whole = tmp_path / "nginx.conf"
    temporary = " ".join(
        f"{kind}_temp_path {tmp_path}/{kind};" for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi")
    )
    started = []

    def ask(path, **request):
        deadline = time.monotonic() + 10
        asked = urllib.request.Request(f"http://127.0.0.1:{port}{path}", **request)
        while True:
            try:
                with urllib.request.urlopen(asked, timeout=5) as answered:
                    return answered.status, answered.headers, answered.read().decode()
            except urllib.error.HTTPError as error:
                return error.code, error.headers, ""
            except urllib.error.URLError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    def run(server):
        whole.write_text(
            f"daemon off; pid {tmp_path}/nginx.pid; error_log stderr; events {{}}\n"
            f"http {{ access_log off; {temporary} server {{ listen 127.0.0.1:{port};\n{server}\n}} }}\n",
            encoding="utf-8",
        )
        started.append(subprocess.Popen(["nginx", "-p", str(tmp_path), "-c", str(whole)]))
        return ask

    yield run
    for running in started:
        running.terminate()
        running.wait(timeout=10)


@pytest.fixture
def worktrees(tmp_path, serve):
    left = tmp_path / "mig" / "worktrees" / ("a" * 40)
    left.mkdir(parents=True)
    home, conf = start(tmp_path, ":", ":")
    assert not left.exists(), "a tree of an earlier start may be unfinished"
    return home / "worktrees", serve(f"include {conf};")


needs_nginx = pytest.mark.skipif(
    shutil.which("nginx") is None and "CI" not in os.environ, reason="needs the nginx binary")


@needs_nginx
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


@needs_nginx
def test_the_git_service_only_ever_sees_a_get_without_a_body(tmp_path, serve):
    seen = []

    class Service(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers["Content-Length"], self.headers["Transfer-Encoding"]))
            self.send_response(200)
            self.end_headers()

    service = http.server.HTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=service.serve_forever, daemon=True).start()
    _, conf = start(tmp_path, ":", ":")
    conf.write_text(conf.read_text(encoding="utf-8").replace("127.0.0.1:8399", f"127.0.0.1:{service.server_port}"),
                    encoding="utf-8")
    ask = serve(f"include {conf};")
    assert ask("/git/log", method="GET", data=b"GET /todos HTTP/1.1\r\n\r\n")[0] == 200
    assert seen == [("/log", None, None)]
    assert ask("/git/log", method="POST", data=b"x")[0] == 403
    assert len(seen) == 1
    service.shutdown()
    service.server_close()


@needs_nginx
def test_the_token_only_ever_reads_from_github(tmp_path, serve):
    conf = tmp_path / "mig-github.conf"
    script = (ROOT / "docker_entrypoint" / "10-mig-github.sh").read_text(encoding="utf-8")
    written = tmp_path / "github.sh"
    written.write_text(script.replace("/etc/nginx/mig-github.conf", str(conf)), encoding="utf-8")
    subprocess.run(["sh", str(written)], check=True,
                   env={**os.environ, "MIG_GITHUB_TOKEN": "probe", "MIG_GITHUB_ALERTS": "true"})
    ask = serve(f"include {conf};")
    for path in ("pulls", "security-advisories", "dependabot/alerts", "secret-scanning/alerts"):
        for method in ("POST", "PATCH", "DELETE"):
            assert ask(f"/gh/repos/owner/name/{path}", method=method)[0] == 403


@needs_nginx
def test_the_token_only_goes_to_a_server_that_proves_to_be_github(tmp_path, serve):
    seen = []

    class GitHub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            seen.append(self.headers["Authorization"])
            self.send_response(200)
            self.end_headers()

    def certificate(name, host):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", f"/CN={host}",
             "-addext", f"subjectAltName=DNS:{host}", "-keyout", str(tmp_path / f"{name}.key"),
             "-out", str(tmp_path / f"{name}.pem")], check=True, capture_output=True)
        return tmp_path / f"{name}.pem", tmp_path / f"{name}.key"

    certificates = {"trusted": certificate("trusted", "api.github.com"),
                    "stranger": certificate("stranger", "api.github.com"),
                    "misnamed": certificate("misnamed", "example.invalid")}
    bundle = tmp_path / "bundle.pem"
    bundle.write_text("".join(certificates[name][0].read_text(encoding="utf-8") for name in ("trusted", "misnamed")),
                      encoding="utf-8")
    script = (ROOT / "docker_entrypoint" / "10-mig-github.sh").read_text(encoding="utf-8")
    locations = []
    for name, (public, private) in certificates.items():
        service = http.server.HTTPServer(("127.0.0.1", 0), GitHub)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(public, private)
        service.socket = context.wrap_socket(service.socket, server_side=True)
        threading.Thread(target=service.serve_forever, daemon=True).start()
        conf = tmp_path / f"{name}.conf"
        written = tmp_path / f"{name}.sh"
        written.write_text(
            script.replace("/etc/nginx/mig-github.conf", str(conf))
            .replace("https://api.github.com/", f"https://127.0.0.1:{service.server_port}/")
            .replace("/etc/ssl/certs/ca-certificates.crt", str(bundle)), encoding="utf-8")
        subprocess.run(["sh", str(written)], check=True,
                       env={**os.environ, "MIG_GITHUB_TOKEN": "probe", "MIG_GITHUB_ALERTS": "false"})
        locations.append(conf.read_text(encoding="utf-8").replace("/gh/", f"/{name}/")
                         .replace("/gh-config.json", f"/{name}.json"))
    ask = serve("\n".join(locations))
    for path in ("pulls", "security-advisories"):
        assert ask(f"/trusted/repos/owner/name/{path}")[0] == 200
        assert ask(f"/stranger/repos/owner/name/{path}")[0] == 502
        assert ask(f"/misnamed/repos/owner/name/{path}")[0] == 502
    assert seen == ["Bearer probe"] * 2


@needs_nginx
def test_the_mounted_checkout_is_served_without_links_and_scripts(tmp_path, serve):
    html = tmp_path / "html"
    (html / "roles" / "probe").mkdir(parents=True)
    (tmp_path / "private").write_text("outside", encoding="utf-8")
    (html / "index.html").write_text("page", encoding="utf-8")
    (html / "roles" / "probe" / "page.html").write_text("inside", encoding="utf-8")
    (html / "roles" / "probe" / "link").symlink_to(tmp_path / "private")
    (html / "link").symlink_to(tmp_path / "private")
    server = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    server = server[server.index("{") + 1:server.rindex("}")]
    for line in ("  listen 80 default_server;\n", "  include /etc/nginx/mig-listen.conf;\n",
                 "  include /etc/nginx/mig-git.conf;\n", "  include /etc/nginx/mig-github.conf;\n"):
        assert line in server
        server = server.replace(line, "")
    ask = serve(server.replace("/usr/share/nginx/html", str(html)))
    assert ask("/")[2] == "page"
    status, headers, body = ask("/roles/probe/page.html")
    assert (status, body) == (200, "inside")
    assert headers["Content-Security-Policy"] == "sandbox"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert ask("/roles/")[0] == 200
    assert ask("/roles/probe/link")[0] == 403
    assert ask("/link")[0] in (403, 404)
