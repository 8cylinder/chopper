"""Shared pytest fixtures."""

from __future__ import annotations

from collections.abc import Generator

import pytest

from chopper.output import reset_output


@pytest.fixture(autouse=True)
def reset_rich_output() -> Generator[None, None, None]:
    """Prevent color configuration leaking between tests."""
    reset_output()
    yield
    reset_output()
