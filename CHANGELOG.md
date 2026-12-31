# Changelog

All notable changes to jiaoduan are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/); while jiaoduan is at 0.x, a minor version may change behaviour.

## [Unreleased]

### Added

- **Your own Chrome (off by default):** `jiaoduan settings own-chrome on` lets agents open a site with `kind="chrome"` in the Chrome a person already uses, with its sign-ins, for sites that refuse the one jiaoduan runs. It uses Chrome's own remote debugging switch (Chrome 144 or later, `chrome://inspect/#remote-debugging`), and Chrome asks the person to allow each connection. jiaoduan works only in tabs it opened and the ones those open, opens only http and https pages, leaves download settings alone, and disconnects without closing the browser.
- **CLI:** `jiaoduan show <surface>` brings a tab, and the Chrome it is in, to the front for the person.
- **Web:** `observe`, `act`, `key` and `form` report a page stuck on a human check as `human check [kind]: …`: a Cloudflare page or unanswered Turnstile, DataDome, hCaptcha, reCAPTCHA, or Google refusing sign-in. `wait({"human_check": false})` holds until it is gone. jiaoduan does not try to pass any of them.

### Fixed

- **Operator tools:** `jiaoduan login` opens an ordinary Chrome on the agents' profile, with no debugging connection. Google answered "Couldn't sign you in" in the controlled one. The command returns when that Chrome quits, and waits for the daemon's Chrome to let go of the profile first.

## [0.2.0] - 2026-12-20

### Added

- **Native apps:** the menu bar is part of every app's tree. A closed menu shows only its title; pressing it opens the menu in the tree, without showing anything on screen, and pressing an item runs it. The Apple menu is left out, and menu items bound to Command-Q or Command-W are refused like those key chords.
- **Native apps:** `set` and `append` write into text views whose value is read-only (the body of a note, a document) through their selection, and give sliders and steppers a number.
- **Native apps:** an app whose windows show almost no elements gets the Electron accessibility switch once, for Electron apps that are not recognised by their bundle.
- **Pictures and pointer (off by default):** `jiaoduan settings pointer on` offers agents `look`, a picture of a tab or an app's window, and `pointer`, real clicks, drags, hovers and scrolls at its pixels on macOS apps, for canvases and other UI the accessibility tree cannot reach. Pointer clicks and drags go through the commit gate, including clicks the tree cannot name; `jiaoduan doctor` checks Screen Recording when they are on.
- **Auto-approval rules:** a rules file names which commits may go ahead without asking: an agent pattern, one exact origin or `app:<name>`, an action (`press`, `key`, `pointer` or `adapter:<tool>`), an optional label pattern, and a quota of `max` uses per sliding `per` window. A rule set expires after at most 24 hours. A `where` with a wildcard, or none, is refused, and a pointer gesture where the tree shows nothing is never auto-approved. Each commit a rule approves is logged as `auto-approved g12 by rule <id>`. With no rules applied, every commit waits for a person as before.
- **Provenance:** the daemon remembers, per agent, which origins and apps it has read text from through jiaoduan, and keeps the values typed with `act` and `fill` in memory until the surface commits or is released. A rule with `require_clean` (the default) does not apply once the agent has read a source that is neither trusted nor the commit's destination. Typed input that repeats 40 or more normalised characters of something the agent read is reported with the source it came from. Secret and TOTP placeholders are left out, and typed values are never logged.
- **Operator tools:** `jiaoduan rules apply <file>` checks a rules file, asks for Touch ID or the login password, and loads the rules into the daemon's memory, replacing earlier ones; editing the file afterwards changes nothing. `jiaoduan rules status` (`--json`) shows each rule's use and the expiry, and `jiaoduan rules clear` drops them all without a check. The daemon does not stop for being idle while rules are in force.
- **Operator tools:** `jiaoduan watch` shows commits a rule approved apart from those a person approved, and says how many rules are active when it connects. `jiaoduan doctor` warns that with `JIAODUAN_APPROVE=none` any process can apply rules as well as approve gates. The daemon's operator snapshot now includes the rules in force, for clients such as the menu bar app.

### Changed

- **Commit gate:** a `COMMIT_GATED` message now carries provenance notes after the action: which sources the input copies text from, marking the untrusted ones, and which untrusted sources the agent has read. The authentication sheet, `jiaoduan gate list`, `watch` and the operator snapshot show the same notes.
- **Adapters:** a step marked `commit = true` goes to the gate as `adapter:<tool>`, so only a rule naming that adapter tool can approve it; a `press` rule does not.
- **MCP:** the server instructions tell agents a commit may go through at once under a rule the person applied, or still return `COMMIT_GATED`.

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

[Unreleased]: https://github.com/mooyee0929/jiaoduan/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/mooyee0929/jiaoduan/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/mooyee0929/jiaoduan/releases/tag/v0.1.0
