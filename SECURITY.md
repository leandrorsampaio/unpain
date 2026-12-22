# Security policy

UnPAIN is a **self-hosted, offline-first** application. It has no cloud backend, no accounts, and no
telemetry. UnPAIN does not send your financial data anywhere. The one way out is an AI assistant that
you connect yourself (see below). That design also shapes its threat model. Understand the threat model before you expose the app beyond `localhost`.

## Threat model — read this before you run it on a network

**The app has no authentication or authorization by design.** Anyone who can reach the HTTP port can
read and modify all data. This is a deliberate trade-off for a two-person household tool, not an
oversight.

- **Default (safe).** `./start.sh` binds to `127.0.0.1` (localhost) only. Nothing outside your
  machine can reach it.
- **Installed desktop app.** It binds `127.0.0.1` only, and it refuses any request for another
  host name. It also refuses every request to its data (`/api/`, `/receipts/`) that a page from
  another site makes, reads and writes alike. Thus a page in your browser cannot send an upload
  or a restore, start a backup or an export, or read your data through DNS rebinding. A link from
  another site can still open the app's page. In a browser that does not report where a request
  comes from (`Sec-Fetch-Site`), a write must still carry the app's own `Origin`. Running from
  source does not turn on this guard (`UNPAIN_ALLOWED_HOSTS`), because LAN mode cannot know its
  own host name.
- **LAN mode (opt-in).** `./start.sh --lan` binds all interfaces, so another device on your home
  network can reach it. Do this only on a network you trust. Anyone on that network can use the app
  with no login.
- **Never expose the port to the public internet.** No auth stands between a stranger and your data.
  If you need remote access, put it behind a VPN or an authenticating reverse proxy that you operate.
- An **optional server-enforced app lock** exists (off by default) as a light convenience gate. It
  is **not** a substitute for network isolation. Do not rely on it as a security boundary.

- **AI assistant (opt-in).** `unpain_mcp.py` gives an AI app read access, at the level that the
  household chose in Settings: off (default), totals, or transactions. It opens no port. What it
  returns goes to the provider of the assistant. It removes IBANs and long numbers, but merchants,
  amounts, and notes are personal data too. The setting limits the assistant. It is not a lock
  against a person or a program that can already read your files.
- **Prompt injection.** Bank texts are written by strangers and can try to steer an assistant. Thus
  the assistant has no tool that changes the ledger. It can only write a suggestion, and the Review
  page shows the effect that UnPAIN calculated, not the words of the assistant. An injected text can
  still mislead the assistant, or make it use other tools that you gave it, such as web access.

## What the app does protect

- **Deterministic data boundary.** LLM and agent output never writes to the canonical store
  directly. It goes through `inbox/` CSVs and a reconciliation gate. UnPAIN recomputes everything
  derived and never trusts it from an external source.
- **Path-traversal hardening.** UnPAIN rejects zip-slip entries on archive import and hardens the
  file-serving endpoints.
- **Pinned, hashed dependencies.** `requirements.txt` is fully pinned. GitHub Actions are pinned to
  commit SHAs. Dependabot proposes reviewed bumps rather than letting anything float.

## Your data is your responsibility

`data/`, `rules/`, `config.json`, `inbox/`, `receipts/`, and `backups/` are gitignored and live only
on your machine. Git does **not** carry them. Use the in-app Backup button, or make your own backup
of the folder. There is no server-side copy to recover from.

## Report a vulnerability

Report security issues **privately**, not in a public issue:

- Preferred: open a private advisory through the repository's **Security → Report a vulnerability**
  tab (GitHub private vulnerability reporting).

This is a personal project shared as-is, so there is no formal SLA. Reports are genuinely
appreciated, and the maintainer will look at them. Give enough detail to reproduce the issue. Allow
reasonable time for a fix before any public disclosure.
