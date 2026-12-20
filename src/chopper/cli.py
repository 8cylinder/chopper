import importlib.metadata
import os
import sys
import time
from pathlib import Path
from typing import Any

import click
from rich.markup import escape
from typing_extensions import override
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from .chopper import (
    CHOPPER_NAME,
    SUCCESS,
    Action,
    ChopResult,
    ChopStatus,
    CommentType,
    OperationCancelled,
    chop,
    find_chopper_files,
    find_file_upwards,
    show_error,
    worse_result,
)
from .completions import (
    bash_version_warning,
    install_bash_completion,
    print_install_message,
)
from .constants import CONFIG_FILE_NAMES, Comment, parse_comment_overrides
from .output import configure_output, console, error_console


class _HelpOptions:
    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        context_settings = dict(kwargs.pop("context_settings", {}) or {})
        context_settings.setdefault("help_option_names", ["-h", "--help"])
        super().__init__(
            *args,
            context_settings=context_settings,  # ty: ignore[unknown-argument]
            **kwargs,
        )


class AppCommand(_HelpOptions, click.Command):
    """Click command with consistent help options."""


def print_debug_info(
    locals_dict: dict[str, str | bool | Path | CommentType],
) -> None:
    """Print debug information about locals and environment variables."""
    console.print()
    console.print("[bold]Locals:[/]")
    for key, value in locals_dict.items():
        console.print(
            f"{escape(key):10} {escape(str(value))}",
            highlight=False,
            soft_wrap=True,
        )
    console.print()
    console.print("[bold]Environment variables:[/]")
    for key, value in os.environ.items():
        if key.startswith("CHOPPER_"):
            console.print(
                f"{escape(key):20}{escape(value)}",
                highlight=False,
                soft_wrap=True,
            )
    console.print()


def validate_command_flags(update: bool, warn: bool, watch: bool) -> None:
    """Validate flag combinations and exit if invalid.

    Raises:
        SystemExit: If flag combination is invalid
    """
    if update and not warn:
        error_console.print("[red]Error: --update requires --warn flag[/]")
        sys.exit(1)

    if update and watch:
        error_console.print(
            "[red]Error: --update cannot be used with --watch[/]"
        )
        sys.exit(1)


def print_config_path(
    ctx: click.Context, param: click.Parameter, value: bool
) -> None:
    """Print the discovered configuration file path and exit."""
    if not value or ctx.resilient_parsing:
        return

    config = find_file_upwards(Path.cwd(), CONFIG_FILE_NAMES)
    if config is None:
        searched = ", ".join(CONFIG_FILE_NAMES)
        raise click.ClickException(
            "No configuration file found "
            f"(searched upward from {Path.cwd()} for: {searched})"
        )

    click.echo(str(config))
    ctx.exit()


def install_completions(
    ctx: click.Context, param: click.Parameter, value: bool
) -> None:
    """Write the bash completion script and exit."""
    if not value or ctx.resilient_parsing:
        return

    try:
        path = install_bash_completion(
            ctx.command,
            ctx.info_name or "chopper",
            importlib.metadata.version("chopper"),
        )
    except OSError as exc:
        raise click.ClickException(
            f"Could not write completion script: {exc}"
        ) from exc

    print_install_message(path)

    warning = bash_version_warning()
    if warning is not None:
        click.echo(warning, err=True)

    ctx.exit()


def get_chopper_files(source_path: Path) -> list[str]:
    """Get list of chopper files from source path.

    Args:
        source_path: Path to file or directory containing chopper files

    Returns:
        List of chopper file paths

    Raises:
        SystemExit: If source path doesn't exist
    """
    if source_path.exists():
        if source_path.is_dir():
            return find_chopper_files(source_path)
        else:
            return [str(source_path)]
    else:
        show_error(Action.CHOP, str(source_path), "No such file or directory:")
        sys.exit(1)


def process_files(
    chopper_files: list[str],
    types: dict[str, str],
    comments: CommentType,
    warn: bool,
    update: bool,
    comment_overrides: dict[str, Comment] | None = None,
) -> ChopResult:
    """Process all chopper files and combine their outcomes."""
    overall: ChopResult = SUCCESS
    for source_file in chopper_files:
        result = chop(
            source_file,
            types,
            comments,
            warn=warn,
            update=update,
            comment_overrides=comment_overrides,
        )
        overall = worse_result(overall, result)
    return overall


def start_watch_mode(
    source: str,
    types: dict[str, str],
    comments: CommentType,
    comment_overrides: dict[str, Comment] | None = None,
) -> None:
    """Start watch mode to monitor directory for changes.

    Args:
        source: Source directory to watch
        types: Dictionary mapping type names to output directories
        comments: Comment style to use
        comment_overrides: Custom comment styles per file type
    """
    event_handler = ChopEventHandler(
        types,
        comments,
        warn=False,
        comment_overrides=comment_overrides,
    )
    observer = Observer()
    try:
        observer.schedule(event_handler, path=source, recursive=True)
        observer.start()
    except OSError as error:
        show_error(Action.CHOP, source, f"Could not start watch: {error}")
        return
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        console.print("\nChopper watch ended.")
    finally:
        observer.stop()
        observer.join()


class ChopEventHandler(FileSystemEventHandler):
    source: str
    types: dict[str, str]
    comments: CommentType
    warn: bool
    comment_overrides: dict[str, Comment] | None
    # Debounce tracking: maps file path to last processed timestamp
    _last_processed: dict[str, float]
    # Minimum seconds between processing the same file
    DEBOUNCE_SECONDS: float = 1.0

    def __init__(
        self,
        types: dict[str, str],
        comments: CommentType,
        warn: bool,
        comment_overrides: dict[str, Comment] | None = None,
    ) -> None:
        super().__init__()
        self.types = types
        self.comments = comments
        self.warn = warn
        self.comment_overrides = comment_overrides
        self._last_processed: dict[str, float] = {}
        self._output_roots = [
            Path(value).resolve(strict=False)
            for value in types.values()
            if value
        ]

    def _is_generated_path(self, path: Path) -> bool:
        try:
            resolved = path.resolve(strict=False)
        except OSError:
            return True
        return any(
            resolved == root or resolved.is_relative_to(root)
            for root in self._output_roots
        )

    def _candidate_paths(self, event: FileSystemEvent) -> list[Path]:
        if event.is_directory:
            return []
        if event.event_type not in {"created", "modified", "closed", "moved"}:
            return []
        candidates = [Path(str(event.src_path))]
        destination = getattr(event, "dest_path", "")
        if destination:
            candidates.append(Path(str(destination)))
        unique: list[Path] = []
        for candidate in candidates:
            if candidate not in unique:
                unique.append(candidate)
        return unique

    @override
    def on_any_event(self, event: FileSystemEvent) -> None:
        for path in self._candidate_paths(event):
            if self._is_generated_path(path):
                continue
            if not path.name.endswith(CHOPPER_NAME) or not path.is_file():
                continue
            now = time.time()
            path_str = str(path)
            last_time = self._last_processed.get(path_str, 0)
            if now - last_time < self.DEBOUNCE_SECONDS:
                continue
            self._last_processed[path_str] = now
            try:
                self.chop_file(path_str)
            except Exception as error:  # noqa: BLE001
                show_error(
                    Action.CHOP,
                    path_str,
                    f"Watch processing failed: {error}",
                )

    def chop_file(self, path: str) -> ChopResult:
        return chop(
            path,
            self.types,
            self.comments,
            warn=self.warn,
            comment_overrides=self.comment_overrides,
        )


CONTEXT_SETTINGS = {
    "help_option_names": ["-h", "--help"],
    "token_normalize_func": lambda x: x.lower(),
}


@click.command(
    name="chopper",
    cls=AppCommand,
    context_settings=CONTEXT_SETTINGS,
)
@click.argument(
    "source",
    envvar="CHOPPER_SOURCE_DIR",
    type=click.Path(exists=True, path_type=Path, file_okay=True, dir_okay=True),
)
@click.option(
    "--script-dir",
    "-s",
    envvar="CHOPPER_SCRIPT_DIR",
    type=click.Path(exists=True, path_type=Path, file_okay=False),
    help="Destination for the script files.",
)
@click.option(
    "--style-dir",
    "-c",
    envvar="CHOPPER_STYLE_DIR",
    type=click.Path(exists=True, path_type=Path, file_okay=False),
    help="Destination for the style files.",
)
@click.option(
    "--html-dir",
    "-m",
    envvar="CHOPPER_HTML_DIR",
    type=click.Path(exists=True, path_type=Path, file_okay=False),
    help="Destination for the html files.",
)
@click.option(
    "--comments",
    envvar="CHOPPER_COMMENTS",
    default=CommentType.NONE,
    type=click.Choice(CommentType),
    help="What comments to use for the chopped files. Default is none.",
)
@click.option(
    "--warn/--overwrite",
    "-w/-o",
    envvar="CHOPPER_WARN",
    default=True,
    help=(
        "On initial run, warn when the file contents differs instead of overwriting it. "
        "Note that while watching, overwrite is always true."
    ),
)
@click.option(
    "--watch/--no-watch",
    envvar="CHOPPER_WATCH",
    default=False,
    help="Watch the source directory for changes and re-chop the files.",
)
@click.option(
    "--update",
    is_flag=True,
    help="Interactively update chopper files with destination changes. Requires --warn.",
)
@click.option("--debug", is_flag=True, help="Print debug information.")
@click.option(
    "--color",
    "color_mode",
    type=click.Choice(["auto", "always", "never"], case_sensitive=False),
    default="auto",
    show_default=True,
    help="Control colored output.",
)
@click.option(
    "--config",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=print_config_path,
    help="Print the path to the configuration file and exit.",
)
@click.option(
    "--completions",
    is_flag=True,
    is_eager=True,
    expose_value=False,
    callback=install_completions,
    help="Write bash completions for chopper and exit.",
)
@click.version_option(package_name="chopper", prog_name="chopper")
@click.pass_context
def main(
    ctx: click.Context,
    source: Path,
    script_dir: Path | None,
    style_dir: Path | None,
    html_dir: Path | None,
    comments: CommentType,
    warn: bool,
    watch: bool,
    update: bool,
    debug: bool,
    color_mode: str,
) -> None:
    """Chop files into their separate types, style, script and html.

    Get to the choppa! 🚁

    These environment variables can be used instead of command line
    options.  They can be added to a .env file.

    \b
    CHOPPER_SOURCE_DIR
    CHOPPER_SCRIPT_DIR
    CHOPPER_STYLE_DIR
    CHOPPER_HTML_DIR
    CHOPPER_COMMENTS
    CHOPPER_COMMENT_STYLE_OVERRIDE
    CHOPPER_FILE_PATTERN
    CHOPPER_WARN
    CHOPPER_WATCH
    CHOPPER_INDENT

    \b
    CHOPPER_COMMENT_STYLE_OVERRIDE overrides comment styles per
    file type when CHOPPER_COMMENTS is set to server or client.
    Format: "type:open,close;type:open,close;"
    Example: CHOPPER_COMMENT_STYLE_OVERRIDE="php:{{# , #}};"
    Note: values containing # must be quoted in .env files
    since space+# is treated as an inline comment.

    \b
    Use --config to print the configuration file path and exit.
    Use --completions to install bash completions and exit.
    """
    configure_output(color_mode)
    if color_mode == "always":
        ctx.color = True
    elif color_mode == "never":
        ctx.color = False
    else:
        ctx.color = None

    if debug:
        print_debug_info(locals())

    validate_command_flags(update, warn, watch)

    override_raw = os.environ.get("CHOPPER_COMMENT_STYLE_OVERRIDE", "")
    comment_overrides: dict[str, Comment] | None = (
        parse_comment_overrides(override_raw) if override_raw else None
    )

    chopper_files = get_chopper_files(source)

    types = {
        "script": str(script_dir) if script_dir else "",
        "style": str(style_dir) if style_dir else "",
        "chop": str(html_dir) if html_dir else "",
    }

    try:
        result = process_files(
            chopper_files,
            types,
            comments,
            warn,
            update,
            comment_overrides=comment_overrides,
        )
    except OperationCancelled:
        console.print("Operation cancelled")
        sys.exit(0)

    if result.status is ChopStatus.ERROR:
        console.print("[red]Some files could not be processed[/]")
        sys.exit(2)
    if result.status is ChopStatus.DIFFERENCES:
        console.print("[red]Some files are different[/]")
        sys.exit(1)

    if watch:
        start_watch_mode(
            str(source),
            types,
            comments,
            comment_overrides=comment_overrides,
        )
