<p align="center">
  <img src="assets/banner.svg" alt="rex-agent: start, prompt, wait for and read Claude Code / Codex panes in Rex" width="100%">
</p>

<p align="center">
  <a href="https://github.com/kuhku/rex-agent/actions/workflows/test.yml"><img src="https://github.com/kuhku/rex-agent/actions/workflows/test.yml/badge.svg" alt="test"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-3776ab" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/dependencies-none-3fb950" alt="No dependencies">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-2f81f7" alt="MIT License"></a>
</p>

<p align="center">
  English · <a href="README.ja.md">日本語</a>
</p>

---

**rex-agent** is a tiny helper for driving AI coding agents that run in [Rex](https://www.superlogical.com/rex/) panes. Open a pane with Claude Code or Codex, send it a prompt, wait until it is really done, and read what it wrote. One Python file, standard library only.

```sh
rex-agent start review-codex --kind codex --anchor "$REX_BLOCK"
rex-agent prompt review-codex "Read review.md and follow it" --session "$REX_BLOCK" --wait
rex-agent read review-codex --session "$REX_BLOCK" --lines 40
```

`REX_BLOCK` is the ID of the pane you are typing in; Rex sets it in every pane.

## Why

Most agent multiplexers guess an agent's state by reading the screen: if the bottom line says `esc to interrupt`, it must be working. Those rules break whenever the agent's UI changes.

Rex lets a program report its own state (OSC 7501 *program status*), and both Claude Code and Codex already do. rex-agent reads that report to tell whether an agent is working or done, so it never guesses from the screen. It reads the screen in only two places, both during `start`: to confirm that Codex accepted `--effort`, and to answer the folder trust question (see below).

<p align="center">
  <img src="assets/fig-1-guess-vs-report.en.svg" alt="Guessing from the screen vs. the agent reporting its own state" width="100%">
</p>

The states are `idle`, `working`, `done` and `blocked` (with a kind: `permission` or `question`). Claude Code keeps reporting `working` while it waits for background subagents or shells, and only turns `done` after its final reply.

## Install

```sh
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/kuhku/rex-agent/main/scripts/rex-agent -o ~/.local/bin/rex-agent
chmod +x ~/.local/bin/rex-agent
```

Or clone the repo and put `scripts/rex-agent` on your `PATH`. You need Rex and Python 3.9+.

## Commands

| Command | What it does |
|---|---|
| `start <label> --kind claude\|codex\|agy` | Open a pane, start the agent and wait until it accepts input. Where: `--anchor block:ID` splits that pane (`--split right\|left\|above\|below`, or `window` for a new tab in its session), `--session session:ID --split window` opens a tab in that session, `--new-session NAME` opens a new session. Also `--cwd`, `--env NAME=VALUE`, `--model`, `--effort`. Omitted, the agent uses its configured default. For Codex, `--effort` is set after launch with `/model … --reasoning=…`, and `start` fails unless Codex confirms the change on screen |
| `prompt <label> <text> [--wait]` | Paste the text and press Enter. With `--wait`, block until the turn is over. It sends only when the agent is waiting for input (`idle` or `done`); otherwise it exits `1` without sending |
| `wait <label>` | Block until the state is `idle`, `done` or `blocked` (change with `--until`) |
| `read <label> [--lines N]` | Print the end of the pane, scrollback included |
| `get <label>` | Print the current state as one line of JSON |
| `list` | List panes in every session: session, block ID and label |

`<label>` is a pane label or a block ID (`block:…`). A label needs `--session`: a `session:ID`, or any block ID in that session such as `"$REX_BLOCK"`. rex-agent does not guess which session you mean, because an agent's shell does not always run in the pane it is shown in. `list` shows every pane with its ID.

Every command prints one line of JSON (except `read`). Exit codes: `0` ok, `1` timeout / agent exited / failed, `2` usage error, `3` pane not found.

## The stale `done` trap

An agent's `done` from the previous turn stays until you send the next prompt. If you send and then start waiting, the wait sees that old `done` and returns at once.

<p align="center">
  <img src="assets/fig-3-stale-done.en.svg" alt="Waiting right after sending returns on the old done; prompt --wait snapshots first and waits for a change" width="100%">
</p>

`prompt --wait` snapshots the state before sending and waits for a change (`working`, or a newer `updated_at`) before waiting for the end of the turn. So always send and wait in one call.

A few more things it takes care of:

- **The agent exits while you wait**: returns right away with `exited: true` instead of sitting until the timeout.
- **The agent asks whether to trust the folder at startup**: `start --cwd DIR` answers yes for you, because you already chose that folder. **So only pass a folder you trust.**
  - Claude Code and Codex: it answers only when the path on screen is `DIR` or the root of its Git repository (for a worktree, the main checkout), and prints that path as `trusted`. The agent saves the answer, just as if you had pressed the key. Without `--cwd` it does not answer.
  - Antigravity: it passes the folder in `--settings` (`trustedWorkspaces`), for that session only. Without `--cwd` it uses the current directory.
  - It never does this for your whole home directory or `/`.
- **The agent is blocked during startup by anything else** (for example approving an MCP server): `start` returns instead of answering for you.
- **The agent asks for approval in plain text**: that turn ends as `done`, not `blocked`. Use `read` to see what it asked.
- **Long or multi-line prompts**: the text is sent as a bracketed paste, so the agent takes the newlines as part of the prompt and the final Enter submits it. Typed raw, Codex can swallow the Enter of a long prompt. Antigravity gets one plain line instead.
- **Two senders at once**: a lock file per pane (under `$CODEX_HOME/tmp/rex-delivery`, `~/.codex` by default) makes the second `prompt` fail instead of mixing two prompts.
- **The pane changed hands**: with `--expect-pid PID --expect-app codex|claude-code|antigravity`, `prompt` checks the process before pasting and again before pressing Enter, and sends nothing if it no longer matches.

## Remote hosts

Point rex-agent at another machine by swapping the `rex` command:

```sh
REX_AGENT_REX="rex -S my-server" rex-agent list
```

## Tested with

Rex 1.0.1, Claude Code 2.1.357, Codex 0.180.0, Antigravity CLI 1.6.3. Program status is still new, so behavior may change between versions.

## Development

```sh
python3 -m pytest tests
```

The tests run against a fake `rex` (`tests/fake_rex.py`), so Rex is not needed.

## Background

The story behind this (in Japanese): [Rex に引っ越したら、Claude Code と Codex が「終わったよ」って自分で言ってくれた](https://kuhaku.net/notes/rex-claude-code-codex)

The idea of snapshotting before sending and detecting an exited agent comes from the `agent prompt --wait` implementation in [herdr](https://github.com/herdrdev/herdr) (Apache-2.0). No code is copied.

## License

[MIT](LICENSE)
