"""Rich output configuration for chopper."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import IO, Any

from rich.console import Console


@dataclass(frozen=True)
class Output:
    stdout: Console
    stderr: Console


_current_output: Output | None = None


def _console_kwargs(mode: str, *, stderr: bool) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"stderr": stderr}
    if mode == "never":
        kwargs.update(
            force_terminal=False,
            no_color=True,
            color_system=None,
        )
    elif mode == "always":
        kwargs.update(
            force_terminal=True,
            no_color=False,
            color_system="standard",
        )
    else:
        force_color = os.environ.get("FORCE_COLOR", "")
        no_color = "NO_COLOR" in os.environ and not force_color
        dumb_terminal = os.environ.get("TERM", "") == "dumb"
        if force_color and force_color != "0":
            kwargs.update(force_terminal=True, no_color=False)
        elif no_color or dumb_terminal:
            kwargs.update(
                force_terminal=False,
                no_color=True,
                color_system=None,
            )
    return kwargs


def configure_output(mode: str = "auto") -> Output:
    """Create and activate consoles for the selected color mode."""
    global _current_output
    _current_output = Output(
        stdout=Console(**_console_kwargs(mode, stderr=False)),
        stderr=Console(**_console_kwargs(mode, stderr=True)),
    )
    return _current_output


def get_output() -> Output:
    """Return the active consoles, creating auto consoles lazily."""
    if _current_output is None:
        return configure_output()
    return _current_output


def reset_output() -> None:
    """Clear configured consoles, primarily for tests."""
    global _current_output
    _current_output = None


class ConsoleProxy:
    """Proxy that resolves the active console when output is written."""

    def __init__(self, *, stderr: bool = False) -> None:
        self.stderr = stderr

    @property
    def target(self) -> Console:
        output = get_output()
        return output.stderr if self.stderr else output.stdout

    def print(self, *objects: Any, **kwargs: Any) -> None:  # noqa: ANN401
        self.target.print(*objects, **kwargs)

    @property
    def file(self) -> IO[str]:
        return self.target.file


console = ConsoleProxy()
error_console = ConsoleProxy(stderr=True)
