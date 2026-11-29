import ast
import functools
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "meta"
LOCALE = ROOT / "locale"
OUT = ROOT / "src" / "locales"


def read_po(path):
    """Args:
        path: a .po file as babel writes it.

    Returns:
        (msgctxt, msgid) mapped to msgstr for every translated, non-fuzzy entry.
    """
    entries, entry, field = {}, {}, None
    for line in path.read_text(encoding="utf-8").splitlines() + [""]:
        if line.startswith('"') and field:
            entry[field] += ast.literal_eval(line)
        elif line.startswith(("msgctxt ", "msgid ", "msgstr ")):
            field, _, text = line.partition(" ")
            entry[field] = ast.literal_eval(text)
        elif line.startswith("#,"):
            entry["fuzzy"] = "fuzzy" in line
        elif not line.strip():
            if entry.get("msgstr") and not entry.get("fuzzy"):
                entries[entry.get("msgctxt"), entry["msgid"]] = entry["msgstr"]
            entry, field = {}, None
    return entries


@functools.cache
def source():
    return yaml.safe_load((LOCALE / f"{DOMAIN}.yml").read_text(encoding="utf-8"))


def build(code):
    """Args:
        code: an ISO 639-1 code of src/locales/index.json.

    Returns:
        the catalogue src/locales/<code>.json holds.
    """
    po = LOCALE / code / "LC_MESSAGES" / f"{DOMAIN}.po"
    translated = read_po(po) if code != "en" and po.is_file() else {}
    catalogue = {}
    for key, text in source().items():
        value = translated.get((f"{DOMAIN}:{key}", text.strip()), text)
        name, _, category = key.partition("#")
        if category:
            catalogue.setdefault(name, {})[category] = value
        else:
            catalogue[name] = value
    return catalogue


def render(code):
    return json.dumps(build(code), indent=2, ensure_ascii=False) + "\n"


def codes():
    return [entry["code"] for entry in json.loads((OUT / "index.json").read_text(encoding="utf-8"))]


if __name__ == "__main__":
    for code in codes():
        (OUT / f"{code}.json").write_text(render(code), encoding="utf-8")
