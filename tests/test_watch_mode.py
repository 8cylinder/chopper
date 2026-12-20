"""Tests for watch-mode event handling."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from watchdog.events import DirModifiedEvent, FileModifiedEvent, FileMovedEvent

# Add src to path so we can import chopper modules
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from chopper.chopper import CommentType
from chopper.cli import ChopEventHandler, start_watch_mode


def make_handler(tmp_path: Path) -> tuple[ChopEventHandler, Path, Path]:
    source_dir = tmp_path / "chopper"
    output_dir = tmp_path / "css"
    source_dir.mkdir()
    output_dir.mkdir()
    handler = ChopEventHandler(
        {"style": str(output_dir), "script": "", "chop": ""},
        CommentType.NONE,
        warn=False,
    )
    handler.DEBOUNCE_SECONDS = 0
    return handler, source_dir, output_dir


def test_modified_source_is_processed(tmp_path: Path) -> None:
    handler, source_dir, _output_dir = make_handler(tmp_path)
    source = source_dir / "style.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")

    with patch("chopper.cli.chop", return_value=MagicMock()) as chop_mock:
        handler.on_any_event(FileModifiedEvent(str(source)))

    chop_mock.assert_called_once_with(
        str(source),
        handler.types,
        CommentType.NONE,
        warn=False,
        comment_overrides=None,
    )


def test_atomic_rename_save_processes_destination(tmp_path: Path) -> None:
    handler, source_dir, _output_dir = make_handler(tmp_path)
    temporary = source_dir / "style.chopper.html.tmp"
    source = source_dir / "style.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")

    with patch("chopper.cli.chop", return_value=MagicMock()) as chop_mock:
        handler.on_any_event(FileMovedEvent(str(temporary), str(source)))

    chop_mock.assert_called_once()
    assert chop_mock.call_args.args[0] == str(source)


def test_events_in_output_directories_are_ignored(tmp_path: Path) -> None:
    handler, _source_dir, output_dir = make_handler(tmp_path)
    generated = output_dir / "generated.chopper.html"
    generated.write_text("output", encoding="utf-8")

    with patch("chopper.cli.chop") as chop_mock:
        handler.on_any_event(FileModifiedEvent(str(generated)))

    chop_mock.assert_not_called()


def test_repeated_event_is_debounced(tmp_path: Path) -> None:
    handler, source_dir, _output_dir = make_handler(tmp_path)
    handler.DEBOUNCE_SECONDS = 60
    source = source_dir / "style.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")

    with patch("chopper.cli.chop", return_value=MagicMock()) as chop_mock:
        handler.on_any_event(FileModifiedEvent(str(source)))
        handler.on_any_event(FileModifiedEvent(str(source)))

    chop_mock.assert_called_once()


def test_failure_for_one_event_does_not_escape_handler(tmp_path: Path) -> None:
    handler, source_dir, _output_dir = make_handler(tmp_path)
    source = source_dir / "style.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")

    with (
        patch("chopper.cli.chop", side_effect=RuntimeError("failed")),
        patch("chopper.cli.show_error") as show_error,
    ):
        handler.on_any_event(FileModifiedEvent(str(source)))

    show_error.assert_called_once()
    assert "Watch processing failed" in show_error.call_args.args[2]


def test_directory_and_ignored_events_are_skipped(tmp_path: Path) -> None:
    handler, source_dir, _output_dir = make_handler(tmp_path)
    event = FileModifiedEvent(str(source_dir))
    event.event_type = "opened"
    assert handler._candidate_paths(DirModifiedEvent(str(source_dir))) == []
    assert handler._candidate_paths(event) == []


def test_resolve_error_skips_generated_check(tmp_path: Path) -> None:
    handler, _source_dir, _output_dir = make_handler(tmp_path)
    with patch.object(Path, "resolve", side_effect=OSError("denied")):
        assert handler._is_generated_path(tmp_path / "x.css")


def test_moved_event_with_same_source_and_destination_is_deduplicated(
    tmp_path: Path,
) -> None:
    handler, source_dir, _output_dir = make_handler(tmp_path)
    source = source_dir / "style.chopper.html"
    source.write_text("<style></style>", encoding="utf-8")

    with patch("chopper.cli.chop", return_value=MagicMock()) as chop_mock:
        handler.on_any_event(FileMovedEvent(str(source), str(source)))

    chop_mock.assert_called_once()


def test_watch_mode_stops_cleanly_on_interrupt(tmp_path: Path) -> None:
    observer = MagicMock()
    with (
        patch("chopper.cli.Observer", return_value=observer),
        patch("chopper.cli.time.sleep", side_effect=KeyboardInterrupt),
    ):
        start_watch_mode(str(tmp_path), {}, CommentType.NONE)

    observer.stop.assert_called_once()
    observer.join.assert_called_once()


def test_observer_start_failure_is_reported(tmp_path: Path) -> None:
    observer = MagicMock()
    observer.schedule.side_effect = OSError("cannot watch")
    with (
        patch("chopper.cli.Observer", return_value=observer),
        patch("chopper.cli.show_error") as show_error,
    ):
        start_watch_mode(str(tmp_path), {}, CommentType.NONE)

    show_error.assert_called_once()
    observer.start.assert_not_called()
