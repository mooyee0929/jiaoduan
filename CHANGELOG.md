# Changelog

All notable changes to jiaoduan are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/); while jiaoduan is at 0.x, a minor version may change behaviour.

## [Unreleased]

### Added

- **Native apps:** the menu bar is part of every app's tree. A closed menu shows only its title; pressing it opens the menu in the tree, without showing anything on screen, and pressing an item runs it. The Apple menu is left out, and menu items bound to Command-Q or Command-W are refused like those key chords.
- **Native apps:** `set` and `append` write into text views whose value is read-only (the body of a note, a document) through their selection, and give sliders and steppers a number.
- **Native apps:** an app whose windows show almost no elements gets the Electron accessibility switch once, for Electron apps that are not recognised by their bundle.
- **Pictures and pointer (off by default):** `jiaoduan settings pointer on` offers agents `look`, a picture of a tab or an app's window, and `pointer`, real clicks, drags, hovers and scrolls at its pixels on macOS apps, for canvases and other UI the accessibility tree cannot reach. Pointer clicks and drags go through the commit gate, including clicks the tree cannot name; `jiaoduan doctor` checks Screen Recording when they are on.

### Fixed

- **Forms:** radio buttons inside a shadow root are one field named by their fieldset's legend. They were named after their first option, so `fill` could not find the question.

## [0.1.0] - 2026-12-14

The first public release.

### Added

- **Reading:** `fetch` and `read` turn pages, tables and PDFs into Markdown, CSV or JSONL, over plain HTTP first and through Chrome only when a page needs JavaScript.
- **Acting:** `observe` and `act` work with an accessibility tree of `[eN]` refs that survive re-renders, report what changed after each action, and grade every result with an evidence level (`none`, `tree`, `driver`, `network`).
- **Forms:** `form` and `fill` inspect and fill a whole form in one call, including React inputs, comboboxes, long virtual lists, hidden file inputs, dates, ranges and rich text, then read every field back to catch late changes.
- **Native apps:** macOS apps work through the Accessibility API, without moving the pointer or taking focus.
- **Commit gate:** irreversible actions wait for a person. On macOS the daemon asks for Touch ID or the login password before an approval counts. `JIAODUAN_NET_GATE=1` also blocks unarmed and cross-origin writes at the network layer.
- **Secrets:** passwords and TOTP seeds are bound to origins, stored in the macOS Keychain (or a 0600 file on Linux), and masked in every reply.
- **Adapters and plans:** data-only TOML adapters for repeated site tasks, and multi-agent plans that share one browser safely.
- **In-place approval:** on macOS an agent can call `request_approval(gate)` to show the Touch ID sheet for its own paused action, so the person approves without leaving the AI app. Cancelling the sheet rejects the gate.
- **Operator tools:** `jiaoduan init` registers the MCP server with Claude Code, Claude Desktop, Cursor, Antigravity, Gemini CLI, Codex CLI and VS Code; `jiaoduan doctor` checks the setup; `jiaoduan watch` follows every agent step in a terminal and approves or rejects gates there; `jiaoduan settings show-browser on` shows Chrome while agents work; `jiaoduan login`, `gate` and `secret` cover the rest.
- **JiaoduanMenu:** a macOS menu bar app for approving gates, watching a live picture of each tab with the steps agents took, managing secrets, signing in to sites and running checks, with a first-launch setup guide. Each GitHub release carries a universal (Apple silicon and Intel) build; it is not signed with a Developer ID yet.
- **Benchmark:** a published comparison against screenshot and snapshot agents on ten tasks (`bench/`).

[Unreleased]: https://github.com/mooyee0929/jiaoduan/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/mooyee0929/jiaoduan/releases/tag/v0.1.0
