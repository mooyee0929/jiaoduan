# Security Policy

jiaoduan drives a real browser with your sign-ins, fills and submits forms, and stores passwords and 2FA seeds. A flaw here can cost someone money or an account, so reports are welcome and taken seriously.

## Reporting a vulnerability

Report privately through GitHub: open the repository's **Security** tab and choose **Report a vulnerability**, or go to <https://github.com/mooyee0929/jiaoduan/security/advisories/new>. Please do not open a public issue for a security problem.

A useful report says:

- what an attacker controls (a web page, an agent's tool calls, another local process, …)
- what they get (a commit without approval, a secret value, a request to another origin, …)
- the steps or a small proof of concept, and the jiaoduan, macOS or Linux, and Chrome versions

You should get a first reply within 7 days. Fixes go into the next release, and the advisory is published once a fixed version is out, with credit if you want it.

## Supported versions

Only the latest release gets security fixes while jiaoduan is at 0.x.

## What jiaoduan tries to guarantee

These are the boundaries worth attacking. A way around any of them is a vulnerability:

- **Commit gate.** An action jiaoduan classifies as a commit (submit, pay, send, delete, …) does not reach the site unless a person approves it, or it matches a rule the person applied with Touch ID. On macOS the daemon asks for Touch ID or the login password before any approval or rule set counts, whichever client asked; no agent or local process should be able to approve on its own.
- **Auto-approval rules.** Rules are loaded only after that same check, on a sheet naming how many rules there are, when they expire and the start of the file's SHA-256. They live in the daemon's memory and the file is never read again, so no agent can change the rules in force; it can only ask the person to apply new ones. A rule covers only its agent pattern, its one exact origin or app, its action and label, at most `max` times in any `per` window, and never past its expiry, which is at most 24 hours. A pointer gesture where the tree shows nothing is never auto-approved, and the `deny` policy overrides every rule. Clearing the rules needs no check, since it only takes permission away.
- **Approval tokens.** An approval works once, for the same agent, surface, element and action.
- **`request_approval`.** An agent may ask for the authentication sheet only for its own pending gate, and only where that sheet exists (Touch ID or the password on macOS). The agent never approves: the person does, and cancelling rejects the gate.
- **Operator views.** The activity log and tab pictures are served only to operator connections. The log keeps short summaries; text typed into fields is recorded only as its length. The typed values kept for the provenance check stay in the daemon's memory until the surface commits or is released, and are never written to the log or a trace.
- **Secrets.** `{{secret:…}}` and `{{totp:…}}` values resolve only on their bound origins and never appear in replies, errors or traces.
- **Network gate.** With `JIAODUAN_NET_GATE=1`, unarmed and cross-origin writes from the page are blocked.
- **The daemon's socket** is readable and writable only by your user (mode 0600), and Chrome is driven over a pipe with no TCP debugging port.

## Known limits (not vulnerabilities)

These are documented in the README under *Honest Limits*:

- A button with a harmless name that calls an API directly may not be recognised as a commit. The gate is defence in depth, not a guarantee.
- On Linux there is no authentication sheet yet. With `JIAODUAN_APPROVE=none`, any process running as you, an agent with a shell included, can approve a gate or apply rules; `jiaoduan doctor` warns about this.
- Provenance is defence in depth, not a guarantee. It sees only text that passed through jiaoduan, catches only verbatim copies of 40 or more normalised characters, and cannot tell whether an agent was steered by what it read. A rule with `require_clean = false` ignores it altogether.
- Agent names are not authenticated. A process running as you can connect to the daemon under any name, so a rule's `agent` pattern separates well-behaved agents from each other, not from a hostile local process.
- A Mac app is named in rules by its app name, not its bundle id, so another app with the same name matches the same rules.
- A process running as your user can read anything your user can, including the Chrome profile jiaoduan uses. jiaoduan does not defend against malware already running as you.
- With `own-chrome` on and a connection the person allowed, the daemon could reach every tab and sign-in in their Chrome. It attaches only to tabs it opened, but that is its own rule, and a compromised daemon would not keep it.
- jiaoduan does not solve CAPTCHAs or evade bot detection.
