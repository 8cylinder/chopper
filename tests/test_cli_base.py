"""Tests for the base CLI options: help, --config, and --completions."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from chopper.chopper import SUCCESS
from chopper.cli import get_chopper_files, main


def combined_output(result: object) -> str:
    """Return stdout and stderr together for assertions."""
    output = getattr(result, "output", "")
    stderr = getattr(result, "stderr", "")
    return str(output) + str(stderr)


def test_short_help() -> None:
    result = CliRunner().invoke(main, ["-h"])
    assert result.exit_code == 0
    assert "Usage:" in result.output
    assert "--config" in result.output
    assert "--completions" in result.output
    assert "\x1b[" not in result.output


def test_long_help() -> None:
    result = CliRunner().invoke(main, ["--help"])
    assert result.exit_code == 0
    assert "SOURCE" in result.output
    assert "--config" in result.output
    assert "--completions" in result.output
    assert "--color" in result.output
    assert "\x1b[" not in result.output


def test_version_matches_package_metadata() -> None:
    import importlib.metadata

    result = CliRunner().invoke(main, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == (
        f"chopper, version {importlib.metadata.version('chopper')}"
    )
    assert "\x1b[" not in result.output


def test_config_prints_only_plain_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path / ".env"
    config.write_text("CHOPPER_DEBUG=true\n", encoding="utf-8")
    monkeypatch.setattr(
        "chopper.cli.find_file_upwards",
        lambda *_args, **_kwargs: config,
    )

    result = CliRunner().invoke(main, ["--config"])

    assert result.exit_code == 0
    assert result.output.strip() == str(config)
    assert "\x1b[" not in result.output


def test_config_missing_exits_with_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "chopper.cli.find_file_upwards",
        lambda *_args, **_kwargs: None,
    )

    result = CliRunner().invoke(main, ["--config"])

    assert result.exit_code == 1
    assert "No configuration file found" in combined_output(result)


def test_debug_prints_locals_and_chopper_environment(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "plain.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")
    monkeypatch.setenv("CHOPPER_INDENT", "  ")

    result = CliRunner().invoke(
        main,
        [str(source), "--debug", "--no-watch"],
    )

    assert result.exit_code == 0
    assert "Locals:" in result.output
    assert "Environment variables:" in result.output
    assert "CHOPPER_INDENT" in result.output


def test_update_flag_conflicts_are_reported(tmp_path: Path) -> None:
    source = tmp_path / "source.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")

    no_warn = CliRunner().invoke(
        main,
        [str(source), "--overwrite", "--update"],
    )
    watch = CliRunner().invoke(
        main,
        [str(source), "--update", "--watch"],
    )

    assert no_warn.exit_code == 1
    assert "--update requires --warn" in no_warn.stderr
    assert watch.exit_code == 1
    assert "--update cannot be used with --watch" in watch.stderr


def test_completion_write_failure_becomes_click_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(
        "chopper.cli.install_bash_completion",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("denied")),
    )

    result = CliRunner().invoke(main, ["--completions"])

    assert result.exit_code == 1
    assert "Could not write completion script" in result.stderr


def test_get_chopper_files_handles_directory_and_missing(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")
    assert get_chopper_files(tmp_path) == [str(source)]
    with pytest.raises(SystemExit) as exc:
        get_chopper_files(tmp_path / "missing")
    assert exc.value.code == 1


def test_watch_flag_starts_watch_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "source.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")
    called: list[str] = []
    monkeypatch.setattr(
        "chopper.cli.process_files", lambda *_args, **_kwargs: SUCCESS
    )
    monkeypatch.setattr(
        "chopper.cli.start_watch_mode",
        lambda path, *_args, **_kwargs: called.append(path),
    )

    result = CliRunner().invoke(main, [str(source), "--watch"])

    assert result.exit_code == 0
    assert called == [str(source)]


def test_new_flags_do_not_require_source(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(
        "chopper.cli.find_file_upwards",
        lambda *_args, **_kwargs: None,
    )

    completions = CliRunner().invoke(main, ["--completions"])
    config = CliRunner().invoke(main, ["--config"])

    assert completions.exit_code == 0
    # --config exits 1 here only because no config file exists, not because
    # SOURCE is missing.
    assert config.exit_code == 1
    assert "Missing argument" not in combined_output(config)
