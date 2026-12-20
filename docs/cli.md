# Command reference

```{click} chopper.cli:main
:prog: chopper
```

## FILES

`.chopper`, `chopper.conf`, `.env.chopper`, `.env`
: Configuration files searched upward from the current directory. Only
  `CHOPPER_*` variables are loaded, and existing environment variables take
  precedence.

`$BASH_COMPLETION_USER_DIR/bash-completion/completions/chopper.bash`,
`$XDG_DATA_HOME/bash-completion/completions/chopper.bash`,
`~/.local/share/bash-completion/completions/chopper.bash`
: Completion script destinations in order of precedence.

## ENVIRONMENT

`CHOPPER_SOURCE_DIR`, `CHOPPER_SCRIPT_DIR`, `CHOPPER_STYLE_DIR`,
`CHOPPER_HTML_DIR`, `CHOPPER_COMMENTS`, `CHOPPER_COMMENT_STYLE_OVERRIDE`,
`CHOPPER_FILE_PATTERN`, `CHOPPER_WARN`, `CHOPPER_WATCH`, `CHOPPER_INDENT`
: Defaults for the corresponding command-line options.

`BASH_COMPLETION_USER_DIR`, `XDG_DATA_HOME`
: Override the directory used for the completion script.

`NO_COLOR`, `FORCE_COLOR`, `TERM`
: Control automatic color output when `--color=auto` is active.

## NOTES

Completions require bash 4.4 or newer and bash-completion 2.18 or newer for
automatic loading. On macOS, `/bin/bash` is version 3.2; install a newer bash
for example with Homebrew. Zsh is not supported.

## SEE ALSO

Project repository: https://github.com/8cylinder/chopper
