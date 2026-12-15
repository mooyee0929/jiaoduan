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

- **Commit gate.** An action jiaoduan classifies as a commit (submit, pay, send, delete, …) does not reach the site until a person approves it. On macOS the daemon asks for Touch ID or the login password before any approval counts, whichever client asked; no agent or local process should be able to approve on its own.
- **Approval tokens.** An approval works once, for the same agent, surface, element and action.
- **`request_approval`.** An agent may ask for the authentication sheet only for its own pending gate, and only where that sheet exists (Touch ID or the password on macOS). The agent never approves: the person does, and cancelling rejects the gate.
- **Operator views.** The activity log and tab pictures are served only to operator connections. The log keeps short summaries; text typed into fields is recorded only as its length.
- **Secrets.** `{{secret:…}}` and `{{totp:…}}` values resolve only on their bound origins and never appear in replies, errors or traces.
- **Network gate.** With `JIAODUAN_NET_GATE=1`, unarmed and cross-origin writes from the page are blocked.
- **The daemon's socket** is readable and writable only by your user (mode 0600), and Chrome is driven over a pipe with no TCP debugging port.

## Known limits (not vulnerabilities)

These are documented in the README under *Honest Limits*:

- A button with a harmless name that calls an API directly may not be recognised as a commit. The gate is defence in depth, not a guarantee.
- On Linux there is no authentication sheet yet. With `JIAODUAN_APPROVE=none`, any process running as you, an agent with a shell included, can approve a gate; `jiaoduan doctor` warns about this.
- A process running as your user can read anything your user can, including the Chrome profile jiaoduan uses. jiaoduan does not defend against malware already running as you.
- jiaoduan does not solve CAPTCHAs or evade bot detection.
