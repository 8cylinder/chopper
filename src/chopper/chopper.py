import difflib
import errno
import os
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from html.parser import HTMLParser
from pathlib import Path
from textwrap import dedent
from typing import NamedTuple

import click
from dotenv import dotenv_values
from rich.markup import escape
from typing_extensions import override

from .constants import (
    CHOPPER_FILE_EXTENSION,
    COMMENT_CLIENT_STYLES,
    COMMENT_SERVER_STYLES,
    CONFIG_FILE_NAMES,
    MAX_CONFIG_SEARCH_DEPTH,
    TREE_BRANCH,
    TREE_LAST,
    TREE_PIPE,
    Comment,
)
from .output import console, error_console

TEXT_ENCODING = "utf-8"


def resolve_output_path(
    file_path: str,
    base_path: str,
) -> tuple[bool, Path | None, str]:
    """Resolve a file path within a configured output directory.

    Paths are resolved lexically before checking containment so that parent
    references cannot escape the configured directory. Existing symbolic links
    below the base directory are rejected.
    """
    if not file_path:
        return False, None, "Empty output path"
    if not base_path:
        return False, None, "Output directory is not configured"

    try:
        try:
            base_resolved = Path(base_path).resolve(strict=True)
        except FileNotFoundError:
            return (
                False,
                None,
                "Output base is not a directory or does not exist",
            )
        if not base_resolved.is_dir():
            return False, None, "Output path is not a directory"

        normalized_path = file_path.replace("\\", "/")
        requested = Path(normalized_path)
        if requested.is_absolute():
            return (
                False,
                None,
                f"Path '{file_path}' is outside allowed directory",
            )

        normalized = Path(os.path.normpath(base_resolved / requested))
        try:
            relative = normalized.relative_to(base_resolved)
        except ValueError:
            return (
                False,
                None,
                f"Path '{file_path}' is outside allowed directory",
            )

        current = base_resolved
        for part in relative.parts:
            current /= part
            if current.is_symlink():
                return (
                    False,
                    None,
                    f"Path '{file_path}' may not use symbolic links",
                )
    except (ValueError, OSError):
        return False, None, f"Invalid output path '{file_path}'"

    return True, normalized, ""


def validate_output_path(file_path: str, base_path: str) -> tuple[bool, str]:
    """Validate that an output path stays within its base directory."""
    is_valid, _resolved, error_msg = resolve_output_path(file_path, base_path)
    return is_valid, error_msg


def find_file_upwards(
    start_dir: Path,
    target_files: list[str] | None = None,
    max_depth: int = MAX_CONFIG_SEARCH_DEPTH,
) -> Path | None:
    """Find config file by searching upwards from current directory.

    Args:
        start_dir: Directory to start search from
        target_files: List of filenames to search for (defaults to
        CONFIG_FILE_NAMES)
        max_depth: Maximum number of directories to search upward

    Returns:
        Path to found config file, or None if not found
    """
    if target_files is None:
        target_files = CONFIG_FILE_NAMES

    current_dir = start_dir.resolve()
    depth = 0

    while current_dir != current_dir.parent and depth < max_depth:
        for target_file in target_files:
            target_path = current_dir / target_file
            # Only return regular files, not directories or special files
            if target_path.exists() and target_path.is_file():
                return target_path
        current_dir = current_dir.parent
        depth += 1
    return None


# Config loading moved to after function definitions
# Constants now imported from constants.py


class Action(Enum):
    CHOP = "Chop"
    WRITE = "Write"
    NEW = "New"
    DIR = "Mkdir"
    MISSMATCH = "Files differ"
    UNCHANGED = "File unchanged"
    DOES_NOT_EXIST = "Does not exist"


class ChopStatus(Enum):
    SUCCESS = "success"
    DIFFERENCES = "differences"
    ERROR = "error"


@dataclass(frozen=True)
class ChopResult:
    status: ChopStatus

    def __bool__(self) -> bool:
        return self.status is ChopStatus.SUCCESS


SUCCESS = ChopResult(ChopStatus.SUCCESS)
DIFFERENCES = ChopResult(ChopStatus.DIFFERENCES)
ERROR = ChopResult(ChopStatus.ERROR)


def worse_result(first: ChopResult, second: ChopResult) -> ChopResult:
    """Combine two operation results, preserving errors over differences."""
    if ChopStatus.ERROR in (first.status, second.status):
        return ERROR
    if ChopStatus.DIFFERENCES in (first.status, second.status):
        return DIFFERENCES
    return SUCCESS


@dataclass(frozen=True)
class DifferenceDecision:
    written: bool
    result: ChopResult
    source_updated: bool = False


class OperationCancelled(Exception):
    """Raised when the user cancels an interactive update."""


class Chopped(NamedTuple):
    action: Action
    dest_file: Path
    msg: str | None = None
    diff: str | None = None


@dataclass
class ChopperLog:
    source: Path
    chopped: list[Chopped] = field(default_factory=list)


class CommentType(Enum):
    SERVER = "server"
    CLIENT = "client"
    NONE = "none"


# Aliases for backward compatibility
comment_cs_styles = COMMENT_CLIENT_STYLES
comment_ss_styles = COMMENT_SERVER_STYLES


def print_action(
    action: Action,
    filename: str | Path,
    last: bool = False,
) -> None:
    """Output information about the action taken by chopper."""
    tree: str = ""
    date: str = ""
    if action == Action.CHOP:
        now = datetime.now().isoformat(timespec="seconds", sep=",")
        date = f"  [bright_black]{escape(now)}[/]"
    else:
        tree = TREE_LAST if last else TREE_BRANCH
    console.print(
        f"[bold magenta]CHOPPER:[/] {tree}[bright_green]{escape(action.value)}[/]"
        f"  [bright_blue]{escape(str(filename))}[/]{date}",
        highlight=False,
        soft_wrap=True,
    )


def show_error(action: Action, filename: str | Path, msg: str) -> None:
    error_console.print(
        f"[bold white on red]CHOPPER:[/] {TREE_BRANCH}"
        f"[bold white on red]{escape(action.value)}[/] {escape(msg)} "
        f"[bright_blue]{escape(str(filename))}[/]",
        highlight=False,
        soft_wrap=True,
    )


def show_warning(msg: str) -> None:
    error_console.print(
        f"[bold yellow]CHOPPER:[/] {TREE_PIPE}[yellow]{escape(msg)}[/]",
        highlight=False,
        soft_wrap=True,
    )


# Load configuration files securely
chopper_confs = [
    ".chopper",
    "chopper.conf",
    ".env.chopper",
    ".env",
]
# Don't print the config message for informational commands.
QUIET_ARGS = {
    "--version",
    "-V",
    "--config",
    "--completions",
    "--help",
    "-h",
}
show_config_message = not any(arg in QUIET_ARGS for arg in sys.argv)


def load_config_file(path: Path) -> list[str]:
    """Load only CHOPPER_* values without overriding the process environment."""
    values = dotenv_values(path, encoding=TEXT_ENCODING)
    loaded: list[str] = []
    for key, value in values.items():
        if value is None or not key.startswith("CHOPPER_"):
            continue
        if key in os.environ:
            continue
        os.environ[key] = value
        loaded.append(key)
    return loaded


if dot_env := find_file_upwards(Path.cwd(), chopper_confs):
    try:
        loaded_keys = load_config_file(dot_env)
        if loaded_keys and show_config_message:
            console.print(
                f"Using environment vars from: {escape(str(dot_env))}",
                highlight=False,
                soft_wrap=True,
            )
    except (OSError, UnicodeError, ValueError) as error:
        show_warning(f"Failed to load config file {dot_env}: {error}")


def get_chopper_file_pattern() -> str:
    """Get the chopper file pattern from environment variable or default.

    Returns:
        File pattern string, defaults to CHOPPER_FILE_EXTENSION if not set
        or if environment variable is empty.
    """
    pattern = os.environ.get("CHOPPER_FILE_PATTERN", CHOPPER_FILE_EXTENSION)
    if not pattern:  # Handle empty string case
        pattern = CHOPPER_FILE_EXTENSION
    return pattern


# Dynamic alias that respects environment configuration
CHOPPER_NAME = get_chopper_file_pattern()


@dataclass
class ParsedData:
    path: str
    file_type: str
    base_path: str
    source_file: str
    tag: str
    start: tuple[int, ...]
    end: tuple[int, int]
    content: str
    comment_open: str
    comment_close: str
    resolved_dest: Path | None = None


@dataclass
class _OpenBlock:
    tag: str
    path: str
    start: tuple[int, int]


class ChopperParser(HTMLParser):
    """HTML parser that extracts script, style, and chop sections."""

    def __init__(self) -> None:
        """Initialize parser with instance variables to avoid shared state."""
        super().__init__()
        self.tags: list[str] = ["style", "script", "chop", "chopper"]
        self.parsed_data: list[ParsedData] = []
        self.errors: list[str] = []
        self._open_block: _OpenBlock | None = None
        self._ignored_depth = 0

    def _get_file_type(self, path: str) -> str:
        """Determine file type from path, handling compound extensions.

        Args:
            path: File path to analyze

        Returns:
            File type string (e.g., 'js', 'css', 'antlers' for .antlers.html)
        """
        if not path:
            return ""
        p = Path(path)
        # Check for compound extensions like .antlers.html
        if p.name.endswith(".antlers.html"):
            return "antlers"
        # Default to standard suffix
        return p.suffix[1:] if p.suffix else ""

    def _start_position(self) -> tuple[int, int]:
        start_tag = self.get_starttag_text()
        line, column = self.getpos()
        if start_tag is None:
            return line, column
        for character in start_tag:
            if character == "\n":
                line += 1
                column = 0
            else:
                column += 1
        return line, column

    @override
    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag not in self.tags:
            return

        file_values = [value for name, value in attrs if name == "chopper:file"]
        if self._open_block is not None:
            self._ignored_depth += 1
            if file_values:
                line, _column = self.getpos()
                self.errors.append(
                    f"Nested chopper block at line {line} is not supported"
                )
            return

        if not file_values:
            return
        if len(file_values) > 1:
            line, _column = self.getpos()
            self.errors.append(
                f"Duplicate chopper:file attribute at line {line}"
            )
            return

        self._open_block = _OpenBlock(
            tag=tag,
            path=file_values[0] or "",
            start=self._start_position(),
        )

    @override
    def handle_endtag(self, tag: str) -> None:
        if tag not in self.tags or self._open_block is None:
            return

        if self._ignored_depth:
            self._ignored_depth -= 1
            return

        block = self._open_block
        self._open_block = None
        if tag != block.tag:
            line, _column = self.getpos()
            self.errors.append(
                f"Mismatched closing tag </{tag}> at line {line}; "
                f"expected </{block.tag}>"
            )
            return

        self.parsed_data.append(
            ParsedData(
                path=block.path,
                file_type=self._get_file_type(block.path),
                base_path="",
                source_file="",
                tag=block.tag,
                start=block.start,
                end=self.getpos(),
                content="",
                comment_open="",
                comment_close="",
            )
        )

    def finish(self) -> None:
        """Check for blocks left open at the end of the document."""
        if self._open_block is not None:
            line, _column = self.getpos()
            self.errors.append(
                f"Unclosed <{self._open_block.tag}> block at end of file "
                f"(last line {line})"
            )
            self._open_block = None


def find_chopper_files(source: Path) -> list[str]:
    """Find all the chopper files in the source directory."""
    if not source.exists():
        raise FileNotFoundError(
            errno.ENOENT, os.strerror(errno.ENOENT), str(source)
        )

    if not source.is_dir():
        raise NotADirectoryError(
            errno.ENOTDIR, os.strerror(errno.ENOTDIR), str(source)
        )

    chopper_files = []

    for root, dirs, files in os.walk(source):
        for filename in files:
            if filename.endswith(CHOPPER_NAME):
                full_path = Path(root, filename)
                try:
                    # Skip symlinks - they may be used by editors for backup
                    # files
                    if not full_path.is_symlink():
                        chopper_files.append(str(full_path))
                except FileNotFoundError:
                    # ignore broken symlinks which are used by Emacs to store
                    # backup files
                    continue

    return chopper_files


def strip_chopper_comment(
    content: str,
    source_file: str,
    dest_file: str,
    comment_overrides: dict[str, Comment] | None = None,
) -> str:
    """Remove the chopper-generated comment from file content.

    When chopper writes files with comments enabled, it prepends a comment
    like "/* source.chopper.html -> dest.css */". This function removes
    that comment so it's not written back to the chopper file during update.

    Args:
        content: File content that may contain a chopper comment
        source_file: Source chopper file path (used in comment)
        dest_file: Destination file path (used in comment)
        comment_overrides: Custom comment styles to also check

    Returns:
        Content with the chopper comment removed
    """
    # Build the comment pattern: \n{comment}\n\n at start of content
    # The comment format is: {open}{source} -> {dest}{close}
    # We need to check all possible comment styles
    all_comment_styles = set(COMMENT_CLIENT_STYLES.values()) | set(
        COMMENT_SERVER_STYLES.values()
    )
    if comment_overrides is not None:
        all_comment_styles |= set(comment_overrides.values())

    for style in all_comment_styles:
        if not style.open and not style.close:
            continue  # Skip "none" style

        comment_line = f"{style.open}{source_file} -> {dest_file}{style.close}"
        comment_prefix = f"\n{comment_line}\n\n"

        if content.startswith(comment_prefix):
            return content[len(comment_prefix) :]

    return content


def normalize_newlines(text: str) -> str:
    """Convert text to LF line endings for processing."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def detect_newline(text: str) -> str:
    """Return the line-ending style used by text."""
    if "\r\n" in text:
        return "\r\n"
    if "\r" in text:
        return "\r"
    return "\n"


def apply_newline_style(text: str, newline: str) -> str:
    """Convert LF-normalized text to the requested line-ending style."""
    return text.replace("\n", newline)


def read_text_file(path: Path) -> str:
    """Read a UTF-8 text file without changing its line endings."""
    with path.open("r", encoding=TEXT_ENCODING, newline="") as file:
        return file.read()


def _default_file_mode() -> int:
    current_umask = os.umask(0)
    os.umask(current_umask)
    return 0o666 & ~current_umask


def atomic_write_text(path: Path, content: str) -> None:
    """Atomically replace a UTF-8 text file in its destination directory."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = (
        stat.S_IMODE(path.stat().st_mode)
        if path.exists()
        else _default_file_mode()
    )
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(
            descriptor,
            "w",
            encoding=TEXT_ENCODING,
            newline="",
        ) as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary_path, mode)
        os.replace(temporary_path, path)
    except BaseException:
        if temporary_path.exists():
            temporary_path.unlink()
        raise


def _position_to_index(text: str, position: tuple[int, ...]) -> int:
    """Convert an HTMLParser line and column position to a text index."""
    line_number, column = position[0], position[1]
    lines = text.splitlines(keepends=True)
    if line_number < 1 or line_number > len(lines):
        raise ValueError("Position is outside the source text")
    line = lines[line_number - 1]
    line_length = len(line.removesuffix("\n").removesuffix("\r"))
    if column < 0 or column > line_length:
        raise ValueError("Column is outside the source line")
    return sum(len(item) for item in lines[: line_number - 1]) + column


def update_chopper_section(
    source_file: Path,
    block: ParsedData,
    new_content: str,
    comment_overrides: dict[str, Comment] | None = None,
) -> bool:
    """Update specific section in chopper file using parser position data.

    Args:
        source_file: Path to the .chopper.html file
        block: ParsedData object with position information
        new_content: New content to insert (from destination file)
        comment_overrides: Custom comment styles per file type

    Returns:
        bool: True if update successful, False if error
    """
    # Strip any chopper-generated comment from the content
    dest_path = Path(block.base_path) / block.path
    new_content = normalize_newlines(new_content)
    new_content = strip_chopper_comment(
        new_content,
        str(source_file),
        str(dest_path),
        comment_overrides=comment_overrides,
    )

    original_raw = read_text_file(source_file)
    source_newline = detect_newline(original_raw)
    original_content = normalize_newlines(original_raw)
    try:
        start_index = _position_to_index(original_content, block.start)
        end_index = _position_to_index(original_content, block.end)
    except ValueError as error:
        show_error(
            Action.WRITE, str(source_file), f"Could not update source: {error}"
        )
        return False
    if end_index < start_index:
        show_error(
            Action.WRITE,
            str(source_file),
            "Could not update source: invalid block positions",
        )
        return False

    before_section = original_content[:start_index]
    after_section = original_content[end_index:]
    old_section = original_content[start_index:end_index]
    closing_indent = ""
    last_newline = old_section.rfind("\n")
    if last_newline != -1:
        trailing = old_section[last_newline + 1 :]
        if not trailing.strip():
            closing_indent = trailing

    indent = os.environ.get("CHOPPER_INDENT", "  ") or "  "
    content_lines = new_content.rstrip().splitlines()
    formatted_lines: list[str] = []
    for line in content_lines:
        if line.strip():
            formatted_lines.append(f"{indent}{line}\n")
        else:
            formatted_lines.append("\n")

    replacement = "\n" + "".join(formatted_lines) + closing_indent
    updated_content = before_section + replacement + after_section
    updated_content = apply_newline_style(updated_content, source_newline)
    try:
        atomic_write_text(source_file, updated_content)
    except (OSError, UnicodeError) as error:
        show_error(
            Action.WRITE, str(source_file), f"Could not update source: {error}"
        )
        return False

    return True


def _parse_source(source_html: str) -> tuple[list[ParsedData], list[str]]:
    parser = ChopperParser()
    parser.feed(source_html)
    parser.close()
    parser.finish()
    return parser.parsed_data, parser.errors


def _prepare_blocks(
    data: list[ParsedData],
    source: str,
    source_html: str,
    types: dict[str, str],
    comments: CommentType,
    source_relative: str,
    comment_overrides: dict[str, Comment] | None,
) -> bool:
    """Validate and populate every block before any destination is written."""
    source_html_split = source_html.splitlines()
    destinations: set[Path] = set()
    for block in data:
        block_type = "chop" if block.tag == "chopper" else block.tag
        block.base_path = types.get(block_type, "")
        block.source_file = source
        block.content = extract_block(block.start, block.end, source_html_split)

        if not block.path:
            continue

        is_valid, resolved, error_msg = resolve_output_path(
            block.path,
            block.base_path,
        )
        if not is_valid or resolved is None:
            show_error(Action.WRITE, source, error_msg)
            return False
        if resolved in destinations:
            show_error(
                Action.WRITE,
                source,
                f'Multiple blocks target the same destination: "{block.path}"',
            )
            return False
        destinations.add(resolved)
        block.resolved_dest = resolved

        if "{" in block.path:
            show_warning(f'Magic vars no longer work: "{block.path}".')

        if comments in (CommentType.CLIENT, CommentType.SERVER):
            if (
                comment_overrides is not None
                and block.file_type in comment_overrides
            ):
                comment_style = comment_overrides.get(block.file_type)
            elif comments == CommentType.CLIENT:
                comment_style = comment_cs_styles.get(block.file_type)
            else:
                comment_style = comment_ss_styles.get(block.file_type)

            if comment_style is None:
                show_warning(
                    f'No comment style for "{block.file_type}"; omitting comment.'
                )
                continue

            try:
                dest_relative = resolved.relative_to(Path.cwd())
            except ValueError:
                dest_relative = resolved
            comment_line = (
                f"{comment_style.open}{source_relative} -> "
                f"{dest_relative}{comment_style.close}"
            )
            block.content = f"\n{comment_line}\n\n{block.content}"

    return True


def chop(
    source: str,
    types: dict[str, str],
    comments: CommentType,
    warn: bool = False,
    update: bool = False,
    comment_overrides: dict[str, Comment] | None = None,
) -> ChopResult:
    """Chop up the source file into the blocks defined by the chopper tags."""
    source_path = Path(source)
    if source_path.is_symlink():
        show_error(
            Action.CHOP, source, "Source file may not be a symbolic link."
        )
        return ERROR

    try:
        source_relative = str(source_path.relative_to(Path.cwd()))
    except ValueError:
        source_relative = source
    print_action(Action.CHOP, source_relative)
    log = ChopperLog(source_path)

    try:
        raw_source = read_text_file(source_path)
    except UnicodeDecodeError:
        show_error(Action.CHOP, source, "File is not a valid UTF-8 file.")
        return ERROR
    except OSError as error:
        show_error(Action.CHOP, source, f"Could not read source: {error}")
        return ERROR

    source_html = normalize_newlines(raw_source)
    data, parse_errors = _parse_source(source_html)
    if parse_errors:
        for error in parse_errors:
            show_error(Action.CHOP, source, error)
        return ERROR
    if not _prepare_blocks(
        data,
        source,
        source_html,
        types,
        comments,
        source_relative,
        comment_overrides,
    ):
        return ERROR

    overall = SUCCESS
    i = 0
    while i < len(data):
        block = data[i]
        last = i == len(data) - 1
        block_result, source_updated = write_chopped_block(
            block,
            log,
            warn,
            update,
            last,
            comment_overrides=comment_overrides,
        )
        overall = worse_result(overall, block_result)

        if source_updated:
            try:
                raw_source = read_text_file(source_path)
            except UnicodeDecodeError:
                show_error(
                    Action.CHOP,
                    source,
                    "File is not a valid UTF-8 file after update.",
                )
                return ERROR
            except OSError as error:
                show_error(
                    Action.CHOP, source, f"Could not read source: {error}"
                )
                return ERROR

            source_html = normalize_newlines(raw_source)
            data, parse_errors = _parse_source(source_html)
            if parse_errors:
                for error in parse_errors:
                    show_error(Action.CHOP, source, error)
                return ERROR
            if not _prepare_blocks(
                data,
                source,
                source_html,
                types,
                comments,
                source_relative,
                comment_overrides,
            ):
                return ERROR
            i += 1
            continue

        i += 1

    return overall


def extract_block(
    start: tuple[int, ...],
    end: tuple[int, int],
    source_html: list[str],
) -> str:
    """Extract the block of code from the source.

    Extract from the end of the start tag to the start of the end tag."""

    start_line: int = start[0] - 1
    start_char: int = start[1]
    end_line: int = end[0]
    end_char: int = end[1]

    extracted: list[str] = source_html[start_line:end_line]

    if len(extracted) == 1:
        extracted[0] = extracted[0][start_char:end_char]
    else:
        extracted[0] = extracted[0][start_char:]
        extracted[-1] = extracted[-1][:end_char]
    extracted_rendered = "\n".join(extracted)
    extracted_rendered = dedent(extracted_rendered)
    extracted_rendered = extracted_rendered.strip()
    extracted_rendered = f"{extracted_rendered}\n"

    return extracted_rendered


def ensure_parent_directory_exists(file_path: Path) -> bool:
    """Create parent directory for file if it doesn't exist.

    Args:
        file_path: Path to the file whose parent should be created

    Returns:
        True if directory exists or was created successfully, False on error
    """
    if not file_path.parent.exists():
        try:
            file_path.parent.mkdir(parents=True, exist_ok=True)
            print_action(Action.DIR, file_path.parent)
            return True
        except OSError as e:
            show_error(
                Action.DIR,
                str(file_path.parent),
                f"Cannot create directory: {e}",
            )
            return False
    return True


def validate_and_resolve_output_path(
    block: ParsedData,
) -> tuple[bool, Path | None, str]:
    """Validate block has valid output path and resolve it.

    Args:
        block: ParsedData containing path and base_path

    Returns:
        Tuple of (is_valid, resolved_path, error_message)
    """
    if not block.path:
        return True, None, ""

    return resolve_output_path(block.path, block.base_path)


def write_chopped_block(
    block: ParsedData,
    log: ChopperLog,
    warn: bool = False,
    update: bool = False,
    last: bool = False,
    comment_overrides: dict[str, Comment] | None = None,
) -> tuple[ChopResult, bool]:
    """Create or update the file specified in the chopper:file attribute."""
    content = block.content

    # Handle blocks with no destination path
    if not block.path:
        print_action(Action.UNCHANGED, "No destination defined", last=False)
        log.chopped.append(
            Chopped(Action.UNCHANGED, Path(""), msg="No destination defined")
        )
        return SUCCESS, False

    partial_file = block.resolved_dest
    if partial_file is None:
        is_valid, partial_file, error_msg = validate_and_resolve_output_path(
            block
        )
        if not is_valid or partial_file is None:
            show_error(Action.WRITE, block.source_file, error_msg)
            log.chopped.append(
                Chopped(Action.MISSMATCH, Path(block.path), error_msg)
            )
            return ERROR, False

    exists = partial_file.exists()
    if not exists:
        if warn:
            print_action(Action.DOES_NOT_EXIST, partial_file, last=last)
            return DIFFERENCES, False
        if partial_file.is_dir():
            show_error(
                Action.WRITE,
                block.source_file,
                f"Destination is a directory: {partial_file}",
            )
            return ERROR, False
        if not ensure_parent_directory_exists(partial_file):
            return ERROR, False
        try:
            atomic_write_text(partial_file, content)
        except (OSError, UnicodeError) as error:
            show_error(
                Action.WRITE, block.source_file, f"Write failed: {error}"
            )
            return ERROR, False
        print_action(Action.NEW, partial_file, last=last)
        return SUCCESS, False

    if partial_file.is_dir():
        show_error(
            Action.WRITE,
            block.source_file,
            f"Destination is a directory: {partial_file}",
        )
        return ERROR, False

    try:
        current_contents = normalize_newlines(read_text_file(partial_file))
    except UnicodeDecodeError:
        show_error(
            Action.WRITE,
            partial_file,
            "Destination file is not a valid UTF-8 file.",
        )
        return ERROR, False
    except OSError as error:
        show_error(
            Action.WRITE, partial_file, f"Could not read destination: {error}"
        )
        return ERROR, False

    if current_contents == content:
        print_action(Action.UNCHANGED, partial_file, last=last)
        return SUCCESS, False

    decision = handle_file_difference(
        block,
        content,
        current_contents,
        partial_file,
        warn,
        update,
        comment_overrides=comment_overrides,
    )
    if decision.written:
        try:
            atomic_write_text(partial_file, content)
        except (OSError, UnicodeError) as error:
            show_error(
                Action.WRITE, block.source_file, f"Write failed: {error}"
            )
            return ERROR, False
        print_action(Action.WRITE, partial_file, last=last)
        return SUCCESS, False
    return decision.result, decision.source_updated


def prompt_for_update() -> str:
    """Prompt user to update chopper file with destination changes.

    Returns:
        User choice: 'y', 'n', or 'c'
    """
    choice: str = click.prompt(
        "Update chopper file?",
        type=click.Choice(["y", "n", "c"], case_sensitive=False),
    )
    return choice


def handle_file_difference(
    block: ParsedData,
    content: str,
    current_contents: str,
    partial: Path,
    warn: bool,
    update: bool,
    comment_overrides: dict[str, Comment] | None = None,
) -> DifferenceDecision:
    """Handle a destination that differs from the extracted content."""
    if not warn:
        return DifferenceDecision(True, SUCCESS)

    show_error(Action.WRITE, str(partial), "File contents differ")
    a = partial.absolute()
    b = Path(block.source_file).absolute()
    a, b = remove_common_path(a, b, prefix="…")
    show_diff(content, current_contents, str(a), str(b))

    if update:
        choice = prompt_for_update()
        if choice == "y":
            if update_chopper_section(
                Path(block.source_file),
                block,
                current_contents,
                comment_overrides=comment_overrides,
            ):
                return DifferenceDecision(False, SUCCESS, source_updated=True)
            return DifferenceDecision(False, ERROR)
        if choice == "c":
            raise OperationCancelled

    return DifferenceDecision(False, DIFFERENCES)


def remove_common_path(a: Path, b: Path, prefix: str = "") -> tuple[Path, Path]:
    """Remove the common path from the two paths."""
    common = Path(os.path.commonpath([str(a), str(b)]))
    a_parts = a.parts[len(common.parts) :]
    b_parts = b.parts[len(common.parts) :]
    a = Path(prefix, *a_parts)
    b = Path(prefix, *b_parts)
    return a, b


def show_diff(a: str, b: str, fname_a: str, fname_b: str) -> None:
    a_split = a.splitlines()
    b_split = b.splitlines()
    context = 3
    diff = difflib.unified_diff(
        a_split, b_split, tofile=fname_a, fromfile=fname_b, n=context
    )
    prefix = "[yellow]         │ [/]"
    console.print(prefix, highlight=False, soft_wrap=True)
    for line in diff:
        escaped_line = escape(line)
        # header
        if line.startswith("+++"):
            console.print(
                f"{prefix}[bright_green]{escaped_line}[/]",
                end="",
                highlight=False,
                soft_wrap=True,
            )
        elif line.startswith("---"):
            console.print(
                f"{prefix}[bright_red]{escaped_line}[/]",
                end="",
                highlight=False,
                soft_wrap=True,
            )
        elif line.startswith("@@"):
            console.print(
                f"{prefix}[bold underline bright_white]{escaped_line}[/]",
                end="",
                highlight=False,
                soft_wrap=True,
            )
        # diff
        elif line.startswith("+"):
            console.print(
                f"{prefix}[bright_green]{escaped_line}[/]",
                highlight=False,
                soft_wrap=True,
            )
        elif line.startswith("-"):
            console.print(
                f"{prefix}[bright_red]{escaped_line}[/]",
                highlight=False,
                soft_wrap=True,
            )
        else:
            console.print(
                f"{prefix}[bright_black]{escaped_line}[/]",
                highlight=False,
                soft_wrap=True,
            )
    console.print(prefix, highlight=False, soft_wrap=True)
