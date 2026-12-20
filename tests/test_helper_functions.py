"""Unit tests for chopper's filesystem and path helpers."""

import stat
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Add src to path so we can import chopper modules
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from chopper.chopper import (
    DifferenceDecision,
    ParsedData,
    atomic_write_text,
    handle_file_difference,
    resolve_output_path,
    validate_and_resolve_output_path,
)


def make_block(path: str, base_path: str) -> ParsedData:
    return ParsedData(
        path=path,
        file_type="css",
        base_path=base_path,
        source_file="test.chopper.html",
        tag="style",
        start=(1, 0),
        end=(5, 0),
        content="",
        comment_open="",
        comment_close="",
    )


class TestValidateAndResolveOutputPath:
    """Test output path resolution and containment checks."""

    def test_no_path_returns_success_with_none(self) -> None:
        block = make_block("", "/tmp/output")
        is_valid, resolved_path, error_msg = validate_and_resolve_output_path(
            block
        )
        assert is_valid is True
        assert resolved_path is None
        assert error_msg == ""

    def test_valid_simple_path(self, tmp_path: Path) -> None:
        is_valid, resolved, error_msg = resolve_output_path(
            "styles/main.css",
            str(tmp_path),
        )
        assert is_valid is True
        assert resolved == tmp_path / "styles/main.css"
        assert error_msg == ""

    def test_path_traversal_blocked(self, tmp_path: Path) -> None:
        is_valid, resolved, error_msg = resolve_output_path(
            "../../../etc/passwd",
            str(tmp_path),
        )
        assert is_valid is False
        assert resolved is None
        assert "outside allowed directory" in error_msg

    def test_absolute_path_blocked(self, tmp_path: Path) -> None:
        is_valid, resolved, error_msg = resolve_output_path(
            "/etc/passwd",
            str(tmp_path),
        )
        assert is_valid is False
        assert resolved is None
        assert "outside allowed directory" in error_msg

    def test_missing_base_directory_is_rejected(self, tmp_path: Path) -> None:
        is_valid, resolved, error_msg = resolve_output_path(
            "style.css",
            str(tmp_path / "missing"),
        )
        assert is_valid is False
        assert resolved is None
        assert "not a directory" in error_msg

    def test_unconfigured_base_directory_is_rejected(
        self, tmp_path: Path
    ) -> None:
        is_valid, resolved, _ = resolve_output_path("style.css", "")
        assert is_valid is False
        assert resolved is None

    def test_existing_destination_symlink_is_rejected(
        self, tmp_path: Path
    ) -> None:
        outside = tmp_path.parent / "outside.css"
        outside.write_text("do not touch", encoding="utf-8")
        base = tmp_path / "output"
        base.mkdir()
        (base / "style.css").symlink_to(outside)

        is_valid, resolved, error_msg = resolve_output_path(
            "style.css", str(base)
        )
        assert is_valid is False
        assert resolved is None
        assert "symbolic link" in error_msg
        assert outside.read_text(encoding="utf-8") == "do not touch"

    def test_parent_directory_symlink_is_rejected(self, tmp_path: Path) -> None:
        outside_dir = tmp_path / "outside"
        outside_dir.mkdir()
        base = tmp_path / "output"
        base.mkdir()
        (base / "linked").symlink_to(outside_dir, target_is_directory=True)

        is_valid, resolved, error_msg = resolve_output_path(
            "linked/style.css",
            str(base),
        )
        assert is_valid is False
        assert resolved is None
        assert "symbolic link" in error_msg

    def test_dangling_destination_symlink_is_rejected(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "output"
        base.mkdir()
        (base / "style.css").symlink_to(tmp_path / "missing.css")

        is_valid, resolved, error_msg = resolve_output_path(
            "style.css", str(base)
        )
        assert is_valid is False
        assert resolved is None
        assert "symbolic link" in error_msg


class TestAtomicWriteText:
    """Test atomic UTF-8 file replacement."""

    def test_creates_new_file(self, tmp_path: Path) -> None:
        target = tmp_path / "new.txt"
        atomic_write_text(target, "héllo\n")
        assert target.read_text(encoding="utf-8") == "héllo\n"

    def test_replaces_content_and_preserves_mode(self, tmp_path: Path) -> None:
        target = tmp_path / "existing.txt"
        target.write_text("old\n", encoding="utf-8")
        target.chmod(0o640)

        atomic_write_text(target, "new\n")

        assert target.read_text(encoding="utf-8") == "new\n"
        assert stat.S_IMODE(target.stat().st_mode) == 0o640

    def test_failed_replace_leaves_original_and_removes_temp(
        self, tmp_path: Path
    ) -> None:
        target = tmp_path / "existing.txt"
        target.write_text("original\n", encoding="utf-8")

        with (
            patch(
                "chopper.chopper.os.replace", side_effect=OSError("disk full")
            ),
            pytest.raises(OSError),
        ):
            atomic_write_text(target, "replacement\n")

        assert target.read_text(encoding="utf-8") == "original\n"
        assert list(tmp_path.iterdir()) == [target]

    def test_preserves_line_endings(self, tmp_path: Path) -> None:
        target = tmp_path / "source.chopper.html"
        content = "line one\r\nline two\r\n"
        atomic_write_text(target, content)
        assert target.read_bytes() == content.encode("utf-8")


def _block_for_difference() -> ParsedData:
    return ParsedData(
        path="test.css",
        file_type="css",
        base_path="/tmp",
        source_file="/tmp/test.chopper.html",
        tag="style",
        start=(1, 0),
        end=(5, 0),
        content="",
        comment_open="",
        comment_close="",
    )


def _run_difference(warn: bool, update: bool) -> DifferenceDecision:
    with (
        patch("chopper.chopper.show_error"),
        patch("chopper.chopper.show_diff"),
        patch("chopper.chopper.remove_common_path") as remove_path,
    ):
        remove_path.return_value = (
            Path("test.css"),
            Path("test.chopper.html"),
        )
        return handle_file_difference(
            block=_block_for_difference(),
            content="new content",
            current_contents="old content",
            partial=Path("/tmp/test.css"),
            warn=warn,
            update=update,
        )


class TestHandleFileDifference:
    """Test decisions made when a destination differs from its source."""

    def test_no_warn_mode_returns_write_and_success(self) -> None:
        decision = _run_difference(False, False)
        assert decision.written is True
        assert decision.result.status.value == "success"
        assert decision.source_updated is False

    def test_warn_mode_without_update(self) -> None:
        decision = _run_difference(True, False)
        assert decision.written is False
        assert not decision.result
        assert decision.source_updated is False

    def test_warn_and_update_user_accepts(self) -> None:
        with (
            patch("chopper.chopper.prompt_for_update", return_value="y"),
            patch("chopper.chopper.update_chopper_section", return_value=True),
        ):
            decision = _run_difference(True, True)
        assert decision.written is False
        assert decision.result.status.value == "success"
        assert decision.source_updated is True

    def test_warn_and_update_user_declines(self) -> None:
        with patch("chopper.chopper.prompt_for_update", return_value="n"):
            decision = _run_difference(True, True)
        assert decision.written is False
        assert not decision.result
        assert decision.source_updated is False

    def test_warn_and_update_section_fails(self) -> None:
        with (
            patch("chopper.chopper.prompt_for_update", return_value="y"),
            patch("chopper.chopper.update_chopper_section", return_value=False),
        ):
            decision = _run_difference(True, True)
        assert decision.written is False
        assert decision.result.status.value == "error"
        assert decision.source_updated is False

    def test_warn_and_update_user_cancels(self) -> None:
        from chopper.chopper import (
            OperationCancelled as CurrentOperationCancelled,
        )

        with (
            patch("chopper.chopper.prompt_for_update", return_value="c"),
            pytest.raises(CurrentOperationCancelled),
        ):
            _run_difference(True, True)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
