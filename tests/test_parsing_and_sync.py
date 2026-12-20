"""Tests for parser ambiguity checks and reverse-sync edits."""

import sys
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

# Add src to path so we can import chopper modules
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from chopper.chopper import CommentType, chop
from chopper.cli import main


def make_dirs(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    chopper_dir = tmp_path / "chopper"
    css_dir = tmp_path / "css"
    js_dir = tmp_path / "js"
    html_dir = tmp_path / "views"
    for directory in (chopper_dir, css_dir, js_dir, html_dir):
        directory.mkdir()
    return chopper_dir, {
        "style": str(css_dir),
        "script": str(js_dir),
        "chop": str(html_dir),
    }


def test_mismatched_closing_tag_rejects_file(tmp_path: Path) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "bad.chopper.html"
    source.write_text(
        '<chopper chopper:file="page.html"><p>hello</p></style>',
        encoding="utf-8",
    )

    assert not chop(str(source), types, CommentType.NONE, warn=False)
    assert list((tmp_path / "views").iterdir()) == []


def test_unclosed_block_rejects_file(tmp_path: Path) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "bad.chopper.html"
    source.write_text(
        '<chopper chopper:file="page.html"><p>hello</p>',
        encoding="utf-8",
    )

    assert not chop(str(source), types, CommentType.NONE, warn=False)
    assert list((tmp_path / "views").iterdir()) == []


def test_duplicate_file_attribute_rejects_file(tmp_path: Path) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "bad.chopper.html"
    source.write_text(
        '<chopper chopper:file="one.html" chopper:file="two.html">'
        "<p>hello</p></chopper>",
        encoding="utf-8",
    )

    assert not chop(str(source), types, CommentType.NONE, warn=False)
    assert list((tmp_path / "views").iterdir()) == []


def test_duplicate_destinations_reject_file_before_writing(
    tmp_path: Path,
) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "bad.chopper.html"
    source.write_text(
        '<style chopper:file="same.css">.one { color: red; }</style>\n'
        '<style chopper:file="same.css">.two { color: blue; }</style>\n',
        encoding="utf-8",
    )

    assert not chop(str(source), types, CommentType.NONE, warn=False)
    assert list((tmp_path / "css").iterdir()) == []


def test_multiline_opening_tag_and_attributes(tmp_path: Path) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "multiline.chopper.html"
    source.write_text(
        '<style\n  class="example"\n  chopper:file="style.css"\n'
        '  data-test="value">\n.x { color: green; }\n</style>\n',
        encoding="utf-8",
    )

    assert chop(str(source), types, CommentType.NONE, warn=False)
    destination = tmp_path / "css" / "style.css"
    assert destination.read_text(encoding="utf-8") == ".x { color: green; }\n"


def test_inline_block_and_reverse_sync_at_end_of_file(tmp_path: Path) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "inline.chopper.html"
    source.write_text(
        '<style chopper:file="style.css">.x { color: green; }</style>',
        encoding="utf-8",
    )
    destination = tmp_path / "css" / "style.css"

    assert chop(str(source), types, CommentType.NONE, warn=False)
    assert destination.read_text(encoding="utf-8") == ".x { color: green; }\n"

    destination.write_text(".x { color: red; }\n", encoding="utf-8")
    with patch("chopper.chopper.click.prompt", return_value="y"):
        assert chop(
            str(source), types, CommentType.NONE, warn=True, update=True
        )

    assert source.read_text(encoding="utf-8") == (
        '<style chopper:file="style.css">\n  .x { color: red; }\n</style>'
    )


def test_cli_skip_reports_differences_and_cancel_is_clean(
    tmp_path: Path,
) -> None:
    chopper_dir, types = make_dirs(tmp_path)
    source = chopper_dir / "style.chopper.html"
    source.write_text(
        '<style chopper:file="style.css">.x { color: green; }</style>',
        encoding="utf-8",
    )
    args = [
        str(source),
        "--style-dir",
        types["style"],
        "--overwrite",
    ]
    runner = CliRunner()
    initial = runner.invoke(main, args)
    assert initial.exit_code == 0

    destination = tmp_path / "css" / "style.css"
    destination.write_text(".user { color: blue; }\n", encoding="utf-8")
    original_source = source.read_text(encoding="utf-8")

    skipped = runner.invoke(main, [*args, "--warn", "--update"], input="n\n")
    assert skipped.exit_code == 1
    assert "Some files are different" in skipped.output
    assert source.read_text(encoding="utf-8") == original_source
    assert destination.read_text(encoding="utf-8") == ".user { color: blue; }\n"

    cancelled = runner.invoke(main, [*args, "--warn", "--update"], input="c\n")
    assert cancelled.exit_code == 0
    assert "Operation cancelled" in cancelled.output
    assert source.read_text(encoding="utf-8") == original_source
    assert destination.read_text(encoding="utf-8") == ".user { color: blue; }\n"
