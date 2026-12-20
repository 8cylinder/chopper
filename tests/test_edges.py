"""Additional unit and integration tests for edge-case behavior."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from chopper.chopper import (
    Action,
    ChopperLog,
    ChopperParser,
    CommentType,
    ParsedData,
    _parse_source,
    _position_to_index,
    atomic_write_text,
    chop,
    detect_newline,
    ensure_parent_directory_exists,
    find_chopper_files,
    find_file_upwards,
    resolve_output_path,
    strip_chopper_comment,
    update_chopper_section,
    validate_output_path,
    write_chopped_block,
)
from chopper.constants import Comment, parse_comment_overrides


def _make_block(path: str, base: str) -> ParsedData:
    return ParsedData(
        path=path,
        file_type="css",
        base_path=base,
        source_file="source.chopper.html",
        tag="style",
        start=(1, 0),
        end=(2, 0),
        content=".x {}\n",
        comment_open="",
        comment_close="",
    )


def test_resolve_output_path_rejects_empty_and_file_base(
    tmp_path: Path,
) -> None:
    assert not resolve_output_path("", str(tmp_path))[0]
    base_file = tmp_path / "not-a-dir"
    base_file.write_text("x", encoding="utf-8")
    valid, resolved, message = resolve_output_path("x.css", str(base_file))
    assert not valid
    assert resolved is None
    assert "not a directory" in message


def test_validate_output_path_wrapper(tmp_path: Path) -> None:
    valid, message = validate_output_path("style.css", str(tmp_path))
    assert valid
    assert message == ""
    invalid, message = validate_output_path("../escape.css", str(tmp_path))
    assert not invalid
    assert "outside" in message


def test_find_file_upwards_uses_default_names(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("CHOPPER_INDENT=  ", encoding="utf-8")
    found = find_file_upwards(tmp_path)
    assert found == env


def test_newline_helpers_cover_carriage_return() -> None:
    assert detect_newline("a\rb") == "\r"
    assert detect_newline("a\nb") == "\n"


def test_position_to_index_rejects_out_of_range() -> None:
    with pytest.raises(ValueError):
        _position_to_index("one line\n", (4, 0))
    with pytest.raises(ValueError):
        _position_to_index("one line\n", (1, 99))


def test_find_chopper_files_rejects_missing_and_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        find_chopper_files(tmp_path / "missing")
    file_path = tmp_path / "file.chopper.html"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        find_chopper_files(file_path)


def test_strip_comment_handles_overrides_and_none_style() -> None:
    style = Comment("<", ">")
    prefix = "\n<source -> dest>\n\n"
    assert (
        strip_chopper_comment(
            prefix + "body",
            "source",
            "dest",
            comment_overrides={"custom": style},
        )
        == "body"
    )
    assert (
        strip_chopper_comment(
            "body",
            "source",
            "dest",
            comment_overrides={"custom": Comment("", "")},
        )
        == "body"
    )


def test_parse_comment_overrides(tmp_path: Path) -> None:
    overrides = parse_comment_overrides("php:{{# , #}}; css://, ; bad")
    assert overrides["php"] == Comment("{{# ", " #}}")
    assert overrides["css"] == Comment("//", "")
    assert overrides["bad"] == Comment("", "")


def test_parser_rejects_nested_block_with_file() -> None:
    data, errors = _parse_source(
        '<chopper chopper:file="outer.html">'
        '<chopper chopper:file="inner.html">x</chopper>'
        "</chopper>"
    )
    assert len(data) == 1
    assert any("Nested chopper block" in error for error in errors)


def test_parser_handles_nested_tag_without_file() -> None:
    data, errors = _parse_source(
        '<chopper chopper:file="outer.html"><chop>inner</chop></chopper>'
    )
    assert errors == []
    assert len(data) == 1
    assert data[0].path == "outer.html"


def test_parser_file_type_handles_antlers() -> None:
    assert ChopperParser()._get_file_type("page.antlers.html") == "antlers"


def test_parser_ignores_unrelated_closing_tags() -> None:
    data, errors = _parse_source("</style><div></div>")
    assert data == []
    assert errors == []


def test_update_chopper_section_rejects_bad_positions(tmp_path: Path) -> None:
    source = tmp_path / "source.chopper.html"
    source.write_text("<style>\n.x {}\n</style>\n", encoding="utf-8")
    block = _make_block("x.css", str(tmp_path))
    block.start = (99, 0)
    assert not update_chopper_section(source, block, ".new {}\n")
    block.start = (3, 0)
    block.end = (1, 0)
    assert not update_chopper_section(source, block, ".new {}\n")


def test_update_chopper_section_reports_write_failure(tmp_path: Path) -> None:
    source = tmp_path / "source.chopper.html"
    source.write_text("<style>\n.x {}\n</style>\n", encoding="utf-8")
    block = _make_block("x.css", str(tmp_path))
    block.start = (1, 7)
    block.end = (3, 0)
    with (
        patch(
            "chopper.chopper.atomic_write_text",
            side_effect=OSError("disk full"),
        ),
        patch("chopper.chopper.show_error") as show_error,
    ):
        assert not update_chopper_section(source, block, ".new {}\n")
    show_error.assert_called_once()


def test_ensure_parent_directory_reports_errors(tmp_path: Path) -> None:
    target = tmp_path / "missing" / "file.txt"
    with (
        patch.object(Path, "mkdir", side_effect=OSError("denied")),
        patch("chopper.chopper.show_error") as show_error,
    ):
        assert not ensure_parent_directory_exists(target)
    show_error.assert_called_once()


def test_source_symlink_is_rejected(tmp_path: Path) -> None:
    real = tmp_path / "real.chopper.html"
    real.write_text("<style></style>", encoding="utf-8")
    link = tmp_path / "link.chopper.html"
    link.symlink_to(real)
    assert not chop(
        str(link),
        {
            "style": str(tmp_path),
            "script": str(tmp_path),
            "chop": str(tmp_path),
        },
        CommentType.NONE,
    )


def test_write_chopped_block_direct_fallback_and_errors(tmp_path: Path) -> None:
    log = ChopperLog(tmp_path / "source.chopper.html")
    block = _make_block("x.css", "")
    result, updated = write_chopped_block(block, log)
    assert not result
    assert not updated

    block.base_path = str(tmp_path)
    block.path = "x.css"
    block.resolved_dest = None

    directory = tmp_path / "folder.css"
    directory.mkdir()
    block.resolved_dest = directory
    result, _ = write_chopped_block(block, log)
    assert not result

    invalid = tmp_path / "invalid.css"
    invalid.write_bytes(b"\xff\xfe")
    block.resolved_dest = invalid
    result, _ = write_chopped_block(block, log)
    assert not result


def test_write_chopped_block_reports_new_file_write_failure(
    tmp_path: Path,
) -> None:
    block = _make_block("x.css", str(tmp_path))
    block.resolved_dest = tmp_path / "x.css"
    block.content = ".x {}\n"
    log = ChopperLog(tmp_path / "source.chopper.html")
    with patch(
        "chopper.chopper.atomic_write_text",
        side_effect=OSError("disk full"),
    ):
        result, _ = write_chopped_block(block, log)
    assert not result


def test_write_chopped_block_read_error(tmp_path: Path) -> None:
    target = tmp_path / "x.css"
    target.write_text("x", encoding="utf-8")
    block = _make_block("x.css", str(tmp_path))
    block.resolved_dest = target
    log = ChopperLog(tmp_path / "source.chopper.html")
    with patch(
        "chopper.chopper.read_text_file",
        side_effect=OSError("denied"),
    ):
        result, _ = write_chopped_block(block, log)
    assert not result


def test_magic_var_warning_and_unknown_comment_type(tmp_path: Path) -> None:
    source_dir = tmp_path / "chopper"
    style_dir = tmp_path / "css"
    script_dir = tmp_path / "js"
    html_dir = tmp_path / "views"
    for directory in (source_dir, style_dir, script_dir, html_dir):
        directory.mkdir()
    source = source_dir / "source.chopper.html"
    source.write_text(
        '<style chopper:file="style.{name}.css">\n.x {}\n</style>\n',
        encoding="utf-8",
    )
    types = {
        "style": str(style_dir),
        "script": str(script_dir),
        "chop": str(html_dir),
    }
    with patch("chopper.chopper.show_warning") as warning:
        assert chop(str(source), types, CommentType.NONE)
    assert warning.called

    source.write_text(
        '<style chopper:file="style.unknown">\n.x {}\n</style>\n',
        encoding="utf-8",
    )
    with patch("chopper.chopper.show_warning") as warning:
        assert chop(str(source), types, CommentType.CLIENT)
    assert warning.called


def test_comment_overrides_are_used(tmp_path: Path) -> None:
    source_dir = tmp_path / "chopper"
    style_dir = tmp_path / "css"
    for directory in (source_dir, style_dir):
        directory.mkdir()
    source = source_dir / "source.chopper.html"
    source.write_text(
        '<style chopper:file="style.css">\n.x {}\n</style>\n',
        encoding="utf-8",
    )
    override = {"css": Comment("<!--", "-->")}
    assert chop(
        str(source),
        {"style": str(style_dir), "script": "", "chop": ""},
        CommentType.CLIENT,
        comment_overrides=override,
    )
    assert (
        (style_dir / "style.css")
        .read_text(encoding="utf-8")
        .startswith("\n<!--")
    )


def test_atomic_write_cleanup_when_temp_cannot_be_replaced(
    tmp_path: Path,
) -> None:
    target = tmp_path / "x.txt"
    with (
        patch(
            "chopper.chopper.os.replace",
            side_effect=OSError("disk full"),
        ),
        pytest.raises(OSError),
    ):
        atomic_write_text(target, "new")
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_action_enum_still_exposes_expected_values() -> None:
    assert Action.CHOP.value == "Chop"
