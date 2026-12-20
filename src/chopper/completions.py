"""Static bash completion generation for chopper."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

import click

APP_NAME = "chopper"
BASH_MIN_VERSION = (4, 4)


def completion_script_path(app_name: str = APP_NAME) -> Path:
    """Return the completion script path using app-base precedence."""
    user_dir = os.environ.get("BASH_COMPLETION_USER_DIR", "")
    if user_dir:
        first_entry = next(
            (entry for entry in user_dir.split(":") if entry),
            "",
        )
        if first_entry:
            base = Path(os.path.expanduser(first_entry))
        else:
            base = _xdg_data_home()
    else:
        base = _xdg_data_home()
    return base / "bash-completion" / "completions" / f"{app_name}.bash"


def _xdg_data_home() -> Path:
    data_home = os.environ.get("XDG_DATA_HOME", "")
    if data_home:
        return Path(os.path.expanduser(data_home))
    return Path.home() / ".local" / "share"


def _function_name(prog_name: str) -> str:
    sanitized = "".join(
        character if character.isalnum() else "_" for character in prog_name
    )
    return f"_{sanitized}_complete"


def _option_words(command: click.Command) -> list[str]:
    words: list[str] = []
    for param in command.params:
        if not isinstance(param, click.Option) or param.hidden:
            continue
        words.extend(param.opts)
        words.extend(param.secondary_opts)
    help_names = command.context_settings.get("help_option_names", ["--help"])
    if command.add_help_option:
        words.extend(str(name) for name in help_names)
    return list(dict.fromkeys(words))


def _value_kind(param: click.Option) -> str:
    if isinstance(param.type, click.Choice):
        return "choice"
    if isinstance(param.type, click.File):
        return "file"
    if isinstance(param.type, click.Path):
        return "dir" if not param.type.file_okay else "file"
    return "none"


def _argument_kind(param: click.Argument) -> str:
    if isinstance(param.type, click.File):
        return "file"
    if isinstance(param.type, click.Path):
        return "dir" if not param.type.file_okay else "file"
    if isinstance(param.type, click.Choice):
        return "choice"
    return "none"


def _choice_words(param: click.Parameter) -> list[str]:
    if not isinstance(param.type, click.Choice):
        return []
    return [
        str(getattr(choice, "value", choice)) for choice in param.type.choices
    ]


def _path_action(kind: str) -> str:
    if kind == "file":
        return "_chopper_filedir"
    if kind == "dir":
        return "_chopper_filedir -d"
    return ""


def _script_value_cases(command: click.Command) -> str:
    cases: list[str] = []
    for param in command.params:
        if not isinstance(param, click.Option) or param.hidden:
            continue
        if param.is_flag or param.count:
            continue
        pattern = "|".join(shlex.quote(option) for option in param.opts)
        kind = _value_kind(param)
        if kind == "choice":
            words = " ".join(_choice_words(param))
            body = [
                f'COMPREPLY=( $(compgen -W {shlex.quote(words)} -- "$cur") )',
                "return",
            ]
        elif kind in {"file", "dir"}:
            body = [_path_action(kind), "return"]
        else:
            body = ["return"]
        cases.append(f"        {pattern})")
        cases.extend(f"            {line}" for line in body)
        cases.append("            ;;")
    return "\n".join(cases)


def _script_equals_cases(command: click.Command) -> str:
    cases: list[str] = []
    seen: set[str] = set()
    for param in command.params:
        if not isinstance(param, click.Option) or param.hidden:
            continue
        if param.is_flag or param.count:
            continue
        kind = _value_kind(param)
        if kind == "none":
            continue
        pattern = "|".join(shlex.quote(option) for option in param.opts)
        if pattern in seen:
            continue
        seen.add(pattern)
        if kind == "choice":
            words = " ".join(_choice_words(param))
            body = [
                f'COMPREPLY=( $(compgen -W {shlex.quote(words)} -- "$val") )',
                "compopt -o nospace 2>/dev/null",
                "return",
            ]
        elif kind == "dir":
            body = [
                'COMPREPLY=( $(compgen -d -- "$val") )',
                "compopt -o nospace 2>/dev/null",
                "return",
            ]
        else:
            body = [
                'COMPREPLY=( $(compgen -f -- "$val") )',
                "compopt -o nospace 2>/dev/null",
                "return",
            ]
        cases.append(f"        {pattern})")
        cases.extend(f"            {line}" for line in body)
        cases.append("            ;;")
    return "\n".join(cases)


def _positional_cases(command: click.Command) -> str:
    arguments = [
        param for param in command.params if isinstance(param, click.Argument)
    ]
    if not arguments:
        return "            ;;"
    cases: list[str] = []
    for index, argument in enumerate(arguments):
        kind = _argument_kind(argument)
        if kind == "choice":
            words = " ".join(_choice_words(argument))
            action = (
                f'COMPREPLY=( $(compgen -W {shlex.quote(words)} -- "$cur") )'
            )
        else:
            action = _path_action(kind) or "return"
        if argument.nargs == -1:
            cases.append(f"        {index}|{index + 1}*)")
            cases.append(f"            {action}")
            cases.append("            ;;")
            break
        count = argument.nargs if argument.nargs > 0 else 1
        if count == 1:
            cases.append(f"        {index})")
        else:
            cases.append(f"        {index}|{index + 1}*)")
        cases.append(f"            {action}")
        cases.append("            ;;")
    cases.append("        *)")
    cases.append("            ;;")
    return "\n".join(cases)


def _skip_value_block(command: click.Command) -> str:
    lines: list[str] = []
    for param in command.params:
        if not isinstance(param, click.Option) or param.hidden:
            continue
        if param.is_flag or param.count:
            continue
        pattern = "|".join(shlex.quote(option) for option in param.opts)
        count = max(param.nargs, 1)
        lines.append(f"        {pattern})")
        if count == 1:
            lines.append("            ((i++))")
        else:
            lines.append(f"            ((i += {count}))")
        lines.extend(
            [
                "            ;;",
            ]
        )
    return "\n".join(lines)


def generate_bash(
    command: click.Command,
    prog_name: str,
    version: str,
) -> str:
    """Return a static bash completion script for a single command."""
    function_name = _function_name(prog_name)
    option_words = _option_words(command)
    value_cases = _script_value_cases(command)
    equals_cases = _script_equals_cases(command)
    positional_cases = _positional_cases(command)
    skip_value_block = _skip_value_block(command)
    options_string = " ".join(option_words)
    header = (
        f"# bash completion for {prog_name} {version}\n"
        "# Generated by chopper --completions; do not edit manually.\n"
    )
    return f"""{header}
_chopper_filedir() {{
    if declare -F _filedir >/dev/null 2>&1; then
        _filedir "$@"
        return
    fi
    local mode="${{1:-}}"
    if [[ "$mode" == "-d" ]]; then
        COMPREPLY=( $(compgen -d -- "$cur") )
    else
        COMPREPLY=( $(compgen -f -- "$cur") )
    fi
}}

{function_name}() {{
    local cur prev
    COMPREPLY=()
    if declare -F _init_completion >/dev/null 2>&1; then
        _init_completion || return
    else
        cur="${{COMP_WORDS[COMP_CWORD]}}"
        prev="${{COMP_WORDS[COMP_CWORD-1]}}"
    fi

    local after_dd=0
    local positional=0
    local i word
    for ((i=1; i<COMP_CWORD; i++)); do
        word="${{COMP_WORDS[i]}}"
        if [[ "$word" == "--" ]]; then
            after_dd=1
            continue
        fi
        if (( ! after_dd )) && [[ "$word" == --*=* ]]; then
            continue
        fi
        if (( ! after_dd )) && [[ "$word" == -* ]]; then
            case "$word" in
{skip_value_block}
            esac
            continue
        fi
        ((positional++))
    done

    if (( ! after_dd )) && [[ "$cur" == --*=* ]]; then
        local opt="${{cur%%=*}}"
        local val="${{cur#*=}}"
        case "$opt" in
{equals_cases}
            *) return ;;
        esac
    fi

    if (( ! after_dd )); then
        case "$prev" in
{value_cases}
        esac
    fi

    if (( ! after_dd )) && [[ "$cur" == -* ]]; then
        COMPREPLY=( $(compgen -W {shlex.quote(options_string)} -- "$cur") )
        return
    fi

    case "$positional" in
{positional_cases}
    esac
}}

complete -o nosort -o bashdefault -o default -F {function_name} {shlex.quote(prog_name)}
"""


def install_bash_completion(
    command: click.Command,
    prog_name: str = APP_NAME,
    version: str = "unknown",
) -> Path:
    """Write the static completion script and return its path."""
    path = completion_script_path(prog_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = generate_bash(command, prog_name, version)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary_path, 0o644)
        os.replace(temporary_path, path)
    except BaseException:
        if temporary_path.exists():
            temporary_path.unlink()
        raise
    return path


def get_bash_version() -> tuple[int, int] | None:
    """Return the version of bash on PATH, or None when it cannot be read."""
    bash = shutil.which("bash")
    if bash is None:
        return None
    try:
        result = subprocess.run(
            [
                bash,
                "-c",
                'printf "%s.%s" "${BASH_VERSINFO[0]}" "${BASH_VERSINFO[1]}"',
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    parts = result.stdout.strip().split(".")
    if len(parts) != 2 or not all(part.isdigit() for part in parts):
        return None
    return int(parts[0]), int(parts[1])


def bash_version_warning() -> str | None:
    """Return a warning when bash is missing or older than 4.4."""
    if shutil.which("bash") is None:
        return "Warning: bash was not found; completions require bash >= 4.4."
    version = get_bash_version()
    if version is None:
        return "Warning: could not determine the bash version."
    if version < BASH_MIN_VERSION:
        major, minor = version
        return (
            f"Warning: bash {major}.{minor} found; completions require "
            "bash >= 4.4. On macOS install a newer bash, for example with "
            "`brew install bash`; zsh is not supported."
        )
    return None


def print_install_message(path: Path) -> None:
    """Print the path on stdout and usage instructions on stderr."""
    click.echo(str(path))
    click.echo(
        f"To use it in this shell:\n  source {shlex.quote(str(path))}",
        err=True,
    )
