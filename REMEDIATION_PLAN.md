# Chopper Remediation Plan

This plan replaces the previous remediation document. It describes work to be
done, not work that has been completed. A task is complete only when its
acceptance criteria are demonstrated by tests or other recorded evidence.

Some earlier changes are present in the source and are worth keeping: ordinary
output-path traversal is rejected, configuration discovery is bounded, and
parser state is no longer stored on the class. Those changes are inputs to this
plan, not proof that the associated risks are resolved.

## Current Findings

The main risks are not missing cleanup tasks. They are cases where Chopper can
lose data, modify the wrong content, or behave differently from what the
documentation promises.

- **File writes are not failure-safe.** Destination files are truncated and
  rewritten in place. Source files are rewritten directly during reverse sync.
  An interruption or write error can leave a partial file, and a failed source
  update can leave source and destination out of step.
- **Encoding and newline handling are implicit.** Several reads and writes use
  the platform default encoding. UTF-8 is not yet a consistent contract.
- **Reverse sync has ambiguous control flow.** Cancelling calls `sys.exit` from
  inside processing code. Skipping a file is reported as a failure. Several
  edits to one source rely on reparsing and positional assumptions that are not
  covered by a clear contract.
- **Malformed markup can be associated with the wrong block.** The parser uses a
  simple tag stack and does not verify that closing tags match opening tags.
  Gracefully ignoring a bad tag is not sufficient if later content is written
  to the wrong destination.
- **Watch mode handles only one save pattern.** It reacts to `modified` events
  for existing files. Editors that save by writing a temporary file and renaming
  it may not be noticed. Generated output inside the watched tree can also
  trigger further processing.
- **Configuration trust is unstated.** A discovered `.env` file can control
  output locations. Limiting the search depth changes where configuration is
  found; it does not establish whether that configuration should be trusted or
  which variables Chopper should accept.
- **Path safety is narrower than the previous claims.** Validation and file
  opening use separate path values, and the policy for existing symlinks,
  dangling symlinks, and missing output directories is not defined.
- **Some correctness bugs remain.** For example, the log record still uses a
  shared mutable list as a default value.
- **The test count is not a coverage measure.** There are useful tests, but no
  recorded coverage baseline or CI evidence, and security tests do not cover
  data preservation, encoding, symlink cases, watch behaviour, or failure during
  a write.

## Goals

1. Preserve user data when an operation succeeds, fails, or is interrupted.
2. Never write extracted content to a destination other than the one the user
   selected.
3. Make parsing, reverse sync, and watch mode behave predictably for normal
   editor and template workflows.
4. State clearly what configuration is trusted and what the path checks do and
   do not protect against.
5. Make verification repeatable in CI and keep documentation consistent with
   behaviour.

Out of scope unless Phase 0 decides otherwise: protecting against a hostile
local process racing Chopper's filesystem operations, validating arbitrary
templates as strict HTML, and adding new user-facing features.

## Phase 0: Decide the Contract and Establish a Baseline

These decisions determine the acceptance criteria for later phases. Do not
start the implementation phases by guessing at them.

### 0.1 Define supported behaviour and the threat model

Record concise answers to these questions:

- Is template content untrusted? Is a repository containing configuration
  untrusted? Is protection against a concurrent local attacker required?
- What does an empty or omitted output directory mean? Does Chopper write to
  the current directory, reject the operation, or require an explicit value?
- Which encodings and newline styles are supported? The default should be
  explicit UTF-8, with source line endings preserved during reverse sync.
- What is the symlink policy for chopper source files, destination files,
  destination directories, and discovered configuration files?
- What do `--warn`, `--overwrite`, and `--update` promise? In particular, may
  warn mode create directories or files?
- What should happen when a user skips a file during update? What exit status
  should indicate a difference, an error, and a deliberate cancellation?
- For malformed or unsupported markup, should Chopper reject the file or leave
  blocks unprocessed? In either case, it must not guess which destination a
  block belongs to.

Document the resulting contract in the README or a dedicated behaviour
document, and reference it from this plan.

### 0.2 Record the current baseline

Run the existing tests, type checks, and linters, and record the commands and
results. Add coverage measurement. Put these checks in CI so future claims can
point to a run rather than a fixed test count.

Remove completion marks from this plan until their acceptance criteria are
verified. Known defects listed above remain open even if an existing test
currently passes.

**Exit criteria:** the behaviour contract is documented, the threat model is
explicit, and CI reports the current test and coverage baseline.

## Phase 1: File Integrity and Path Safety

This is the highest-priority implementation phase.

### 1.1 Make file replacement atomic and encoding explicit

- Read and write text with an explicit encoding. Use UTF-8 unless Phase 0
  defines otherwise.
- Do not truncate an existing destination before its replacement content is
  ready.
- Write replacement content to a temporary file in the destination directory,
  then replace the destination atomically. Remove the temporary file on
  failure.
- Preserve source line endings during reverse sync. Preserve existing file
  permissions where practical.
- Apply the same rules to destination files and to source files modified by
  `--update`.

**Acceptance criteria:**

- A simulated failure before replacement leaves the original file byte-for-byte
  unchanged, with no leftover temporary file.
- Reading and writing non-ASCII content does not depend on the process locale.
- Source files with LF and CRLF endings round-trip without unrelated newline
  changes.
- A failed write is reported and does not terminate processing of unrelated
  files.

### 1.2 Define and enforce consistency when several files are involved

Decide what a successful operation means when one source produces several
destinations, or when source and destination must both change.

At minimum, report exactly which files changed before a failure and do not
describe a partly applied operation as a success. Prefer staging all required
content before committing it. If all-or-nothing behaviour across several files
cannot be guaranteed, document that limitation and make the partial state easy
to identify and recover from.

**Acceptance criteria:** tests cover a failure between writing destinations, a
failure while committing a source update, and a failure creating a required
directory. The reported result agrees with the files actually on disk.

### 1.3 Make path validation match the write that follows

- Validate once and write the resolved destination that was validated, rather
  than validating one path and constructing another for the write.
- Define and enforce the symlink policy from Phase 0. At minimum, reject a
  destination whose existing path or parent resolves outside the selected base
  directory, and do not follow a destination symlink to an unexpected target.
- Decide behaviour for a missing base directory rather than creating it
  implicitly outside the intended boundary.
- Keep user-facing errors useful without dumping unrelated internal paths or
  raw exception details.
- If protection against a concurrent local attacker is required, use
  directory-relative operations that do not follow symlinks. Otherwise state
  explicitly that this is not guaranteed.

**Acceptance criteria:** tests cover traversal segments, absolute paths, an
existing symlink destination, a symlink in a parent directory, a dangling
symlink, and a missing output directory. Each test checks a sentinel location
outside the configured base, not only the function's return value. Warn mode
has the documented filesystem side effects.

### 1.4 Fix resource handling and remaining shared state

- Handle read, directory-creation, write, and replacement failures with
  `OSError` handling appropriate to the operation. Continue with independent
  files where that is safe.
- Keep process termination and interactive prompting out of library functions.
- Replace shared mutable defaults with per-instance state and audit the other
  records and classes for the same problem.

**Acceptance criteria:** permission and I/O failures have regression tests; a
library call does not terminate the process; separate instances do not share
log or parser state.

## Phase 2: Parsing and Reverse-Sync Correctness

### 2.1 Define which markup is supported and reject ambiguity

Specify how tags, attributes, and nesting are interpreted. Fix tag matching so
a closing tag closes the block it belongs to, and reject or skip ambiguous
blocks without writing them anywhere.

Build a fixture matrix covering:

- multiple blocks in one file;
- multiline opening tags and tags with several attributes;
- empty blocks and blocks at the end of a file without a trailing newline;
- duplicate destination attributes and duplicate destinations;
- unclosed tags, crossed tags, and extra closing tags;
- nested elements inside a block;
- LF and CRLF source files.

**Acceptance criteria:** every supported case extracts the intended content.
Every unsupported case produces a clear diagnostic or is left untouched, and
no case writes content associated with one block to another block's
destination.

### 2.2 Give reverse sync explicit behaviour and exit statuses

- Update only the selected section and preserve the rest of the source,
  including indentation outside that section and the file's newline style.
- Make repeated edits to different blocks work without relying on positions
  staying valid after an earlier edit.
- Separate user decisions from file operations. A user skip is not an I/O
  failure, and cancellation stops cleanly without committing a partial update.
- Give differences found in warn mode, processing errors, cancellation, and
  successful updates distinct, documented outcomes.

**Acceptance criteria:** interactive tests using Click's test runner cover
accept, skip, cancel, and multiple changes to one source. Tests assert the
exact resulting source file, the destination files, and the exit status. A
cancel or failed source commit leaves both sides in the documented state.

## Phase 3: Configuration Trust and Security Claims

### 3.1 Decide what discovered configuration may control

Treat configuration that selects source and destination directories as trusted
configuration unless Phase 0 explicitly supports running Chopper in an
untrusted repository. If untrusted repositories are supported, require an
explicit opt-in before loading discovered configuration.

- Load only documented `CHOPPER_*` settings rather than every variable a `.env`
  file contains.
- Define precedence between process environment, explicit CLI options, and
  discovered configuration.
- State how symlinked and unreadable configuration files are handled.
- Make discovery depth a usability rule, not a security control.

**Acceptance criteria:** tests show that a discovered file cannot set unrelated
process variables, that explicit options and environment precedence match the
documentation, and that an untrusted-project workflow cannot silently choose
output directories.

### 3.2 Align documentation and diagnostics with actual guarantees

Update the README and command help to describe the threat model, encoding
contract, symlink policy, configuration trust, exit statuses, and watch-mode
limitations. Remove claims that path traversal is impossible or that the
project is production-ready until the relevant acceptance criteria are met.

**Acceptance criteria:** each security or reliability statement in user-facing
documentation links to a tested behaviour or is removed. Validation and write
errors no longer expose more path detail than the documented policy allows.

## Phase 4: Watch Mode for Real Editor Workflows

Handle the events produced by common save strategies, including a temporary
file followed by a rename, as well as direct modification. Do not depend on an
event path still being a regular file when the event is delivered.

- Debounce per file and make repeated events idempotent.
- Do not watch or react to generated destinations in a way that causes a loop.
- Isolate failures for one file so the observer keeps running.
- Handle observer startup and shutdown failures without leaving a running
  thread.

**Acceptance criteria:** tests simulate an in-place save and an atomic
rename-based save, and verify that each triggers one useful processing pass.
Changing a generated destination does not trigger reprocessing. A failed file
does not stop later events, and shutdown is clean on interrupt and startup
failure.

## Phase 5: Verification, Maintenance, and Documentation

Verification work starts in Phase 0 and continues with every change. This phase
covers the supporting structure.

- Organize tests by behaviour or subsystem only where that improves
  navigation; a directory tree is not an acceptance criterion.
- Keep a regression test for every bug fixed here. Confirm that it fails before
  the fix where practical.
- Set a coverage baseline and prevent it from decreasing. Require tests for
  changed security and data-integrity branches rather than treating one overall
  percentage as sufficient.
- Run tests and type checks on every supported Python version in CI, along with
  the project linter.
- Use structured logging for diagnostics only after error behaviour is defined.
  Logging must not replace clear command output or change exit behaviour.
- Finish documentation alongside the behaviour it describes, including the
  update workflow, configuration trust, and limitations.

**Acceptance criteria:** CI runs the supported versions and reports tests,
coverage, types, and lint results. Documentation describes current behaviour,
not intended future behaviour.

## Phase 6: Cleanup and Measured Performance

Cleanup should follow correctness work and should not create unrelated churn.

- Remove dead and commented-out code, unused constants, and duplicated helpers
  while touching the relevant area. The unused file-size constant should either
  become a documented, enforced option or be removed.
- Do not add strict HTML validation as a proxy for correctness; the supported
  markup contract belongs to Phase 2.
- Do not add caching, streaming, or parser rewrites without a measured problem.
  Establish a representative large-file benchmark and a watch-mode benchmark
  first, then optimize the measured bottleneck.
- Complete type hints and path-library consistency for code being changed.
  Keep type and lint checks passing rather than treating them as a one-time
  task.

**Acceptance criteria:** each optimization has before-and-after measurements
for a stated workload; cleanup changes do not alter documented behaviour.

## Working Rules

- A task is `Proposed`, `In progress`, or `Verified`. Only `Verified` tasks
  are complete, and they cite the test run or other evidence that verifies
  them.
- Write the acceptance test before or with the fix. Avoid changing an existing
  test merely to match new behaviour unless the behaviour contract changed.
- Keep changes small enough that a failure can be attributed to one change.
- Do not use line numbers in task descriptions; they become stale. Name the
  function or behaviour instead.
- Release notes may describe improvements, but only verified criteria should be
  described as guarantees.

## Release Readiness

Chopper should not be described as production-ready on the basis of passing
path-traversal tests alone. Before a release that makes security or reliability
claims, all of the following must hold:

1. The supported behaviour and threat model are documented.
2. Atomic replacement, explicit encoding, newline preservation, and failure
   reporting pass their tests.
3. Parsing and reverse sync never silently select the wrong block or report a
   partial operation as complete.
4. Watch mode handles ordinary editor saves without triggering itself.
5. Configuration trust and all security claims match user-facing
   documentation.
6. CI passes on supported Python versions with a recorded coverage baseline.

Performance work is not a release blocker unless a measured regression or an
explicitly documented workload requires it.
