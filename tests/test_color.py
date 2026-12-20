"""Tests for --color and Rich output behavior."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from chopper.cli import main


def _prepare(tmp_path: Path) -> list[str]:
    source_dir = tmp_path / "chopper"
    style_dir = tmp_path / "css"
    script_dir = tmp_path / "js"
    html_dir = tmp_path / "views"
    for directory in (source_dir, style_dir, script_dir, html_dir):
        directory.mkdir()
    source = source_dir / "style.chopper.html"
    source.write_text(
        '<style chopper:file="style.css">\n.x { color: green; }\n</style>\n',
        encoding="utf-8",
    )
    return [
        str(source),
        "--style-dir",
        str(style_dir),
        "--script-dir",
        str(script_dir),
        "--html-dir",
        str(html_dir),
        "--overwrite",
    ]


def test_color_always_emits_ansi_when_captured(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, [*_prepare(tmp_path), "--color=always"])

    assert result.exit_code == 0
    assert "\x1b[" in result.stdout


def test_color_never_disables_ansi(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, [*_prepare(tmp_path), "--color=never"])

    assert result.exit_code == 0
    assert "CHOPPER:" in result.stdout
    assert "\x1b[" not in result.stdout
    assert "\x1b[" not in result.stderr


def test_color_auto_is_plain_when_captured(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, _prepare(tmp_path))

    assert result.exit_code == 0
    assert "CHOPPER:" in result.stdout
    assert "\x1b[" not in result.stdout
    assert "\x1b[" not in result.stderr


def test_force_color_enables_ansi_in_auto_mode(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        _prepare(tmp_path),
        env={"FORCE_COLOR": "1"},
    )

    assert result.exit_code == 0
    assert "\x1b[" in result.stdout


def test_no_color_wins_over_terminal_detection(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        _prepare(tmp_path),
        env={"NO_COLOR": "1", "FORCE_COLOR": ""},
    )

    assert result.exit_code == 0
    assert "\x1b[" not in result.stdout


def test_force_color_wins_over_no_color(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        main,
        _prepare(tmp_path),
        env={"NO_COLOR": "1", "FORCE_COLOR": "1"},
    )

    assert result.exit_code == 0
    assert "\x1b[" in result.stdout


def test_errors_go_to_stderr_and_actions_to_stdout(tmp_path: Path) -> None:
    source_dir = tmp_path / "chopper"
    style_dir = tmp_path / "css"
    script_dir = tmp_path / "js"
    html_dir = tmp_path / "views"
    for directory in (source_dir, style_dir, script_dir, html_dir):
        directory.mkdir()
    source = source_dir / "bad.chopper.html"
    source.write_text(
        '<style chopper:file="../escape.css">\n.x {}\n</style>\n',
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        main,
        [
            str(source),
            "--style-dir",
            str(style_dir),
            "--script-dir",
            str(script_dir),
            "--html-dir",
            str(html_dir),
            "--color=always",
        ],
    )

    assert result.exit_code == 2
    assert "CHOPPER:" in result.stdout
    assert "outside allowed directory" in result.stderr
    assert "\x1b[" in result.stdout
    assert "\x1b[" in result.stderr


@pytest.mark.parametrize(
    "arguments",
    [
        ["--color=always", "--version"],
        ["--color=always", "--config"],
    ],
)
def test_machine_output_stays_plain(arguments: list[str]) -> None:
    if "--config" in arguments:
        result = CliRunner().invoke(main, arguments)
        assert result.exit_code == 1
    else:
        result = CliRunner().invoke(main, arguments)
        assert result.exit_code == 0
    assert "\x1b[" not in result.stdout
