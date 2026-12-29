import http.client
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mig"))

import updates  # noqa: E402

SERVICES = """---
nextcloud:
  name: nextcloud
  image: nextcloud
  version: 34-fpm-alpine
proxy:
  image: nginx
  version: 1.31.5-alpine
agent:
  image: ghcr.io/nextcloud/context_agent
  version: 2.8.0
built:
  image: "{{ NEXTCLOUD_IMAGE }}"
  version: "{{ NEXTCLOUD_VERSION }}"
floating:
  image: redis
  version: latest
"""

TAGS = {
    "nextcloud": ["34-fpm-alpine", "35-fpm-alpine", "35-apache", "36-fpm", "latest"],
    "nginx": ["1.31.5-alpine", "1.31.6-alpine", "1.32.0", "stable-alpine"],
    "ghcr.io/nextcloud/context_agent": ["2.8.0", "2.9.1", "3.0.0-beta"],
    "redis": ["7.4.1", "latest"],
}


def fake(url, token=""):
    if "/token?" in url:
        return {"token": "t"}
    if url.startswith(updates.HUB):
        repo = url[len(updates.HUB) + 1:].split("/tags")[0]
        name = repo[len("library/"):] if repo.startswith("library/") else repo
        return {"results": [{"name": tag} for tag in TAGS[name]]}
    repo = url[len(updates.GHCR) + len("/v2/"):].split("/tags/list")[0]
    return {"tags": TAGS[f"ghcr.io/{repo}"]}


def test_a_role_file_gives_up_every_pin_it_states():
    found = {one["service"]: one for one in updates.pins(SERVICES)}
    assert set(found) == {"nextcloud", "proxy", "agent", "floating"}, "a templated pin names no version to compare"
    assert (found["nextcloud"]["image"], found["nextcloud"]["version"]) == ("nextcloud", "34-fpm-alpine")
    assert found["agent"]["image"] == "ghcr.io/nextcloud/context_agent"


@pytest.mark.parametrize(("line", "version"), [
    ("  version: 1.0", "1.0"), ("  version:   '1.0'  ", "1.0"), ('  version: "1.0" # newest', "1.0"),
    ("  version: 1.0#a", "1.0"), ("  version: ", None), ('  version: 1"0', None)])
def test_a_field_is_read_with_its_quotes_and_comment_taken_off(line, version):
    found = [one["version"] for one in updates.pins(f"probe:\n  image: probe\n{line}\n")]
    assert found == ([version] if version else [])


def test_a_line_that_is_no_pin_is_passed_over_at_once():
    begun = time.process_time()
    assert updates.pins(f"probe:\n  image:{' ' * 1000}x\"y\n  version: 1.0\n") == []
    assert time.process_time() - begun < 1


def test_a_newer_tag_counts_only_when_it_has_the_pin_s_own_shape():
    assert updates.newest("34-fpm-alpine", TAGS["nextcloud"]) == "35-fpm-alpine", "36-fpm is another flavour"
    assert updates.newest("1.31.5-alpine", TAGS["nginx"]) == "1.31.6-alpine", "1.32.0 drops the suffix"
    assert updates.newest("2.8.0", TAGS["ghcr.io/nextcloud/context_agent"]) == "2.9.1"
    assert updates.newest("2.9.1", TAGS["ghcr.io/nextcloud/context_agent"]) == "", "nothing above it"
    assert updates.newest("latest", TAGS["redis"]) == "", "a floating pin compares to nothing"


def test_every_kind_of_pin_reaches_the_table_with_its_state():
    found = {one["service"]: one for one in updates.collect({"web-app-x": SERVICES}, fake)}
    assert found["nextcloud"]["state"] == "behind" and found["nextcloud"]["latest"] == "35-fpm-alpine"
    assert found["agent"]["state"] == "behind"
    assert found["floating"]["state"] == "floating", "latest is a pin nothing can measure"
    assert [one["state"] for one in updates.collect({"web-app-x": SERVICES}, fake)][0] == "behind", \
        "what fell behind is read first"

    def refuses(url, token=""):
        raise OSError("no route to the registry")

    blind = {one["service"]: one for one in updates.collect({"web-app-x": SERVICES}, refuses)}
    assert blind["nextcloud"]["state"] == "unknown"
    assert "no route" in blind["nextcloud"]["error"]


def test_an_image_names_the_registry_that_answers_for_it():
    assert updates.registry("nginx") == ("hub", "library/nginx")
    assert updates.registry("nextcloud/aio") == ("hub", "nextcloud/aio")
    assert updates.registry("ghcr.io/nextcloud/context_agent") == ("ghcr", "nextcloud/context_agent")
    assert updates.registry("registry.example.com/team/app")[0] is None, "a private registry is not asked"


def waits(lock):
    return lock


@pytest.fixture
def clock(monkeypatch):
    """Returns: a list whose only entry is the time updates.py is told."""
    told = [1000.0]
    monkeypatch.setattr(updates, "time", SimpleNamespace(time=lambda: told[0]))
    return told


def test_the_answer_is_kept_until_it_goes_stale(tmp_path, clock):
    calls = []

    def counting(url, token=""):
        calls.append(url)
        return fake(url, token)

    first = updates.cached(str(tmp_path), lambda: {"r": SERVICES}, waits, counting)
    again = updates.cached(str(tmp_path), lambda: {"r": SERVICES}, waits, counting)
    assert again["items"] == first["items"]
    spent = len(calls)

    clock[0] += updates.TTL + 1
    updates.cached(str(tmp_path), lambda: {"r": SERVICES}, waits, counting)
    assert len(calls) > spent, "once it is stale the registries are asked again"


def test_a_visitor_who_asks_again_at_once_spends_no_registry_call(tmp_path, clock):
    calls = []

    def counting(url, headers=None):
        calls.append(url)
        raise OSError("offline")

    def ask():
        updates.cached(str(tmp_path), lambda: {"r": SERVICES}, waits, counting, fresh=True)
        return len(calls)

    spent = ask()
    assert spent > 0
    assert ask() == spent
    clock[0] += updates.PAUSE + 1
    assert ask() == 2 * spent


@pytest.mark.parametrize("broken", [
    http.client.InvalidURL("a space"), http.client.IncompleteRead(b""), OSError("offline"), KeyError("name"),
    AttributeError("get"), TypeError("not a list"), RecursionError("nested"),
])
def test_one_broken_answer_costs_one_row_and_is_kept(tmp_path, broken):
    calls = []

    def fetch(url, token=""):
        calls.append(url)
        if "library/bad" in url:
            raise broken
        return {"results": [{"name": "2.0"}]}

    roles = {"a": "one:\n  image: bad\n  version: 1.0\n", "b": "two:\n  image: good\n  version: 1.0\n"}
    states = {one["role"]: one["state"] for one in updates.cached(str(tmp_path), lambda: roles, waits, fetch)["items"]}
    assert states == {"a": "unknown", "b": "behind"}
    spent = len(calls)
    updates.cached(str(tmp_path), lambda: pytest.fail("a held answer needs no roles tree"), waits, fetch, fresh=True)
    assert len(calls) == spent


def test_the_real_roles_tree_parses_into_pins(core):
    roles = {}
    for path in sorted(core.glob("roles/*/meta/services.yml")):
        roles[path.parents[1].name] = path.read_text(encoding="utf-8")
    found = [pin for text in roles.values() for pin in updates.pins(text)]
    assert len(found) > 100, f"only {len(found)} pins parsed out of {len(roles)} role files"
    assert all(pin["image"] and pin["version"] for pin in found)
    assert any(updates.registry(pin["image"])[0] == "ghcr" for pin in found)
    comparable = [pin for pin in found if updates.shape(pin["version"])]
    assert len(comparable) > len(found) / 2, "most pins state a version this can compare"


def test_a_real_registry_answers_the_shape_of_a_pin():
    try:
        listed = updates.tags("nginx")
    except Exception as error:  # noqa: BLE001
        pytest.skip(f"the registry is not reachable here: {error}")
    else:
        assert listed, "the registry listed no tag at all"
        assert any(updates.shape(tag) for tag in listed)
        assert json.dumps(listed[:3]), "tag names come back as plain strings"


def test_an_answer_says_whether_a_newer_one_is_on_its_way(tmp_path, clock):
    asking, answered = threading.Event(), threading.Event()

    def slow(url, token=""):
        asking.set()
        assert answered.wait(30)
        return fake(url, token)

    def ask(fetch, fresh=False):
        return updates.cached(str(tmp_path), lambda: {"r": SERVICES}, waits, fetch, fresh)

    first = ask(fake)
    clock[0] += updates.PAUSE + 1
    check = threading.Thread(target=ask, args=(slow, True), daemon=True)
    check.start()
    assert asking.wait(30)
    during = ask(fake, fresh=True)
    answered.set()
    check.join(30)
    after = ask(fake)
    assert [one["running"] for one in (first, during, after)] == [False, True, False]
    assert [one["at"] for one in (first, during, after)] == [1000.0, 1000.0, clock[0]]


def test_a_held_answer_waits_for_nobody_who_asks_the_registries(tmp_path, clock):
    def held(url, headers=None):
        raise OSError("offline")

    updates.cached(str(tmp_path), dict, waits, held)
    clock[0] += updates.TTL + 1
    with updates.ASKING:
        asked = threading.Thread(target=updates.cached, args=(str(tmp_path), dict, waits, held), daemon=True)
        asked.start()
        asked.join(5)
        assert not asked.is_alive()
