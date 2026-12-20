"""Shared Rich consoles for chopper output."""

from rich.console import Console

console = Console()
error_console = Console(stderr=True)
