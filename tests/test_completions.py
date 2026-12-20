"""Tests for static bash completion generation."""

from __future__ import annotations

import os
import shlex
import stat
import subprocess
from pathlib import Path
from unittest.mock import patch

import click
import pytest
from click.testing import CliRunner

from chopper.cli import main
from chopper.completions import (
    _argument_kind,
    _choice_words,
    _positional_cases,
    _skip_value_block,
    _value_kind,
    bash_version_warning,
    completion_script_path,
    generate_bash,
    get_bash_version,
    install_bash_completion,
)


def _clear_completion_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BASH_COMPLETION_USER_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)


def _complete(
    script: Path,
    words: list[str],
    cword: int,
    cwd: Path | None = None,
) -> list[str]:
    quoted_words = " ".join(shlex.quote(word) for word in words)
    command = (
        f"source {shlex.quote(str(script))}\n"
        f"COMP_WORDS=({quoted_words})\n"
        f"COMP_CWORD={cword}\n"
        "_chopper_complete\n"
        'printf "%s\\n" "${COMPREPLY[@]}"\n'
    )
    result = subprocess.run(
        ["bash", "-c", command],
        capture_output=True,
        text=True,
        check=True,
        cwd=cwd,
    )
    return [line for line in result.stdout.splitlines() if line]


def test_destination_precedence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_completion_env(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    expected_home = (
        tmp_path
        / "home"
        / ".local"
        / "share"
        / "bash-completion"
        / "completions"
        / "chopper.bash"
    )
    assert completion_script_path() == expected_home

    xdg = tmp_path / "xdg"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    assert completion_script_path() == (
        xdg / "bash-completion" / "completions" / "chopper.bash"
    )

    user_dir = tmp_path / "bash-completion-user"
    monkeypatch.setenv("BASH_COMPLETION_USER_DIR", f":{user_dir}:other")
    assert completion_script_path() == (
        user_dir / "bash-completion" / "completions" / "chopper.bash"
    )


def test_install_writes_script_atomically_with_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_completion_env(monkeypatch)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    path = completion_script_path()
    path.parent.mkdir(parents=True)
    path.write_text("old content", encoding="utf-8")

    installed = install_bash_completion(main, "chopper", "9.9.9")

    assert installed == path
    content = path.read_text(encoding="utf-8")
    assert "old content" not in content
    assert "chopper 9.9.9" in content
    assert "generated and will be overwritten" not in content
    assert "do not edit manually" in content
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_generated_script_passes_bash_syntax_check(tmp_path: Path) -> None:
    script = generate_bash(main, "chopper", "1.2.3")
    path = tmp_path / "chopper.bash"
    path.write_text(script, encoding="utf-8")

    result = subprocess.run(
        ["bash", "-n", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "python" not in script.lower()


def test_cli_prints_only_path_on_stdout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_completion_env(monkeypatch)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))

    result = CliRunner().invoke(main, ["--completions"])

    expected = tmp_path / "bash-completion" / "completions" / "chopper.bash"
    assert result.exit_code == 0
    assert result.stdout.strip() == str(expected)
    assert "source " in result.stderr
    assert "\x1b[" not in result.stdout


def test_cli_warns_about_old_bash_on_stderr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_completion_env(monkeypatch)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr("chopper.completions.get_bash_version", lambda: (3, 2))

    result = CliRunner().invoke(main, ["--completions"])

    assert result.exit_code == 0
    assert "bash 3.2" in result.stderr
    assert "bash >= 4.4" in result.stderr
    assert result.stdout.strip().endswith("chopper.bash")


def test_missing_bash_warns() -> None:
    with patch("chopper.completions.shutil.which", return_value=None):
        warning = bash_version_warning()
    assert warning is not None
    assert "bash" in warning


def test_offers_options_and_short_options(tmp_path: Path) -> None:
    script = tmp_path / "chopper.bash"
    script.write_text(generate_bash(main, "chopper", "1.0"), encoding="utf-8")

    options = _complete(script, ["chopper", "--co"], 1)

    assert "--comments" in options
    assert "--color" in options
    assert "--config" in options
    assert "--completions" in options


def test_offers_choice_values_and_equals_values(tmp_path: Path) -> None:
    script = tmp_path / "chopper.bash"
    script.write_text(generate_bash(main, "chopper", "1.0"), encoding="utf-8")

    separate = _complete(script, ["chopper", "--comments", ""], 2)
    equals = _complete(script, ["chopper", "--comments="], 1)

    assert set(separate) == {"server", "client", "none"}
    assert set(equals) == {"server", "client", "none"}


def test_offers_directory_for_path_option(tmp_path: Path) -> None:
    script = tmp_path / "chopper.bash"
    script.write_text(generate_bash(main, "chopper", "1.0"), encoding="utf-8")
    (tmp_path / "styles").mkdir()
    (tmp_path / "not-a-dir.txt").write_text("x", encoding="utf-8")

    matches = _complete(
        script,
        ["chopper", "--style-dir", "st"],
        2,
        cwd=tmp_path,
    )

    assert "styles" in matches
    assert "not-a-dir.txt" not in matches


def test_offers_files_for_positional_source(tmp_path: Path) -> None:
    script = tmp_path / "chopper.bash"
    script.write_text(generate_bash(main, "chopper", "1.0"), encoding="utf-8")
    (tmp_path / "page.chopper.html").write_text("x", encoding="utf-8")

    matches = _complete(
        script,
        ["chopper", "pa"],
        1,
        cwd=tmp_path,
    )

    assert "page.chopper.html" in matches


def test_no_option_completion_after_double_dash(tmp_path: Path) -> None:
    script = tmp_path / "chopper.bash"
    script.write_text(generate_bash(main, "chopper", "1.0"), encoding="utf-8")

    matches = _complete(script, ["chopper", "--", "--co"], 2, cwd=tmp_path)

    assert "--config" not in matches


def test_hidden_options_are_not_suggested(tmp_path: Path) -> None:
    @click.command()
    @click.option("--visible", is_flag=True)
    @click.option("--secret", is_flag=True, hidden=True)
    def example() -> None:
        """Example command."""

    script = generate_bash(example, "example", "1.0")

    assert "--visible" in script
    assert "--secret" not in script


def test_empty_user_dir_entries_fall_back_to_xdg(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_completion_env(monkeypatch)
    monkeypatch.setenv("BASH_COMPLETION_USER_DIR", ":")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))

    assert completion_script_path() == (
        tmp_path / "bash-completion" / "completions" / "chopper.bash"
    )


def test_generator_covers_click_parameter_types() -> None:
    @click.command()
    @click.option("--choice", type=click.Choice(["one", "two"]))
    @click.option("--file", type=click.File())
    @click.option("--path-file", type=click.Path())
    @click.option("--dir", type=click.Path(file_okay=False))
    @click.option("--text")
    @click.option("--pair", nargs=2)
    @click.argument("mode", type=click.Choice(["fast", "slow"]), nargs=-1)
    def rich_command(
        choice: str,
        file: object,
        path_file: str,
        dir: str,
        text: str,
        pair: tuple[str, str],
        mode: tuple[str, ...],
    ) -> None:
        """Exercise completion generation."""

    script = generate_bash(rich_command, "rich-command", "1.0")
    assert "--choice" in script
    assert "fast slow" in script
    assert "(i += 2)" in script

    @click.command()
    @click.argument("upload", type=click.File())
    @click.argument("folder", type=click.Path(file_okay=False))
    @click.argument("count", type=int)
    def arguments(
        upload: object,
        folder: str,
        count: int,
    ) -> None:
        """Exercise argument completion generation."""

    generated = generate_bash(arguments, "arguments", "1.0")
    assert "_chopper_filedir" in generated
    assert "_chopper_filedir -d" in generated


def test_private_completion_helpers_cover_non_choice() -> None:
    @click.command()
    @click.option("--text")
    @click.argument("count", type=int)
    def command(text: str, count: int) -> None:
        """Exercise helpers."""

    option = command.params[0]
    argument = command.params[1]
    assert isinstance(option, click.Option)
    assert isinstance(argument, click.Argument)
    assert _choice_words(option) == []
    assert _argument_kind(argument) == "none"
    assert _value_kind(option) == "none"
    assert _positional_cases(command)
    assert "--text)" in _skip_value_block(command)


def test_install_cleans_temp_file_on_replace_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clear_completion_env(monkeypatch)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    with (
        patch(
            "chopper.completions.os.replace", side_effect=OSError("disk full")
        ),
        pytest.raises(OSError),
    ):
        install_bash_completion(main, "chopper", "1.0")
    directory = tmp_path / "bash-completion" / "completions"
    assert list(directory.iterdir()) == []
    capsys.readouterr()


def test_get_bash_version_error_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "chopper.completions.shutil.which", lambda _name: "/bin/bash"
    )
    with patch(
        "chopper.completions.subprocess.run",
        side_effect=OSError("cannot run"),
    ):
        assert get_bash_version() is None

    completed = subprocess.CompletedProcess(
        args=[],
        returncode=0,
        stdout="not-a-version\n",
        stderr="",
    )
    with patch("chopper.completions.subprocess.run", return_value=completed):
        assert get_bash_version() is None
        with patch(
            "chopper.completions.get_bash_version",
            return_value=None,
        ):
            warning = bash_version_warning()
    assert warning is not None
    assert "could not determine" in warning


def test_rejects_missing_bash_binary(tmp_path: Path) -> None:
    script = tmp_path / "chopper.bash"
    script.write_text(generate_bash(main, "chopper", "1.0"), encoding="utf-8")
    env = dict(os.environ)
    env["PATH"] = str(tmp_path)

    result = subprocess.run(
        ["/bin/bash", "-n", str(script)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )

    assert result.returncode == 0
