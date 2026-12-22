# UnPAIN 1.7.0 — the assistant release

**Ask your own AI assistant about your money. It can suggest. Only you decide.**

"Why was March so expensive?" is a good question, and until now you answered it with filters. In 1.7
you can connect an AI assistant, such as Claude, and ask. It gets the numbers from UnPAIN, so it does
not guess them.

It is optional, and it is **off** until you turn it on. If you never turn it on, UnPAIN works as
before.

---

## Use it with an AI assistant

1. In UnPAIN, open **Settings → AI assistant** and choose what the assistant may read.
2. Copy the text that the page shows into your assistant. It already has the paths for your computer.
3. Ask.

| Setting | The assistant can read | It can suggest changes |
|---|---|---|
| **Off** (default) | Nothing | No |
| **Totals only** | Names, accounts, categories, income, expenses, settlement, net worth | No |
| **Totals and transactions** | Also merchants, single transactions, notes, and recurring costs | Yes |

- **It suggests, you approve.** The assistant can suggest a category, a split, or a rule for the
  transactions that wait for review. The Review page shows what each suggestion would do, with
  numbers that UnPAIN calculates. You approve or reject it. The assistant cannot change your data.
- **No IBANs.** UnPAIN replaces IBANs, card numbers, and other long numbers before it answers.
- **It works with more than one assistant.** Claude Desktop, Claude Code, and other apps that support
  MCP.

**Read this before you turn it on.** UnPAIN sends nothing by itself. But most assistants run on the
servers of a company, and that company gets what the assistant reads. It is the money of two people,
so decide together. The app lock does not apply to the assistant; only the setting above does.

The complete guide, with a list of problems and solutions: [docs/AI-ASSISTANT.md](https://github.com/leandrorsampaio/unpain/blob/main/docs/AI-ASSISTANT.md).

---

## A review of the math

We examined all the calculations again. **Settlement, totals, tax, and balances were correct and do
not change.** The errors were around them. These are the ones you can notice:

- **The Transactions header agrees with the Dashboard.** It counted a split in full, including the
  parts that are out of scope, and it counted refunds as income.
- **A transfer across New Year stays a pair.** Before, one side could later count as an expense or as
  income.
- **An amount in the wrong decimal style is refused.** In a decimal-comma file, `12.50` could become
  1250.00.
- **"Out of scope" on a split excludes its parts.** Before, the parts continued to count.
- **Net worth keeps foreign accounts when you are offline.** It uses the newest saved rate and says
  so.
- **Recurring costs use the real rhythm.** One yearly payment no longer counts as a monthly cost.

If you closed a month and one of these errors touched it, the Dashboard shows what is different. It
does not change a closed month without telling you. The full list is in the
[changelog](https://github.com/leandrorsampaio/unpain/blob/main/CHANGELOG.md).

---

## Install or update

Get the installer from the [website](https://leandrorsampaio.github.io/unpain/#download). The top
button picks the right file for your computer. **To update, install the new version over the old
one.** Your data is outside the app, and an update does not touch it.

| Computer | File |
|---|---|
| Mac with Apple silicon (M1 and newer) | `UnPAIN-macos-arm64.dmg` |
| Mac with Intel | `UnPAIN-macos-x86_64.dmg` |
| Windows 10 or 11 (64-bit) | `UnPAIN-windows-x64-setup.exe` |
| Linux: Debian, Ubuntu | `UnPAIN-linux-amd64.deb` |
| Linux: other | `UnPAIN-linux-x86_64.tar.gz` |

**The installers are not signed,** so macOS and Windows warn you the first time:

- **macOS:** open the app, click **Done** on the warning, then go to **System Settings → Privacy &
  Security** and click **Open Anyway**.
- **Windows:** on "Windows protected your PC", click **More info**, then **Run anyway**.
- **Linux:** no warning.

**If you run UnPAIN from source,** you can now keep your data in its own folder. Write the path in a
file with the name `.data-folder`, and `./start.sh` uses it.

---

## What this release does not claim

- **The assistant's words are not checked.** The numbers come from UnPAIN. What the assistant says
  about them can be wrong.
- **The assistant connection was tested with Claude Code and with the official MCP client,** both on
  a Mac. A person has not yet tested it in Claude Desktop, on Windows, or on Linux.
- **Every installer passes an automated self-test on its own operating system** before it is
  packaged. That test now includes the assistant connection.

---

*UnPAIN is self-hosted, offline, and free for noncommercial use under
[PolyForm Noncommercial 1.0.0](https://github.com/leandrorsampaio/unpain/blob/main/LICENSE). No
accounts, no telemetry, no cloud.*
