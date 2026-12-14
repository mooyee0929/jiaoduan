# Architecture

`jiaoduan` is a screenshot-free browser and UI layer designed for AI agents.

## High-level Design

```text
  MCP Client (stdio) ──▶ mcp_server.py ─┐
  Human CLI          ──▶ cli.py        ─┼─▶ Unix socket ──▶ daemon.py (jiaoduand)
                                                               │
                                                               ▼
                                                           engine.py
                                            ┌──────────────────┼──────────────────┐
                                            ▼                  ▼                  ▼
                                     BrowserBackend         Direct/PDF         MacBackend
                                  (CDP over pipe -> Chrome)  (HTTP/pypdf)    (macOS AX API)
```

## Core Abstractions

1. **Daemon & Single Browser Ownership (`daemon.py`, `claims.py`)**
   - `jiaoduand` holds the single `--remote-debugging-pipe` Chrome process (no open localhost port).
   - `Claims` assigns each `SurfaceId` to one agent at a time and releases everything automatically when an MCP client disconnects.
   - `SessionLocks` enforces per-origin concurrency limits declared by adapters.

2. **Protocol Boundary (`model.py`, `engine.py`)**
   - `Engine` talks to platforms strictly through `Backend` and `@runtime_checkable BrowserBackend` protocols, keeping platform details isolated under `backends/web/` and `backends/mac/`.

3. **Two Complementary Ways to Read Pages**
   - **Accessibility Tree (`backends/web/tree.py`, `prune.py`, `refs.py`)**: merges same-origin + cross-origin iframes and shadow DOM, prunes unnamed wrappers, and rebinds `[eN]` refs across re-renders only on unique `(role, name, scope)` match (`STALE_REF` otherwise). `OBSERVER_JS` tracks `dom_generation` so unchanged pages skip redundant full-tree reads.
   - **Structured Extraction & Fast HTTP (`extract/`, `direct/`, `pdf/`)**: `fetch` tries a fast stdlib HTTP + HTML + CSS reader first and falls back to Chrome automatically if JavaScript is needed; `read(mode=...)` extracts clean Markdown, CSV tables, JSONL records, or PDF text layers.

4. **Verification, Safety, and Secrets**
   - **Delivery × Evidence (`model.py`, `expect.py`, `backends/web/settle.py`)**: every action reports `delivery` (`not_delivered` / `delivered` / `uncertain`), `evidence` (`none` / `tree` / `driver` / `network`), JS/console errors, failed HTTP response snippets, opened popups, pending JS dialogs, and managed downloads.
   - **Defense-in-Depth Commit Gate (`gate.py`, `backends/web/netgate.py`)**: UI submit heuristics + in-page `GUARD_JS`, plus optional CDP `Fetch.enable` network-layer interception (`JIAODUAN_NET_GATE=1`) that blocks cross-origin and unarmed mutating requests. Approvals come from `jiaoduan gate approve` or the menu bar app, and `jiaoduand` itself asks for Touch ID or the login password before any of them counts (`presence.py`), because the operator role on the socket is only a claim.
   - **Origin-Bound Secrets (`secrets/`)**: passwords and TOTP seeds live in the macOS Keychain (or `0600` file fallback), resolve only for matching origins via `{{secret:NAME}}` / `{{totp:NAME}}`, and are masked across all daemon replies and errors.
