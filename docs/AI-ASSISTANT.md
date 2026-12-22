# Use UnPAIN with an AI assistant

Ask your own AI assistant about your money: "Why was March so expensive?" It gets the numbers from
UnPAIN, so it does not guess them. It can also suggest categories for the transactions that wait for
review. You approve or reject each suggestion.

This is optional. It is **off** until you turn it on.

## Before you turn it on

- **What the assistant reads leaves your computer.** UnPAIN sends nothing by itself. But an assistant
  such as Claude runs on the servers of a company, and that company gets what the assistant reads.
  An assistant that runs fully on your computer does not have this effect.
- **It is the money of two people.** Decide together.
- **The app lock does not apply.** The assistant reads the files directly. Only the setting below
  controls what it gets.

## Step 1: choose what it may read

In UnPAIN, open **Settings → AI assistant**.

| Setting | The assistant can read | It can suggest changes |
|---|---|---|
| **Off** | Nothing | No |
| **Totals only** | Names, accounts, categories, income, expenses, settlement, net worth | No |
| **Totals and transactions** | Also merchants, single transactions, notes, and recurring costs | Yes |

UnPAIN replaces IBANs, card numbers, and other long numbers before it answers. The assistant never
gets your receipts, your files, or My Notes.

You can change the setting at any time. It applies to the next question.

## Step 2: connect your assistant

The settings page shows the exact text to copy. It already contains the correct paths for your
computer. Do this one time.

### Claude Desktop

1. In Claude, open **Settings → Developer** and click **Edit Config**. Your computer shows the file
   `claude_desktop_config.json`.
2. Open the file in a text editor. Paste the text from UnPAIN and save.
3. Quit Claude completely and open it again.

**If the file already contains text,** do not replace it. If it has a part with the name
`"mcpServers"`, add only the `"unpain"` part inside it. Put a comma between two entries:

```json
{
  "mcpServers": {
    "something-else": { "command": "..." },
    "unpain": { "command": "...", "args": ["..."], "env": { "FA_ROOT": "..." } }
  }
}
```

If it has no `"mcpServers"`, add that whole part next to the other parts, also with a comma.

### Claude Code

Copy the command from UnPAIN and paste it in a terminal.

### Another assistant

The app must support **MCP servers** that run on your computer (the type is "stdio" or "local").
Give it the command, the arguments, and the environment variable that UnPAIN shows. Assistants that
run only in a browser usually cannot start a program on your computer.

## Step 3: ask

- "How much did we spend on restaurants this year, and how much last year?"
- "Why was March so expensive?"
- "Explain our settlement for last year in simple words."
- "Which subscriptions do we pay for, and what do they cost in a year?"
- "What changed since I closed April?"
- "Go through my review queue and suggest categories."

UnPAIN does not need to be open for questions. To answer suggestions, open it.

## Suggestions

The assistant cannot change your data. It can only put a suggestion on the **Review** page, for:

- the category, sharing, year cost or tax category of certain transactions,
- a split of one transaction,
- a rule for a merchant.

A suggestion is a strip at the bottom of the group it is about. It starts with **LLM suggested**, and
says how to book the group, and the reason. The bar on the left and the number show how sure the
assistant is: yellow is not so sure, green is sure. That number is its own estimate. UnPAIN does not calculate it.

The fields of the group start with the suggested values. You can:

- click **Apply**, if everything is right,
- change any field first, and then click **Apply**. UnPAIN books what the fields show.
- click **Don't apply**. The group stays in the list, and the same suggestion does not return.

Each merchant is answered alone. A rule is answered as a whole, because it also books future
transactions. If you book a transaction yourself, the suggestion for it disappears.

A transaction has only one suggestion at a time. A newer one takes the place of the older one. The
assistant can see what you changed, so that its next suggestions can be better.

An applied suggestion is the same as your own edit. You can change it later in the same way. Closed
months stay locked for categories and splits. A rule also applies to closed months, as all rules do,
and the strip tells you.

**Read before you apply.** An assistant can be wrong. A payment text can also contain words that
try to trick it, because strangers write those texts.

## If it does not work

| Problem | Do this |
|---|---|
| The assistant does not know UnPAIN | Quit its app completely and open it again. Then check the pasted text for a missing comma or bracket. |
| "Access is off" | Turn it on in Settings → AI assistant. |
| "This household shares only totals" | Choose **Totals and transactions**, if you both agree. |
| "The data folder does not exist" | You moved the folder. Copy the text from the settings page again. |
| It stopped after you moved UnPAIN | Copy the text from the settings page again. |

To remove the connection, delete the `"unpain"` part from the file, or run
`claude mcp remove unpain --scope user`.

## For developers

`unpain_mcp.py` is a [Model Context Protocol](https://modelcontextprotocol.io) server over stdin and
stdout. It opens no port, downloads nothing, and has no dependency beyond the app. The installed app
contains it as `unpain-mcp`.

| Tool | Access |
|---|---|
| `household`, `categories`, `summary`, `settlement`, `net_worth` | totals |
| `search_transactions`, `review_queue`, `recurring_costs`, `what_changed`, `data_health`, `list_suggestions` | full |
| `suggest_category`, `suggest_split`, `suggest_rule` | full. These write a file to `suggestions/` and nothing else |

UnPAIN has no server for assistants that run only in a browser. If you build one yourself, let it touch
the file `.assistant-online` in the data folder every few seconds. While the file is newer than 15
seconds, the app shows **MCP active** in the header, so that both people see that the data can be
reached from outside.

The tools are in `pipeline/assistant.py`, the protocol in `pipeline/mcp_server.py`, and the
suggestions in `pipeline/proposals.py`. `tests/test_assistant.py` holds the promises on this page.
