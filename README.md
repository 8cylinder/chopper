# Chopper 🚁

Split one source file containing HTML, CSS, and JavaScript into separate files
for server-side templates and build tools.

Source and issue tracker: <https://github.com/8cylinder/chopper>

## Requirements

- Python 3.11 or newer.
- bash 4.4 or newer for generated completions.
- bash-completion 2.18 or newer for automatic completion loading.
- Gitleaks 8.19 or newer to commit, using the repository hook.
  See the [Gitleaks installation guide](https://github.com/gitleaks/gitleaks#installing).
- Linux or macOS.

## Installation

Chopper is installed from a source checkout:

```bash
git clone https://github.com/8cylinder/chopper.git
cd chopper
make sync
make install
```

`make install` installs the editable `chopper` command, generates the bash
completion script, and builds and installs the man page under the user's local
data directory. It does not require root access.

## Quick start

Create `src/chopper/headline.chopper.html`:

```html
<style chopper:file="headline.scss">
  h1 { color: grey; }
</style>

<script chopper:file="theme/headline.js">
  console.log("headline loaded");
</script>

<chop chopper:file="title.twig">
  <h1 class="title">{{ title }}</h1>
</chop>
```

Generate the output files:

```bash
chopper --script-dir=src/js --style-dir=src/scss --html-dir=private/templates \
  src/chopper
```

Chopper writes:

- `src/scss/headline.scss`
- `src/js/theme/headline.js`
- `private/templates/title.twig`

Check for differences without overwriting existing files:

```bash
chopper --warn --script-dir=src/js --style-dir=src/scss \
  --html-dir=private/templates src/chopper
```

Edit a generated file and sync the change back into its source block:

```bash
chopper --warn --update --script-dir=src/js --style-dir=src/scss \
  --html-dir=private/templates src/chopper
```

Prompt answers are `y` to accept an update, `n` to skip it, and `c` to stop
prompting. Accepted updates are committed atomically. Updates accepted before a
later skip or cancel remain applied.

## Command reference

```text
chopper [OPTIONS] SOURCE
```

`SOURCE` is a chopper file or a directory searched recursively for
`.chopper.html` files.

| Option | Environment variable | Description |
| --- | --- | --- |
| `-s`, `--script-dir DIR` | `CHOPPER_SCRIPT_DIR` | Destination for script files. |
| `-c`, `--style-dir DIR` | `CHOPPER_STYLE_DIR` | Destination for style files. |
| `-m`, `--html-dir DIR` | `CHOPPER_HTML_DIR` | Destination for HTML files. |
| `--comments STYLE` | `CHOPPER_COMMENTS` | Comment style: `server`, `client`, or `none`. |
| `-w`, `--warn` / `-o`, `--overwrite` | `CHOPPER_WARN` | Warn instead of overwriting differing files. |
| `--watch`, `--no-watch` | `CHOPPER_WATCH` | Re-chop files when they change. |
| `--update` | | Interactively sync generated changes back. Requires `--warn`. |
| `--debug` | | Print debug information. |
| `--color MODE` | | Color mode: `auto`, `always`, or `never`. Default `auto`. |
| `--config` | | Print the discovered configuration file path and exit. |
| `--completions` | | Write the bash completion script and exit. |
| `--version` | | Show the version and exit. |
| `-h`, `--help` | | Show help and exit. |

Additional variables are `CHOPPER_SOURCE_DIR`,
`CHOPPER_COMMENT_STYLE_OVERRIDE`, `CHOPPER_FILE_PATTERN`, and
`CHOPPER_INDENT`.

Use `chopper --help`, `chopper -h`, or `man chopper` for the complete reference.

### Exit statuses

| Status | Meaning |
| --- | --- |
| `0` | All requested work completed, or the user cancelled update prompts. |
| `1` | Differences remain because of warn mode or skipped updates. |
| `2` | One or more files could not be processed because of an error. |

### File handling

- Input and output are UTF-8 text. Generated destination files use LF line
  endings. Reverse sync preserves the source file's line-ending style.
- Destination and source files are replaced atomically. A failed replacement
  leaves the original file intact.
- A source file is checked before any destination is written. Unsupported or
  malformed blocks, duplicate destinations, and unsafe paths reject that source
  file.
- Output directories must be configured explicitly and must already exist.
  Parent-directory escapes and symbolic links in output paths are rejected.
- Operations are atomic per file, not across a whole multi-file run. An I/O
  failure partway through a run is reported and earlier files may already be
  updated.

## Configuration

Configuration uses `.env`-style files. Chopper searches upward from the
current directory and uses the first file found in this order:

1. `.chopper`
2. `chopper.conf`
3. `.env.chopper`
4. `.env`

The search stops after five directories. Only variables whose names start with
`CHOPPER_` are loaded, and variables already present in the process environment
take precedence.

```dotenv
CHOPPER_SOURCE_DIR=src/chopper
CHOPPER_SCRIPT_DIR=src/js
CHOPPER_STYLE_DIR=src/css
CHOPPER_HTML_DIR=src/views
CHOPPER_COMMENTS=server
CHOPPER_WARN=true
CHOPPER_WATCH=true
CHOPPER_INDENT="  "
```

Configuration is trusted input because it selects source and output
directories. Do not rely on automatic configuration discovery in a repository
whose configuration you do not trust.

Print the path that would be used:

```bash
chopper --config
```

A missing configuration file is an error for `--config`; other commands use
built-in defaults and environment variables when no file is present.

## Bash completions

Generate and install the completion script:

```bash
chopper --completions
```

The command prints only the absolute script path on stdout. Source instructions
and warnings go to stderr. The destination is resolved in this order:

1. First non-empty entry in `BASH_COMPLETION_USER_DIR`.
2. `XDG_DATA_HOME`.
3. `~/.local/share`.

Chopper appends `bash-completion/completions/chopper.bash`. The file is
generated statically; it does not run Python during completion. Rerun
`chopper --completions` after changing options.

```bash
source ~/.local/share/bash-completion/completions/chopper.bash
```

Completions require bash 4.4 or newer. Automatic loading requires
bash-completion 2.18 or newer. On macOS, `/bin/bash` is version 3.2 and the
default shell is zsh. Install a newer bash, for example with
`brew install bash`; zsh is not supported.

## Man page

`make install` builds the man page with Sphinx and installs it to
`$XDG_DATA_HOME/man/man1/chopper.1`, falling back to
`~/.local/share/man/man1/chopper.1`.

```bash
man chopper
```

If the page is not found, add the man directory to `MANPATH`, for example:

```bash
export MANPATH="$HOME/.local/share/man:$MANPATH"
```

Build the page without installing it with `make man`.

## Development

```bash
# Install all dependency groups
make sync

# Install the Gitleaks commit hook once per clone
make hooks

make fmt
make lint
make type
make test
make check
```

- `make check` checks formatting and lint without modifying files, runs strict
  type checking, runs tests with branch coverage, and builds the man page.
- `make test` runs the full pytest suite with branch coverage.
- Run one test with `uv run pytest tests/test_cli_base.py`.
- `make hooks` sets `core.hooksPath` to `.githooks`. The hook blocks commits
  containing secrets when Gitleaks 8.19 or newer is available.
- `make secrets` scans the repository history with Gitleaks and must have the
  `gitleaks` binary on `PATH`.
- `git commit --no-verify` bypasses the local hook. CI runs `make secrets` as
  the enforceable check.
- `make build` writes the wheel and source distribution to `dist/`.
- `make ci` installs locked dependencies and runs checks and secret scanning.

## License

Chopper is licensed under GPL-2.0-only. See [LICENSE](LICENSE).

Copyright (C) 2023-2026 Sheldon McGrandle.

## Contributing and issues

Report bugs and request features at
<https://github.com/8cylinder/chopper/issues>.
