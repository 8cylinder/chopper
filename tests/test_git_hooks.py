"""Tests for the Gitleaks pre-commit hook."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
HOOK = ROOT / ".githooks" / "pre-commit"


def _bin_with_tools(tmp_path: Path, include_gitleaks: bool) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("bash", "cat", "env", "head"):
        located = shutil.which(tool)
        assert located is not None
        (bin_dir / tool).symlink_to(located)
    if include_gitleaks:
        stub = bin_dir / "gitleaks"
        stub.write_text(
            "#!/usr/bin/env bash\n"
            'printf "%s\\n" "$*" >> "$GITLEAKS_LOG"\n'
            'if [ "$1" = "version" ]; then\n'
            '    printf "%s\\n" "${GITLEAKS_VERSION:-8.30.1}"\n'
            "    exit 0\n"
            "fi\n"
            'exit "${GITLEAKS_EXIT:-0}"\n',
            encoding="utf-8",
        )
        stub.chmod(0o755)
    return bin_dir


def _run_hook(
    tmp_path: Path,
    *,
    include_gitleaks: bool,
    version: str = "8.30.1",
    exit_code: int = 0,
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = _bin_with_tools(tmp_path, include_gitleaks)
    log = tmp_path / "gitleaks.log"
    env = dict(os.environ)
    env["PATH"] = str(bin_dir)
    env["GITLEAKS_LOG"] = str(log)
    env["GITLEAKS_VERSION"] = version
    env["GITLEAKS_EXIT"] = str(exit_code)
    bash = shutil.which("bash")
    assert bash is not None
    result = subprocess.run(
        [bash, str(HOOK)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
    return result, calls


def test_hook_has_valid_bash_syntax() -> None:
    result = subprocess.run(
        ["bash", "-n", str(HOOK)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0


def test_missing_gitleaks_reports_install_url(tmp_path: Path) -> None:
    result, _calls = _run_hook(tmp_path, include_gitleaks=False)
    assert result.returncode == 1
    assert "gitleaks" in result.stderr
    assert "https://github.com/gitleaks/gitleaks#installing" in result.stderr


@pytest.mark.parametrize("version", ["8.16.0", "8.18.4"])
def test_old_gitleaks_is_rejected(tmp_path: Path, version: str) -> None:
    result, _calls = _run_hook(
        tmp_path,
        include_gitleaks=True,
        version=version,
    )
    assert result.returncode == 1
    assert "8.19" in result.stderr


def test_supported_gitleaks_scans_staged_changes(tmp_path: Path) -> None:
    result, calls = _run_hook(
        tmp_path,
        include_gitleaks=True,
        version="8.30.1",
    )
    assert result.returncode == 0
    assert calls[-1] == "git --staged --redact --no-banner --verbose"


def test_gitleaks_failure_is_propagated(tmp_path: Path) -> None:
    result, _calls = _run_hook(
        tmp_path,
        include_gitleaks=True,
        exit_code=1,
    )
    assert result.returncode == 1
