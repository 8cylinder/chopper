"""Tests for Rich-based command output."""

import pytest

from chopper.chopper import Action, print_action, show_error, show_warning


def test_action_output_has_no_ansi_when_redirected(
    capsys: pytest.CaptureFixture[str],
) -> None:
    print_action(Action.WRITE, "styles/main.css")

    captured = capsys.readouterr()
    assert "CHOPPER:" in captured.out
    assert "styles/main.css" in captured.out
    assert "\x1b[" not in captured.out
    assert captured.err == ""


def test_dynamic_values_are_not_treated_as_markup(
    capsys: pytest.CaptureFixture[str],
) -> None:
    show_error(Action.WRITE, "a[b].css", "invalid [value] here")
    show_warning("check [this] path")

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "a[b].css" in captured.err
    assert "invalid [value] here" in captured.err
    assert "check [this] path" in captured.err
    assert "\x1b[" not in captured.err
