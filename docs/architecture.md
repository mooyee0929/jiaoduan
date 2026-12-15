# Architecture

`jiaoduan` is a screenshot-free browser and UI layer designed for AI agents.

## High-level Design

```text
  MCP Client (stdio) ──▶ mcp/        ─┐
  Human CLI          ──▶ cli/        ─┼─▶ Unix socket ──▶ daemon/ (jiaoduand)
  Menu bar app       ──▶ jiaoduan CLI ┘                        │
                                                               ▼
                                                            engine/
                                            ┌──────────────────┼──────────────────┐
                                            ▼                  ▼                  ▼
                                      backends/web          reading/         backends/mac
                                  (CDP over pipe -> Chrome)  (HTTP/pypdf)    (macOS AX API)
```

## Layers

Code under `src/jiaoduan/` is grouped into layer packages. A package may import from lower layers and from itself, never from a layer above it, so each layer can be read and tested without the ones above. Imports inside `if TYPE_CHECKING:` only name types and are exempt. `tests/test_layers.py` enforces the rule, and a new package must be given a layer there.

| Layer | Package | What it holds |
| --- | --- | --- |
| 0 | `core/` | Shared types and rules with no I/O: the protocol model, error codes, refs and their rebinding, tree pruning and rendering, diffs, `expect` conditions, the commit gate (`gate`), auto-approval rules and their quotas (`rules`), the record of where an agent's text came from (`provenance`), surface claims, traces, and where jiaoduan keeps its files (`paths`). |
| 1 | `reading/` | Reading without a browser: `direct/` (stdlib HTTP, HTML and CSS reader), `extract/` (Markdown, tables and records from a page) and `pdf/` (text layers in a separate process). |
| 1 | `secrets/` | Origin-bound passwords and TOTP seeds: the Keychain or file store, resolution of `{{secret:…}}` and `{{totp:…}}`, and masking. |
| 2 | `forms/` | The generic form model: field schema and the fill-and-read-back loop that every backend's form driver plugs into. |
| 3 | `backends/web/`, `backends/mac/` | One package per platform, each with its own form driver. The web backend drives Chrome over a CDP pipe; the mac backend drives apps over the Accessibility API, and `mac/screen.py` holds its one non-headless part: window pictures and real pointer input. |
| 4 | `adapters/` | Data-only TOML adapters for repeated site tasks. |
| 5 | `engine/` | The `Engine`: chooses a surface, checks claims and gates, and turns tool calls into backend calls with evidence. `pointing` holds `look` and `pointer`, which are off unless the person turns them on. |
| 6 | `daemon/` | `jiaoduand` (`server`), its JSON-lines socket protocol, the `client` that talks to it, the presence check behind approvals and applied rules, how rules are worded for people (`rule_views`), the activity log, and saved settings. |
| 7 | `mcp/` | The MCP server that AI clients launch over stdio; it forwards each tool call to the daemon. |
| 7 | `orchestrator/` | Multi-agent plans that share one browser. |
| 8 | `cli/` | The `jiaoduan` command: operator commands, `init` and `doctor` (`setup`), and `watch`. |

The macOS menu bar app (`macos/JiaoduanMenu`) sits outside the package. It runs the `jiaoduan` command and talks to the daemon socket with the operator role.

## Core Abstractions

1. **Daemon & Single Browser Ownership (`daemon/server.py`, `core/claims.py`)**
   - `jiaoduand` holds the single `--remote-debugging-pipe` Chrome process (no open localhost port).
   - `Claims` assigns each `SurfaceId` to one agent at a time and releases everything automatically when an MCP client disconnects.
   - `SessionLocks` enforces per-origin concurrency limits declared by adapters.

2. **Protocol Boundary (`core/model.py`, `engine/`)**
   - `Engine` talks to platforms strictly through `Backend` and `@runtime_checkable BrowserBackend` protocols, keeping platform details isolated under `backends/web/` and `backends/mac/`.

3. **Two Complementary Ways to Read Pages**
   - **Accessibility Tree (`backends/web/tree.py`, `core/prune.py`, `core/refs.py`)**: merges same-origin + cross-origin iframes and shadow DOM, prunes unnamed wrappers, and rebinds `[eN]` refs across re-renders only on unique `(role, name, scope)` match (`STALE_REF` otherwise). `OBSERVER_JS` tracks `dom_generation` so unchanged pages skip redundant full-tree reads.
   - **Structured Extraction & Fast HTTP (`reading/`)**: `fetch` tries a fast stdlib HTTP + HTML + CSS reader first and falls back to Chrome automatically if JavaScript is needed; `read(mode=...)` extracts clean Markdown, CSV tables, JSONL records, or PDF text layers.

4. **Verification, Safety, and Secrets**
   - **Delivery × Evidence (`core/model.py`, `core/expect.py`, `backends/web/settle.py`)**: every action reports `delivery` (`not_delivered` / `delivered` / `uncertain`), `evidence` (`none` / `tree` / `driver` / `network`), JS/console errors, failed HTTP response snippets, opened popups, pending JS dialogs, and managed downloads.
   - **Defense-in-Depth Commit Gate (`core/gate.py`, `backends/web/netgate.py`)**: UI submit heuristics + in-page `GUARD_JS`, plus optional CDP `Fetch.enable` network-layer interception (`JIAODUAN_NET_GATE=1`) that blocks cross-origin and unarmed mutating requests. Approvals come from `jiaoduan gate approve`, `jiaoduan watch`, the menu bar app, or an agent's `request_approval`, and `jiaoduand` itself asks for Touch ID or the login password before any of them counts (`daemon/presence.py`), because the operator role on the socket is only a claim.
   - **Origin-Bound Secrets (`secrets/`)**: passwords and TOTP seeds live in the macOS Keychain (or `0600` file fallback), resolve only for matching origins via `{{secret:NAME}}` / `{{totp:NAME}}`, and are masked across all daemon replies and errors.

5. **Auto-Approval Rules and Provenance (`core/rules.py`, `core/provenance.py`, `core/gate.py`)**
   - Both modules sit in layer 0 with no I/O. `rules.py` parses and checks a rules file into a `RuleSet` and keeps it in a `RuleBook`, which matches an `Attempt` (agent, where, action, label, clean, blind) and counts each rule's uses in its sliding window. `provenance.py` keeps, per agent, the origins it has read and hashes of every 40-character window of their normalised text, plus the values it has typed on each surface since its last commit there; `taint` turns them into a `Taint` for one commit.
   - A place is written the same way everywhere: `where_of` makes a web surface's address into its origin and a Mac surface into `app:<name>`, and anything else into `""`, which no rule matches.
   - `Gate.require` decides in this order: the `allow` policy returns at once; the `deny` policy refuses; an approved token for the same agent, surface, ref and action is used up and returns; a rule that matches, has quota and has not expired is used, recorded as an `AUTO` request with the rule id, and reported through `Gate.on_auto`; otherwise a pending gate is filed and `COMMIT_GATED` raised with the taint's notes appended. A blind pointer gesture and an empty `where` never match a rule, and an unknown taint counts as unclean.
   - Data flows engine -> provenance -> gate. Every reply the engine hands an agent from a surface (`observe`, `read`, `form`, `look`, `wait`, dialogs, and the result of each action) goes through `Engine.received`, and `fetch` records the fetched URL's origin; both call `Provenance.saw` with the masked text. `act` `set`/`append` and `fill` call `Provenance.typed` with the raw value, before secrets are resolved, so placeholders are cut out. At a commit, `acting.require_commit` (also used by `key` and `pointing`) works out `where`, asks the gate for the trusted places of the rules in force, takes `Provenance.taint` and passes it all to `Gate.require`. A delivered commit calls `Provenance.committed` and releasing a surface calls `released`, which drop that surface's typed values.
   - The daemon owns the lifecycle. `rules_apply`, `rules_status` and `rules_clear` are operator operations; `rules_apply` parses the file, asks the presence check with a line from `rule_views.sheet_reason`, and only then loads the rules into the `Gate`'s `RuleBook`, so they exist only in the daemon's memory. `Gate.on_auto` writes the `auto-approved … by rule …` activity entry, and `_watch_idle` does not stop the daemon while rules are active.
