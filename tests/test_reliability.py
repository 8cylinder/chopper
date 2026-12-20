"""Reliability tests for atomic writes, encoding, and path checks."""

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Add src to path so we can import chopper modules
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from chopper.chopper import CommentType, chop, load_config_file


def make_dirs(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    chopper_dir = tmp_path / "chopper"
    css_dir = tmp_path / "css"
    js_dir = tmp_path / "js"
    html_dir = tmp_path / "views"
    for directory in (chopper_dir, css_dir, js_dir, html_dir):
        directory.mkdir()
    types = {
        "style": str(css_dir),
        "script": str(js_dir),
        "chop": str(html_dir),
    }
    return chopper_dir, types


def test_invalid_block_prevents_all_destination_writes(tmp_path: Path) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "mixed.chopper.html"
    source.write_text(
        '<style chopper:file="good.css">\n.ok { color: green; }\n</style>\n'
        '<style chopper:file="../escape.css">\n.bad { color: red; }\n</style>\n',
        encoding="utf-8",
    )

    assert not chop(str(source), types, CommentType.NONE, warn=False)
    assert not (tmp_path / "css" / "good.css").exists()
    assert not (tmp_path / "escape.css").exists()


def test_warn_mode_does_not_create_missing_destination_directories(
    tmp_path: Path,
) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "nested.chopper.html"
    source.write_text(
        '<style chopper:file="nested/style.css">\n.x { color: green; }\n</style>\n',
        encoding="utf-8",
    )

    assert not chop(str(source), types, CommentType.NONE, warn=True)
    assert not (tmp_path / "css" / "nested").exists()


def test_failed_replace_leaves_existing_destination_and_no_temp_file(
    tmp_path: Path,
) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "style.chopper.html"
    source.write_text(
        '<style chopper:file="style.css">\n.new { color: green; }\n</style>\n',
        encoding="utf-8",
    )
    destination = tmp_path / "css" / "style.css"
    destination.write_text(".original { color: blue; }\n", encoding="utf-8")

    with patch("chopper.chopper.os.replace", side_effect=OSError("disk full")):
        assert not chop(str(source), types, CommentType.NONE, warn=False)

    assert (
        destination.read_text(encoding="utf-8")
        == ".original { color: blue; }\n"
    )
    assert list(destination.parent.iterdir()) == [destination]


def test_invalid_utf8_source_is_rejected_without_writing_destination(
    tmp_path: Path,
) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "invalid.chopper.html"
    source.write_bytes(b"\xff\xfe\x00")

    assert not chop(str(source), types, CommentType.NONE, warn=False)
    assert list((tmp_path / "css").iterdir()) == []


def test_config_loads_only_chopper_values_without_overriding_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = tmp_path / ".env"
    config.write_text(
        "CHOPPER_INDENT=from_file\n"
        "UNRELATED_SETTING=must_not_load\n"
        "CHOPPER_STYLE_DIR=should_not_override\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("CHOPPER_INDENT", raising=False)
    monkeypatch.delenv("UNRELATED_SETTING", raising=False)
    monkeypatch.setenv("CHOPPER_STYLE_DIR", "from_environment")

    loaded = load_config_file(config)

    assert "CHOPPER_INDENT" in loaded
    assert "CHOPPER_STYLE_DIR" not in loaded
    assert os.environ["CHOPPER_INDENT"] == "from_file"
    assert os.environ["CHOPPER_STYLE_DIR"] == "from_environment"
    assert "UNRELATED_SETTING" not in os.environ


def test_reverse_sync_preserves_crlf_and_non_ascii_content(
    tmp_path: Path,
) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "style.chopper.html"
    source.write_bytes(
        (
            '<style chopper:file="style.css">\n.café { color: green; }\n</style>\n'
        )
        .replace("\n", "\r\n")
        .encode("utf-8")
    )
    destination = tmp_path / "css" / "style.css"

    assert chop(str(source), types, CommentType.NONE, warn=False)
    assert (
        destination.read_text(encoding="utf-8") == ".café { color: green; }\n"
    )

    destination.write_text(".café { color: red; }\n", encoding="utf-8")
    with patch("chopper.chopper.click.prompt", return_value="y"):
        assert chop(
            str(source),
            types,
            CommentType.NONE,
            warn=True,
            update=True,
        )

    updated = source.read_bytes()
    assert b".caf\xc3\xa9 { color: red; }" in updated
    assert b"\r\n" in updated
    assert b"\n" not in updated.replace(b"\r\n", b"")
    assert destination.read_text(encoding="utf-8") == ".café { color: red; }\n"
