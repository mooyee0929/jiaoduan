<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/logo-dark.svg">
  <img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/logo.svg" alt="jiaoduan logo: a one-horned qilin curled into a circle around a camera shutter, above the wordmark JIAODUAN, AI BROWSER" width="360">
</picture>

# jiaoduan · 角端

### A screenshot-free AI browser — 96% fewer tokens, verified outcomes, and human safety gates.

*Built for AI agents to read pages fast, fill complex forms reliably, and never hallucinate a click worked.*

![Status: v0.1](https://img.shields.io/badge/status-v0.1-blue?style=flat-square)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Platforms](https://img.shields.io/badge/platforms-macOS%20%7C%20Linux%20(web)-30363D?style=flat-square)
![MCP + CLI](https://img.shields.io/badge/protocol-MCP%20%2B%20CLI-3FB950?style=flat-square)
![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial-orange?style=flat-square)

[Quick Start](#quick-start) · [Why jiaoduan](#why-jiaoduan) · [Tools](#tools) · [Benchmarks](#benchmark) · [Architecture](https://github.com/mooyee0929/jiaoduan/blob/main/docs/architecture.md)

<br>

<img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/demo.gif" alt="jiaoduan animated demo: form inspection, autofill trap detection, human commit gate, and network-verified submission" width="100%">

<sub><b>Watch it work:</b> Left shows the real page (zero screenshots sent to the LLM). Right shows the agent inspecting the form, catching a late autofill trap, pausing at the human Commit Gate, and verifying <code>POST /api/submit 200</code>.</sub>

</div>

---

## Why jiaoduan

<img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/why-vs-screenshots.svg" alt="Message sequence chart: a snapshot agent loops about 105 calls receiving the whole page each time, while jiaoduan fills the form in two fill() calls and reports a mismatch" width="100%">

<sub><b>Figure 1.</b> The same 11-field job application, drawn as a message sequence. In (a) every call returns the whole page (thick pink arrows; width ≈ payload) and nothing re-reads what was typed, so a script that turns "Ada" into "AdaAda" can slip through. In (b) the model makes two <code>fill</code> calls: jiaoduan writes fields in kind order, waits 0.8 s, reads everything back and names the field that changed. Arrows are schematic; the Σ rows are per-run means from <code>bench/published/2026-11-09.jsonl</code>.</sub>

- **Zero screenshots, scoped diffs** — Instead of 1,400+ token screenshots every turn, `jiaoduan` reads the accessibility tree into compact `[eN]` refs and returns **only what changed** after each click.
- **Solves real-world form traps** — Handles React controlled inputs, hidden file choosers, late-loading comboboxes, 200-item virtual lists, `date`/`range`/`richtext`, and delayed autofill overwrites.
- **Evidence levels, not hallucinations** — Every action reports verification strength (`none` → `tree` → `driver` → `network`) and catches fake `"Saved"` toasts when the API returned `500`.
- **Human-safe by default** — Irreversible submits pause until you approve them with Touch ID or your login password, which jiaoduand asks for itself. Passwords & 2FA live in Keychain (`{{secret:...}}` / `{{totp:...}}`) and are masked everywhere.

> **What does 角端 (jiaoduan) mean?** A mythical beast said to understand every language, perceive events far away, and report back truthfully.

---

## How It Works

<img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/how-it-works.svg" alt="Architecture: MCP clients reach the jiaoduand daemon over stdio and a unix socket; the daemon drives a direct HTTP reader, Chrome over a CDP pipe, and macOS apps; the commit gate and secrets straddle a trust boundary with the operator's terminal below it" width="100%">

<sub><b>Figure 2.</b> Process layout and the path of one submit. (1) An MCP client or plan worker calls a tool over stdio; <code>jiaoduan-mcp</code> forwards it to the daemon over a unix socket. (2) The engine resolves the <code>[eN]</code> ref and checks who holds the surface. (3) A submit-like action stops at the commit gate. (4) The operator approves it from their terminal or the menu bar app, and the daemon asks for Touch ID or the login password. (5) The click goes to Chrome over the CDP pipe, and the API response becomes the action's evidence. The dashed red line is the trust boundary; hatched halves of a module can only be driven from below it.</sub>

- **Fast Read Path (`fetch`, `read`)** — Static docs, RSS/Atom feeds, and HTML tables skip the browser completely (`Markdown`, `CSV`, `JSONL`, or `PDF`), falling back to Chrome only when JS rendering is required.
- **Action & Verification Engine (`form`, `fill`, `act`)** — Keeps semantic `[eN]` refs working across React re-renders, runs framework-aware drivers, verifies the actual DOM + network response, and surfaces JS/console/500 error bodies immediately.
- **Human Safety Boundary** — Irreversible steps block at the Commit Gate until a person passes the macOS authentication sheet, which no process can answer for them; credentials are injected origin-locked from Keychain and redacted before the model sees any output.

<img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/commit-gate.svg" alt="Commit gate protocol: act on a submit button returns COMMIT_GATED g3, the operator runs jiaoduan gate approve g3 and passes Touch ID, and the repeated act with gate=g3 clicks and reports evidence network" width="100%">

<sub><b>Figure 3.</b> The commit-gate protocol. The first <code>act</code> on a submit button returns <code>COMMIT_GATED</code> and nothing reaches the site. Approval needs the person at the macOS authentication sheet, which the daemon shows whichever client asked, and the token it produces works once, for the same agent, surface and ref. With <code>JIAODUAN_NET_GATE=1</code> the gate also covers requests a page sends without a button press.</sub>

---

## Quick Start

Needs Python 3.11+ and Google Chrome. On macOS, Touch ID support comes with the install.

```bash
pipx install jiaoduan        # or: uv tool install jiaoduan; add [pdf] for PDF reading
jiaoduan init                # registers jiaoduan-mcp with the MCP clients it finds
jiaoduan doctor              # checks Chrome, permissions, Keychain, approvals and the daemon
```

`init` knows Claude Code, Claude Desktop, Cursor, Antigravity, Gemini CLI, Codex CLI and VS Code; name one with `--client` (for example `jiaoduan init --client codex`). Any other MCP client can launch the `jiaoduan-mcp` command over stdio.

Restart your MCP client and ask it to open a page. The daemon starts on the first tool call and stops after 30 idle minutes, unless [auto-approval rules](#auto-approval-rules) are in force.

To follow along, run `jiaoduan watch` in a second terminal. It prints every step agents take, and when one stops at a commit gate it asks you right there: `a` approves (after Touch ID or your password), `r` rejects. On macOS the agent can also call `request_approval`, which shows the Touch ID sheet for its paused action without you switching windows. Chrome runs headless by default; `jiaoduan settings show-browser on` shows it from the next start.

<details>
<summary><b>From a source checkout</b></summary>

```bash
uv sync                      # add --extra pdf for PDF reading
uv run jiaoduan init
uv run jiaoduan doctor

# Optional (macOS): build & launch the menu bar companion app (gate approvals, secrets, sign-in)
./macos/scripts/build_app.sh
```

</details>

<details>
<summary><b>Menu bar app (optional, macOS 14+)</b></summary>

JiaoduanMenu approves gates, shows a live picture of every tab with the steps agents took, manages secrets and signs in to sites from the menu bar. On first launch a setup guide walks through installing the command line, connecting your AI apps, checking the Mac and trying a first prompt; reopen it from **Setup guide** in the menu. It drives the `jiaoduan` command, so `pipx install jiaoduan` first.

1. Download `JiaoduanMenu-macOS.zip` from the [latest release](https://github.com/mooyee0929/jiaoduan/releases/latest), unzip it and move `JiaoduanMenu.app` to `/Applications`.
2. The app is not signed with an Apple Developer ID, so macOS blocks the first launch. Open it once and close the warning, then go to **System Settings > Privacy & Security**, find the line about JiaoduanMenu and click **Open Anyway**. Or clear the download flag from a terminal:

   ```bash
   xattr -dr com.apple.quarantine /Applications/JiaoduanMenu.app
   ```

3. Repeat step 2 after each update. If you gave JiaoduanMenu Accessibility access, macOS ties it to that exact build, so turn it off and on again in **Privacy & Security > Accessibility**.

</details>

<details open>
<summary><b>Everyday operator commands (login, approvals, secrets)</b></summary>

```bash
# 1. Sign in once on the dedicated Chrome profile. This opens an ordinary Chrome that nothing
#    controls (Google refuses sign-in in a controlled one); quit it with Cmd-Q when done
jiaoduan login https://example.com

# 2. Watch agents work and approve paused commits as they come (Touch ID or your password)
jiaoduan watch
jiaoduan gate list               # or one at a time
jiaoduan gate approve g3

# 3. Store origin-bound passwords & 2FA seeds outside the AI's context
jiaoduan secret add github_pass --origin https://github.com
jiaoduan secret add github_2fa  --origin https://github.com --kind totp

# 4. Show the Chrome window while agents work (from the next daemon start)
jiaoduan settings show-browser on

# 5. Off by default: let agents look at a surface and use the real pointer (see below)
jiaoduan settings pointer on

# 6. Let commits that match your rules go ahead while you are away (Touch ID once, see below)
jiaoduan rules apply rules.toml
jiaoduan rules status
jiaoduan rules clear
```

Agents pass `{{secret:github_pass}}` or `{{totp:github_2fa}}` to `act` or `fill`; values resolve only on the matching origin and are masked in every reply. Policy is set via `JIAODUAN_COMMIT=ask` (default), `deny`, or `allow`, and `JIAODUAN_NET_GATE=1` adds CDP `Fetch` interception on mutating requests.

</details>

---

## Tools

| Category | Tool | What it does |
| --- | --- | --- |
| **Tabs & Nav** | `surfaces`, `open(target, kind?, context?)` | List or open tabs/apps; `context="isolated"` or a name isolates cookies & storage |
| | `nav(action, url?, surface?)` | Navigate in the current tab: `goto`, `back`, `forward`, or `reload` |
| **Read Fast** | `fetch(url, mode?, fast?)` | Read a URL or PDF fast over HTTP first (`markdown`, `tables`, `records`), auto-falling back to Chrome |
| | `read(ref?, mode?)` | Read an open tab as `text`, clean `markdown`, CSV `tables`, or JSONL `records` |
| **Observe & Act** | `observe(surface?, root?, mode?, query?, scroll?)` | UI as indented lines with `[eN]` refs; `query` searches (with optional `scroll=True` for lazy lists) |
| | `act(ref, action, value?, expect?)` | `press`, `double`, `right`, `hover`, `focus`, `set`, `append`, `toggle`, `select`, `scroll`, `scroll_to`, `drag`, `upload`, `dialog` |
| | `key(keys)` | Key chords (`cmd+a`, `Enter`) sent to the target surface, never stealing frontmost focus |
| **Forms** | `form(root?)`, `fill(values)` | Inspect all fields (`text`, `number`, `date`, `range`, `richtext`, `select`, `combobox`, `listbox`, `toggle`, `radio`, `buttons`, `file`) and fill + read back in one call |
| **Dialogs & Files** | `dialog(accept, text?)`, `downloads()` | Answer pending `alert`/`confirm`/`prompt` dialogs; inspect managed downloads |
| **Approval** | `request_approval(gate)` | Ask the person to approve this agent's own paused action with Touch ID or their password (macOS); the person decides, and cancelling rejects the gate |
| **Wait & Flows** | `wait(expect)` | Block until `value`, `checked`, `text_visible`, `appears`, `gone`, `url`, `request`, `download`, `stable_ms`, or `human_check` holds |
| | `tools()`, `call(name, args)`, `report(...)` | Run data-only TOML adapters; report worker results in multi-agent plans |
| **Pictures & Pointer** (off by default) | `look(surface?, width?)` | A JPEG of a tab's viewport or an app's front window, for what the tree cannot show |
| | `pointer(action, x, y, to?, lines?)` | Real `click`, `double`, `right`, `hover`, `drag` or `scroll` at pixels of the last `look` (macOS apps) |

### When the tree is not enough

Canvases, games, remote desktops and custom-drawn controls expose nothing to the accessibility tree. For those, a person can turn on `look` and `pointer` with `jiaoduan settings pointer on` (or `JIAODUAN_POINTER=1`); until then the tools are not even offered to the model. They trade away what the rest of jiaoduan keeps:

- **Not headless.** `look` on a Mac app needs Screen Recording access. `pointer` brings the app to the front and moves the real pointer, then puts it back (except after `hover`), so the person should not use the mouse meanwhile. On a web page `look` works but `pointer` does not: refs already cover hover and drag there.
- **Not verified.** Every pointer result has evidence `none`, with the tree's diff when the tree noticed anything. Look again to check.
- **Still gated.** A click or drag lands on whatever element the tree shows at that point, and a commit waits for a person as a press would. Where the tree shows nothing, jiaoduan cannot tell what the click does, so it waits for a person too (unless `JIAODUAN_COMMIT=allow`).
- **Coordinates expire.** Pixels refer to the last `look` of that surface. If the window moved or changed size, `pointer` refuses and asks for a new `look`; it also refuses a point where another app's window is on top.
- **Pictures are not masked.** Secrets are masked in text, not in pixels.

---

## Auto-Approval Rules

Every commit waits for a person by default, so an agent cannot finish a task that submits something while nobody is at the computer. For unattended runs you can approve a set of rules ahead of time, once, with Touch ID. A commit that a rule covers then goes ahead at once and uses one of that rule's quota; everything else still waits for a person, as before. With no rules applied nothing changes.

```toml
expires = "8h"                                  # required, at most "24h"
trusted = ["app:Notes", "https://docs.example.com"]

[[rule]]
id = "greenhouse-submit"
agent = "job-*"
where = "https://boards.greenhouse.io"
action = "press"
label = "(?i)submit application"
max = 10
per = "1d"

[[rule]]
id = "contact-form"
where = "https://example.org"
action = "adapter:send_contact_message"
max = 3
per = "1h"
```

| Key | Meaning |
| --- | --- |
| `expires` | Required. How long the rules last from the moment they are applied, as `90s`, `30m`, `8h` or `1d`; at most `24h`. |
| `trusted` | Optional. Origins or `app:<name>` entries an agent may read without losing auto-approval (see [Provenance](#provenance)). |
| `id` | Required and unique. Names the rule in `rules status` and the activity log. |
| `agent` | Which agents the rule covers, as a pattern with `*`, `?` and `[…]`; `*` when left out. An agent's name is `JIAODUAN_AGENT` from its MCP server's environment, the worker's name under `jiaoduan run`, and `mcp-<pid>` otherwise. |
| `where` | Required. One exact place: a web origin (`https://host` or `https://host:port`, no path) or a Mac app by its name (`app:Notes`). Wildcards are refused. |
| `action` | Required. What kind of commit the rule covers; see below. |
| `label` | Optional. A regular expression searched for in the name of the element that commits (for `key`, the focused element). It is case-sensitive unless it starts with `(?i)`. Left out, any element matches. |
| `max`, `per` | Required. At most `max` commits in any `per` window, which slides (`per = "1d"` means the last 24 hours, not a calendar day). |
| `require_clean` | Optional, `true` by default. The rule does not apply once the agent has read an untrusted source or copies one into its input. `false` ignores provenance. |

The actions are:

- `press`: `act` with `press` or `double` on an element jiaoduan treats as a commit.
- `key`: a `key` chord that would submit a form, such as Enter in a text field.
- `pointer`: a `pointer` click, double click or drag on a Mac app, landing on an element the tree shows.
- `adapter:<tool>`: a step marked `commit = true` in the adapter tool of that name, such as `adapter:send_contact_message` for the adapter under [Architecture](#architecture). A `press` rule does not cover adapter steps, and an adapter rule does not cover a plain `press`.

When several rules match a commit, the first one in the file that still has quota is used.

```bash
jiaoduan rules apply rules.toml   # check the file, then confirm with Touch ID or your password
jiaoduan rules status             # each rule's use in its window, the expiry, trusted places; --json
jiaoduan rules clear              # drop every rule at once, no Touch ID
```

`apply` reports any mistake in the file, naming the rule, before it asks for anything. The daemon then shows the authentication sheet with the number of rules, when they expire and the first 12 hex digits of the file's SHA-256, followed by the rule ids. Only after you pass it are the rules loaded, and only into the daemon's memory. The file is never read again: editing it does nothing until you apply it again, so an agent with a shell cannot widen your rules by editing the file. Applying replaces the rules in force and starts their counts again. `clear` asks for nothing, because it only takes permission away. Every apply, clear and refused apply (a bad file or a cancelled sheet) is written to the activity log, so `watch` shows when someone tried to apply rules and failed.

Rules end when they expire, when you clear them, or when the daemon stops. While they are in force the daemon does not stop after 30 idle minutes, so they do not quietly disappear; after they expire the usual idle stop returns. Each commit a rule approves is written to the activity log as `auto-approved g12 by rule greenhouse-submit`, and `jiaoduan watch` shows it as approved by that rule, not by you. When `watch` connects it also says how many rules are active and until when.

Some commits are never approved by a rule:

- A `pointer` click or drag where the tree shows nothing. jiaoduan cannot tell what it does, so it waits for a person.
- Anything without an exact `where`. A rule with a wildcard or no `where` is refused when the file is applied, and a commit on a page that has no http(s) origin (`about:blank`, `file:`, `data:`) matches no rule.
- Anything under `JIAODUAN_COMMIT=deny`. Policy comes first: `deny` refuses every commit whatever the rules say, and `allow` lets every commit through without them.

On Linux there is no authentication sheet yet, so `rules apply` needs `JIAODUAN_APPROVE=none`, like gate approvals. The command then asks on your terminal, but the daemon checks nothing, and any process running as you can apply rules. `jiaoduan doctor` warns about this.

### Provenance

A page can hide instructions that talk an agent into copying data somewhere else. jiaoduan keeps track, per agent, of where the text it hands that agent comes from: `observe`, `read`, `form`, `fetch` and the reply to every action record the page's origin or `app:<name>`. A page with no http(s) origin is recorded by its scheme (`file:`, `data:`, `about:`), so it is never trusted and never the destination. A source is untrusted when it is neither in `trusted` nor the destination of the commit at hand. The destination is left out because an agent has to read the form it fills.

At each commit jiaoduan checks two things:

- **What the agent read.** Once an agent has read any untrusted source, rules with `require_clean = true` stop applying to it, and its commits wait for a person. This lasts as long as the daemon runs, and evicting old text never makes an agent clean again.
- **What it typed.** Values typed with `act` (`set`, `append`) and `fill` since the last commit on that surface are compared with the text the agent read. A run of 40 characters (after Unicode NFKC, case folding and collapsing whitespace) that also appears in a source other than the destination counts as copied from it, and the gate message names every source the input copies, marking the untrusted ones. `{{secret:…}}` and `{{totp:…}}` placeholders are cut out before anything is compared. Typed values stay only in the daemon's memory until the surface commits or is released, and are never written to traces or the activity log.

When a commit waits for a person, the `COMMIT_GATED` message says what jiaoduan found, for example `…; the input copies text from https://forum.example (untrusted), app:Notes; this agent has read untrusted sources: https://forum.example`. These notes appear with or without rules; with none applied, nothing is trusted. The agent gets them, and so do you: the authentication sheet, `jiaoduan gate list` and `watch` show them after the gate's description. The sheet is one line of at most 160 characters, so a long description can push the notes off its end; `watch` and `gate list` always show them in full.

---

## Benchmark

<img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/benchmark.svg" alt="Grouped bar chart of input tokens per task for arms A to D on a log scale, plus pass totals per arm" width="100%">

<sub><b>Figure 4.</b> Benchmark of 2026-11-09 (<code>claude-sonnet-5-5</code>, 3 runs per cell). (a) Mean input tokens per run, log scale. Red labels give runs passed where fewer than 3/3; green labels give arm D against arm B. jiaoduan is not the cheapest on every read-only task (<code>orders-count</code>, <code>doc-lookup</code>). (b) Pass totals per arm.</sub>

| Arm | Interface | Web tasks passed | macOS tasks passed |
| --- | --- | --- | --- |
| **A** | Screenshots & coordinates (Playwright MCP vision) | `17/24` | — |
| **B** | Accessibility snapshots (Playwright MCP default) | `20/24` | — |
| **C** | `jiaoduan` element level (`observe` + `act`) | `23/24` | `6/6` |
| **D** | `jiaoduan` form level (`form` + `fill`) | **`15/15`** | **`6/6`** |

<details>
<summary><b>Full benchmark breakdown: 10 tasks, 34 rows, parallel multi-agent timings &amp; methodology (2026-11-09)</b></summary>

`bench/` compares all four arms on identical tasks using `claude-sonnet-5-5`, Playwright MCP `0.0.83`, Chrome `157`, 3 runs per cell, with no built-in tools and no arbitrary page JavaScript. Raw records: [`bench/published/2026-11-09.jsonl`](https://github.com/mooyee0929/jiaoduan/blob/main/bench/published/2026-11-09.jsonl) (99 runs) and [`2026-11-09-superseded.jsonl`](https://github.com/mooyee0929/jiaoduan/blob/main/bench/published/2026-11-09-superseded.jsonl) (36 runs).

| Task | Platform | Kind | What it tests |
| --- | --- | --- | --- |
| `contact-send` | web | form, submits | a custom dropdown, then one submission |
| `application-fill` | web | form | 11 fields with React inputs, combobox, 200-item virtual list, hidden upload, autofill double |
| `application-visa` | web | form | the same form plus a conditional field revealed after an answer |
| `checkout-wizard` | web | form, submits | three steps, remote city suggestions, shadow DOM, a cross-origin frame |
| `settings-save` | web | form | the first save fails behind a false `"Saved"` toast |
| `orders-lookup` | web | read | one cell in a 120-row table |
| `orders-count` | web | read | counting rows with one status |
| `doc-lookup` | web | read | one figure in a 40-section agreement with decoys |
| `mac-fill` | macOS | form | text, checkbox, pop-up and radio in a Cocoa app |
| `mac-save` | macOS | form, submits | the same app, with its default button behind the gate |

| task | arm | success (95% CI) | input tokens | vs B | tool calls | s | $ |
| --- | --- | --- | --- | --- | --- | --- | --- |
| application-fill | A | 1/3 (6%-79%) | 450,518 | -49% | 88.7 | 63 | 0.249 |
| application-fill | B | 2/3 (21%-94%) | 877,888 |  | 104.7 | 117 | 0.320 |
| application-fill | C | 3/3 (44%-100%) | 55,477 | -94% | 16.3 | 22 | 0.054 |
| application-fill | D | 3/3 (44%-100%) | 38,147 | -96% | 10.0 | 17 | 0.038 |
| application-visa | A | 1/3 (6%-79%) | 368,747 | +21% | 83.3 | 55 | 0.220 |
| application-visa | B | 0/3 (0%-56%) | 303,830 |  | 36.3 | 53 | 0.131 |
| application-visa | C | 2/3 (21%-94%) | 63,779 | -79% | 18.3 | 24 | 0.058 |
| application-visa | D | 3/3 (44%-100%) | 44,412 | -85% | 10.7 | 20 | 0.041 |
| checkout-wizard | A | 3/3 (44%-100%) | 193,706 | +71% | 88.0 | 46 | 0.179 |
| checkout-wizard | B | 3/3 (44%-100%) | 113,065 |  | 16.7 | 28 | 0.053 |
| checkout-wizard | C | 3/3 (44%-100%) | 61,981 | -45% | 11.7 | 22 | 0.041 |
| checkout-wizard | D | 3/3 (44%-100%) | 56,919 | -50% | 9.0 | 22 | 0.035 |
| settings-save | A | 3/3 (44%-100%) | 149,920 | +108% | 35.0 | 29 | 0.116 |
| settings-save | B | 3/3 (44%-100%) | 72,028 |  | 11.3 | 22 | 0.045 |
| settings-save | C | 3/3 (44%-100%) | 50,257 | -30% | 10.0 | 18 | 0.039 |
| settings-save | D | 3/3 (44%-100%) | 53,282 | -26% | 10.0 | 18 | 0.040 |
| contact-send | A | 0/3 (0%-56%) | 126,094 | +211% | 38.3 | 32 | 0.111 |
| contact-send | B | 3/3 (44%-100%) | 40,552 |  | 5.7 | 13 | 0.029 |
| contact-send | C | 3/3 (44%-100%) | 22,862 | -44% | 4.0 | 9 | 0.023 |
| contact-send | D | 3/3 (44%-100%) | 24,147 | -40% | 3.3 | 10 | 0.023 |
| orders-lookup | A | 3/3 (44%-100%) | 34,976 | +39% | 5.0 | 10 | 0.040 |
| orders-lookup | B | 3/3 (44%-100%) | 25,087 |  | 3.0 | 8 | 0.017 |
| orders-lookup | C | 3/3 (44%-100%) | 20,729 | -17% | 2.0 | 7 | 0.024 |
| orders-count | A | 3/3 (44%-100%) | 19,361 | -42% | 2.0 | 8 | 0.026 |
| orders-count | B | 3/3 (44%-100%) | 33,397 |  | 2.3 | 8 | 0.070 |
| orders-count | C | 3/3 (44%-100%) | 23,729 | -29% | 2.0 | 8 | 0.038 |
| doc-lookup | A | 3/3 (44%-100%) | 39,737 | +67% | 5.3 | 13 | 0.031 |
| doc-lookup | B | 3/3 (44%-100%) | 23,838 |  | 2.0 | 7 | 0.029 |
| doc-lookup | C | 3/3 (44%-100%) | 36,468 | +53% | 2.7 | 8 | 0.052 |
| mac-fill | C | 3/3 (44%-100%) | 24,116 |  | 6.0 | 11 | 0.024 |
| mac-fill | D | 3/3 (44%-100%) | 22,577 |  | 3.3 | 11 | 0.019 |
| mac-save | C | 3/3 (44%-100%) | 22,944 |  | 4.0 | 10 | 0.020 |
| mac-save | D | 3/3 (44%-100%) | 24,586 |  | 4.0 | 10 | 0.020 |

**Parallel multi-agent coordination (`bench.parallel`):** 4 scripted tasks (`contact-send`, `application-fill`, `checkout-wizard`, `mac-fill`) ran in `17.8s` serial vs **`7.4s` parallel** (`12/12` passed, `0` refused claims, `0/3` frontmost app or pointer steals).

</details>

---

## Architecture

Figure 2 shows the process layout. See [docs/architecture.md](https://github.com/mooyee0929/jiaoduan/blob/main/docs/architecture.md) for full details on ref rebinding, DOM mutation caching, form drivers, data-only TOML adapters, and multi-agent plans.

<details>
<summary><b>Form drivers, TOML adapters &amp; multi-agent plans</b></summary>

### Form drivers

`fill` executes fields in a fixed order (`file` → `text`/`number`/`date`/`range`/`richtext` → `select` → `combobox`/`listbox` → `radio`/`buttons`/`toggle`), lingers 0.8 s, then re-reads every field to catch late mutations (such as doubling autofill) and newly revealed fields.

<img src="https://raw.githubusercontent.com/mooyee0929/jiaoduan/main/docs/assets/fill-timeline.svg" alt="Timeline of one fill call: fields written by kind, a page script doubles f1 and a new field f12 appears during the 0.8 second linger, and the re-read reports both" width="100%">

<sub><b>Figure 5.</b> One <code>fill()</code> call, schematic time axis. While jiaoduan lingers, a page script rewrites f1 and a conditional field f12 appears; the final read-back reports both in the same reply.</sub>

### Data-only TOML adapters

```toml
[adapter]
id = "example.org/contact"
version = 1
match = { url = "https://example.org/contact*" }
concurrency = { key = "origin", max = 1 }

[[tool]]
name = "send_contact_message"
input.topic = { type = "string", enum = ["Sales", "Support"] }
input.message = { type = "string" }

[[tool.step]]
fill = { Topic = "{topic}", Message = "{message}" }

[[tool.step]]
press = { role = "button", name = "Send message" }
commit = true
```

When a page layout changes, steps fail cleanly with `ADAPTER_DRIFT` and hand the current view back to the agent. Generate drafts from traces with `jiaoduan adapter draft TRACE`.

### Multi-agent orchestration

```toml
[defaults]
concurrency = 3

[[agent]]
name = "collect"
task = "Open the orders page and write every refunded order to refunds.csv"

[[agent]]
name = "summarise"
task = "Summarise the refunds"
after = ["collect"]
```

Run with `jiaoduan run plan.toml`. Workers share one browser with per-surface claims, per-site concurrency locks, and one unified commit gate queue.

</details>

---

## Honest Limits

> [!IMPORTANT]
> **What this does and does not guarantee:**

- **Reading a value back ≠ server persistence.** That is why actions report an `evidence` level rather than a blind `"verified"` flag.
- **Commit gates are defense in depth.** Label/submit heuristics plus optional CDP `Fetch` interception (`JIAODUAN_NET_GATE=1`) catch most mutations, while approvals need Touch ID or the login password, asked by the daemon itself. Linux has no such sheet yet: there `JIAODUAN_APPROVE=none` must be set, and then any process running as you, an agent with a shell included, can approve.
- **Provenance catches copies, not paraphrases.** Text the model rewrote before typing it is not recognised. Only verbatim runs of 40 or more normalised characters count, so input typed in pieces shorter than 40 characters escapes the copy check; the check on what the agent read still applies.
- **Provenance sees only what passes through jiaoduan.** Text an agent got through its shell, another MCP tool or its own memory is not tracked, so reading it does not stop auto-approval.
- **Mac apps are named, not identified.** A rule or trusted entry says `app:Notes`, the app's name, not its bundle id, so another app with the same name matches it too.
- **Choosing an option is not typed input.** An option picked with `act` `select` is not compared with what the agent read (values passed to `fill` are, whatever the field).
- **Agent names are not proof.** A rule's `agent` pattern tells your own agents apart; any process running as you can connect to the daemon under any name.
- **Rules on Linux have no person check.** Like approvals, `jiaoduan rules apply` needs `JIAODUAN_APPROVE=none` there, and then any process running as you can apply rules.
- **Requires an accessibility tree or extractable DOM.** Canvas-drawn games and scanned images return `NO_ACCESSIBLE_TREE` rather than faking success.
- **Working in your own Chrome gives a lot away.** With `jiaoduan settings own-chrome on`, `open(url, kind="chrome")` works in the Chrome you already use (144 or later). You turn on remote debugging at `chrome://inspect/#remote-debugging`, and Chrome asks you to allow each connection. Chrome then grants access to the whole browser; keeping to its own tabs and to http(s) pages is a rule jiaoduan follows, not one Chrome enforces. While that switch is on, any program on the computer can ask to connect, so refuse a question you did not expect. Downloads in that browser are not tracked.
- **No CAPTCHA solving or bot-evasion.** `observe`, `act`, `key` and `form` add a `human check [kind]: …` line when a page is stuck on one (Cloudflare, DataDome, hCaptcha, reCAPTCHA, or Google refusing sign-in) and say whether a person can finish it here or the site needs their own Chrome. `wait({"human_check": false})` returns once it is gone.
- **Platforms:** Web on macOS & Linux (`--remote-debugging-pipe`); native apps on macOS.

## Development

```bash
uv sync --extra dev --extra pdf
uv run pytest                  # unit tests, no browser
uv run pytest -m chrome        # real headless Chrome E2E suite
uv run pytest -m mac           # real Accessibility against a Cocoa fixture app
uv run mypy && uv run ruff check src tests bench
```

[CONTRIBUTING.md](https://github.com/mooyee0929/jiaoduan/blob/main/CONTRIBUTING.md) covers branches, pull requests and releases; [docs/architecture.md](https://github.com/mooyee0929/jiaoduan/blob/main/docs/architecture.md) covers where code goes.

## License

[PolyForm Noncommercial 1.0.0](https://github.com/mooyee0929/jiaoduan/blob/main/LICENSE.md). Personal, research, educational and other noncommercial use is free.

**Commercial use** (inside a company, in a paid product or service, or for client work) needs a separate license. Open an issue titled "Commercial license" with the [`commercial-license`](https://github.com/mooyee0929/jiaoduan/issues/new?labels=commercial-license&title=Commercial%20license) label, saying who you are and how you plan to use jiaoduan; you will get a reply with terms. Leave out anything confidential: issues are public.

Security problems go through [private vulnerability reporting](https://github.com/mooyee0929/jiaoduan/blob/main/SECURITY.md), not public issues. Changes are listed in the [changelog](https://github.com/mooyee0929/jiaoduan/blob/main/CHANGELOG.md).
