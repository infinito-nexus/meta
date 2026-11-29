import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import catalogs  # noqa: E402


def test_every_json_catalogue_is_built_from_the_gettext_catalogs():
    stale = [
        code
        for code in catalogs.codes()
        if (ROOT / "src" / "locales" / f"{code}.json").read_text(encoding="utf-8") != catalogs.render(code)
    ]
    assert not stale, "run make catalogs; these differ from locale/: " + ", ".join(stale)


def test_a_translation_spans_lines_and_a_fuzzy_one_is_left_out(tmp_path):
    po = tmp_path / "meta.po"
    po.write_text(
        'msgctxt "meta:a"\nmsgid ""\n"one\\n"\n"two"\nmsgstr ""\n"eins\\n"\n"zwei"\n\n'
        '#, fuzzy\nmsgctxt "meta:b"\nmsgid "Kept"\nmsgstr "Behalten"\n',
        encoding="utf-8",
    )
    assert catalogs.read_po(po) == {("meta:a", "one\ntwo"): "eins\nzwei"}
