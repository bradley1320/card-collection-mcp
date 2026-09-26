# tcg-player — working notes for Claude

Read `README.md` for what this is and `STATE.md` for where it is. This file is
only what is not obvious from the code. Keep it under 200 lines: past that,
adherence measurably drops.

## Environment
- Windows 11, PowerShell 5.1. `&&` is a parser error; use `;`.
- **uv only.** `uv run`, `uv add`, `uv sync`. Never bare `pip` or `python`.

## Traps
<!-- The only comment category that reliably helps an agent: why the OBVIOUS
     approach fails. Write it the moment you lose the hour. -->

## Conventions
- Heavy deps are extras, imported inside the function that needs them.
- No versioned files or directories. No `_v2`, no `thing_final.py`. Edit the
  file; git has the history.
