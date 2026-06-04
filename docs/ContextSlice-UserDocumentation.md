# ContextSlice — User Documentation

**ctxslice** is a CLI tool that pre-processes your codebase before an AI assistant sees it. Instead of dumping your entire repo into context, it finds only the chunks relevant to your current task and outputs a single `.ctxslice.md` file you feed to the AI.

---

## Table of Contents

1. [How it works](#how-it-works)
2. [Requirements](#requirements)
3. [Installation](#installation)
4. [First run](#first-run)
5. [CLI reference](#cli-reference)
6. [Using with Cursor](#using-with-cursor)
7. [Using with Claude](#using-with-claude)
8. [Using with Claude Desktop MCP](#using-with-claude-desktop-mcp)
9. [Using with GitHub Copilot](#using-with-github-copilot)
10. [Workflow tips](#workflow-tips)
11. [Troubleshooting](#troubleshooting)

---

## How it works

Every run executes six stages:

```
1. CHUNK     Walk the repo, split files into AST-level units
             (functions, classes, methods — not whole files)

2. INDEX     Embed each chunk with a local sentence-transformer model
             Store in a persistent ChromaDB index under .ctxslice/
             Incremental: only changed files are re-embedded

3. QUERY     Embed your task description, run cosine similarity search
             Retrieve top-K candidate chunks

4. SCORE     Each candidate gets a composite score across three signals:
               • Semantic similarity to your task prompt   (55%)
               • Whether the file is in your import graph  (25%)
               • Whether the chunk overlaps your git diff  (20%)

5. PACK      Sort by score, fill a token budget greedily
             Multiple chunks per file allowed
             Active file chunks get priority placement

6. RENDER    Write .ctxslice.md — structured by HIGH / MEDIUM / DEPENDENCY SURFACE tiers
```

The `.ctxslice.md` file is what you hand to the AI. It contains only what's relevant, formatted with file paths, line numbers, and relevance tiers.

---

## Requirements

- Python 3.10 or later
- Git (for the git diff signal — optional but recommended)
- ~200 MB disk space for the embedding model (downloaded once on first run)
- The repo you're working in should have at least one supported source file

**ctxslice is written in Python but works on any language codebase.** The language of your project is independent of the tool's runtime.

AST-level chunking (function and class granularity) is supported for: TypeScript, JavaScript, Java, Python, Go, Rust, Kotlin, Swift, C, C++, C#, Ruby

Files with other extensions are not skipped — they fall back to whole-file chunks and still appear in context, just without method-level splitting.

---

## Installation

### Step 1 — Clone or copy the ContextSlice project

```bash
git clone https://github.com/llcortex/ContextSlice.git
cd ContextSlice
```

Or if you have the folder locally:

```bash
cd /path/to/ContextSlice
```

### Step 2 — Install

```bash
pip install -e .
```

This installs the `ctxslice` command globally in your Python environment.

**Verify the install:**

```bash
ctxslice --version
ctxslice --help
```

You should see:

```
ctxslice 0.2.0
```

And:

```
Usage: ctxslice [OPTIONS] COMMAND [ARGS]...

  Semantic context pre-processor for Cursor. Prune your codebase before
  the LLM sees it.

Commands:
  run    Main pipeline: chunk → index → score → render.
  index  Pre-build the vector index for a repository.
  stats  Show index stats for the current repository.
  clear  Wipe the index for the current repository.
```

### Step 3 — Add to .gitignore

In every repo you use ctxslice with, add these two lines to `.gitignore`:

```
.ctxslice/
.ctxslice.md
```

The `.ctxslice/` directory holds the local vector index (ChromaDB files). The `.ctxslice.md` file is task-specific and changes every run — you don't want either committed.

---

## First run

The first time you run ctxslice on a repo, it downloads the embedding model (~22 MB) and builds the full index. This takes 1–3 minutes depending on repo size. Every subsequent run is incremental and typically takes 2–5 seconds.

```bash
# Navigate to your project
cd /path/to/your-project

# Build the index explicitly (optional but useful to do once upfront)
ctxslice index
```

You'll see a progress bar as chunks are embedded. Once complete:

```bash
ctxslice stats
```

Output:

```
┌─────────────────────────────────┐
│      ctxslice index stats       │
├───────────────┬─────────────────┤
│ Repo          │ /your/project   │
│ Index dir     │ .ctxslice/index │
│ Chunks indexed│ 847             │
│ Status        │ ready           │
└───────────────┴─────────────────┘
```

You're ready to run.

---

## CLI reference

### `ctxslice run`

The main command. Run this before starting a task in any AI tool.

```
ctxslice run TASK [OPTIONS]
```

| Argument / Option | Description | Default |
|---|---|---|
| `TASK` (required) | Natural language description of what you're doing | — |
| `--file`, `-f` | The file you're actively working in | None |
| `--repo`, `-r` | Repo root directory | Current working directory |
| `--tokens`, `-t` | Token budget for output (minimum 1000) | 40000 |
| `--output`, `-o` | Output file path | `<repo>/.ctxslice.md` |
| `--top-k` | Candidate chunks to retrieve before scoring | 80 |
| `--no-index-update` | Skip re-indexing changed files this run | false |
| `--verbose`, `-v` | Show score distribution table | false |

**Examples:**

```bash
# Minimal — task only
ctxslice run "add rate limiting to the API gateway"

# With active file
ctxslice run "fix the JWT refresh flow" --file src/auth/TokenService.java

# Larger token budget for a complex task
ctxslice run "refactor UserRepository to use pagination" \
  --file src/repository/UserRepository.java \
  --tokens 60000

# Working from a different directory
ctxslice run "add dark mode toggle" \
  --file src/components/ThemeProvider.tsx \
  --repo /path/to/project

# Custom output path
ctxslice run "implement retry logic" \
  --output docs/context/retry-task.md

# Verbose — see how chunks were scored
ctxslice run "fix auth" --file src/auth/Auth.ts --verbose
```

---

### `ctxslice index`

Pre-builds or updates the vector index. `ctxslice run` does this automatically, but running it explicitly upfront avoids the delay on your first `run` call.

```bash
# Incremental update (default) — only re-embeds changed files
ctxslice index

# Full rebuild — wipes the index and re-embeds everything
# Use this if you suspect the index is corrupted or out of sync
ctxslice index --force
```

**Note on `--force`:** This wipes both the chunk collection and the hash tracking collection before rebuilding. It guarantees no stale entries for renamed or deleted files survive. Use it when you do a large refactor that moves many files around.

---

### `ctxslice stats`

Shows index health for the current repo.

```bash
ctxslice stats
ctxslice stats --repo /path/to/other-project
```

---

### `ctxslice clear`

Deletes the `.ctxslice/` index directory entirely. The next `run` or `index` will rebuild from scratch.

```bash
# With confirmation prompt
ctxslice clear

# Skip confirmation (useful in scripts)
ctxslice clear --yes
```

---

## Using with Cursor

Cursor supports `@file` context — you can reference any file in your repo directly in the chat. ctxslice outputs a `.ctxslice.md` file designed to be used exactly this way.

### Basic workflow

**Step 1 — Run ctxslice before opening Cursor chat**

```bash
ctxslice run "add server-side pagination to the users endpoint" \
  --file src/api/UsersController.java
```

**Step 2 — Open Cursor, start a new chat**

**Step 3 — Reference the output file**

In the chat input, type `@` then type `.ctxslice` — Cursor's file picker will show `.ctxslice.md`. Select it.

Your message should look like:

```
@.ctxslice.md

Add server-side pagination to the users endpoint. The controller should
accept page and size query params and return a paginated response.
```

**Step 4 — Cursor now has only the relevant context**

The `.ctxslice.md` contains your scored chunks with file paths and line numbers. Cursor reads it as structured documentation. You save tokens, the model gets less noise.

---

### Setting up .cursorrules for automatic inclusion

If you want Cursor Agent to run ctxslice before tasks, copy the included rules file into the repo you are working on:

```bash
cp /path/to/ContextSlice/.cursorrules /path/to/your-project/.cursorrules
```

The included `.cursorrules` tells the agent to:

1. Run `ctxslice run "<task>"` before touching code
2. Read `.ctxslice.md`
3. Treat HIGH RELEVANCE chunks as the primary working surface
4. Avoid unrelated files unless it hits a concrete blocker

If you prefer a shorter manual rule, add this to your project `.cursorrules`:

```
When starting any task, first read @.ctxslice.md for pre-filtered context
about the relevant parts of this codebase. This file is generated by
ctxslice and contains only the functions and classes relevant to the
current task.
```

Now every Cursor chat in this repo will automatically include the context.

---

### Cursor Agent mode

In Cursor Agent mode, ctxslice is particularly useful because agents can exhaust their context budget on irrelevant files. Run ctxslice first to give the agent a focused starting point:

```bash
ctxslice run "migrate the auth module from session-based to JWT" \
  --file src/auth/AuthService.ts \
  --tokens 50000
```

Then in Agent mode:

```
@.ctxslice.md

Migrate the auth module from session-based to JWT. Use the context file
as your starting point — it contains the relevant files. Do not read
files outside what's referenced there unless you specifically need to.
```

The last sentence matters: it prevents the agent from re-expanding context by reading the whole repo.

---

### Per-task output files

For longer sessions where you switch tasks, use named output files so you don't overwrite context mid-session:

```bash
ctxslice run "fix the pagination bug" \
  --file src/components/UserList.tsx \
  --output .cursor/ctx-pagination.md

ctxslice run "add export to CSV" \
  --file src/components/UserList.tsx \
  --output .cursor/ctx-export.md
```

Reference whichever is relevant: `@ctx-pagination.md` or `@ctx-export.md`.

---

## Using with Claude

Claude (claude.ai or the desktop app) accepts file uploads. You upload `.ctxslice.md` directly as an attachment.

### Basic workflow

**Step 1 — Run ctxslice**

```bash
ctxslice run "implement retry with exponential backoff in the HTTP client" \
  --file src/http/HttpClient.ts \
  --tokens 30000
```

**Step 2 — Open Claude, start a new conversation**

**Step 3 — Upload the file**

Click the attachment icon (paperclip) and upload `.ctxslice.md` from your repo root.

**Step 4 — Write your prompt**

```
I've attached ctxslice context — a pre-filtered view of the relevant parts
of my codebase for this task.

Implement retry logic with exponential backoff in the HTTP client. Cap at
5 retries, start at 200ms, double each time. Retry on 429 and 5xx only.
```

Claude reads the file before responding. The HIGH / MEDIUM / DEPENDENCY SURFACE structure in the file is legible to Claude and helps it understand which chunks are most relevant.

---

### Working with Claude across a long session

Claude's context window fills up in long sessions. ctxslice helps you stay within budget by giving Claude a compact, relevant view rather than pasting full files.

**Pattern: refresh context per sub-task**

When switching to a new sub-task, run ctxslice again and upload the new file:

```bash
# Sub-task 1
ctxslice run "add request timeout to HttpClient" --file src/http/HttpClient.ts
# → upload .ctxslice.md, complete task

# Sub-task 2
ctxslice run "add response caching layer" --file src/http/HttpClient.ts
# → run again, upload updated .ctxslice.md, continue
```

Each upload is a fresh, focused context for that sub-task.

---

### Claude Projects

If you use Claude Projects (persistent context), you can upload `.ctxslice.md` as a Project file so it persists across conversations:

1. Open your Project in Claude
2. Go to Project settings → Add content → Upload file
3. Upload `.ctxslice.md`
4. In each conversation, reference it: "Use the ctxslice context I've added to this project"

**Note:** Regenerate and re-upload when the codebase changes significantly. The index stays current automatically, but the Project file is a snapshot.

---

### Token budget guidance for Claude

Claude's context window is large, but keep the output focused:

| Claude tier | Recommended `--tokens` |
|---|---|
| Claude.ai free | 20000–30000 |
| Claude Pro | 40000–60000 |
| Claude API (Opus/Sonnet) | 60000–100000 |

Smaller is better — more focused output means less noise in Claude's context.

---

## Using with Claude Desktop MCP

ContextSlice includes an MCP server so Claude Desktop can run ctxslice automatically instead of asking you to generate and upload `.ctxslice.md` by hand.

Use this when you want Claude to perform the context pre-step itself:

1. Claude receives your coding task
2. Claude calls `ctxslice_run`
3. The MCP server runs `ctxslice run` locally
4. The server reads `.ctxslice.md`
5. Claude receives the filtered context as tool output and works from it

No repository contents leave your machine through ContextSlice itself. The MCP server shells out to your local `ctxslice` command and returns the generated context to Claude Desktop.

### MCP tools

The server exposes three tools:

| Tool | Purpose |
|---|---|
| `ctxslice_run` | Runs the main pipeline for a task and returns `.ctxslice.md` content |
| `ctxslice_index` | Pre-builds or updates the index for a repo |
| `ctxslice_stats` | Shows index health and chunk count |

`ctxslice_run` is the important one. It should be the first tool Claude calls before answering or editing code for a task.

### Setup

**Step 1 — Confirm ctxslice works in your terminal**

From any directory:

```bash
ctxslice --version
ctxslice --help
```

If those commands fail, install ContextSlice first:

```bash
cd /path/to/ContextSlice
pip install -e .
```

**Step 2 — Find your Claude Desktop config file**

Common locations:

```
macOS:   ~/Library/Application Support/Claude/claude_desktop_config.json
Windows: %APPDATA%\Claude\claude_desktop_config.json
Linux:   ~/.config/Claude/claude_desktop_config.json
```

Create the file if it does not exist.

**Step 3 — Add the ContextSlice MCP server**

Use an absolute path to `mcp/server.py`:

```json
{
  "mcpServers": {
    "contextslice": {
      "command": "python",
      "args": ["/absolute/path/to/ContextSlice/mcp/server.py"],
      "env": {}
    }
  }
}
```

Example on macOS:

```json
{
  "mcpServers": {
    "contextslice": {
      "command": "python",
      "args": ["/Users/nishchay/Documents/ContextSlice/mcp/server.py"],
      "env": {}
    }
  }
}
```

If your `ctxslice` command is installed inside a virtual environment, use that environment's Python executable:

```json
{
  "mcpServers": {
    "contextslice": {
      "command": "/absolute/path/to/ContextSlice/.venv/bin/python",
      "args": ["/absolute/path/to/ContextSlice/mcp/server.py"],
      "env": {
        "PATH": "/absolute/path/to/ContextSlice/.venv/bin:/usr/local/bin:/usr/bin:/bin"
      }
    }
  }
}
```

**Step 4 — Restart Claude Desktop**

Quit Claude Desktop fully and reopen it. The `contextslice` tools should be available in Claude's tool list.

### First MCP run

Start a Claude Desktop conversation and give it the repo path plus the task:

```text
I'm working in /Users/me/projects/my-app.
Use ContextSlice first, then add server-side pagination to src/api/UsersController.java.
```

Claude should call `ctxslice_run` with arguments similar to:

```json
{
  "task": "add server-side pagination to src/api/UsersController.java",
  "repo": "/Users/me/projects/my-app",
  "file": "src/api/UsersController.java",
  "tokens": 40000
}
```

The tool returns:

- `context` — full `.ctxslice.md` content
- `output_file` — path to the generated file
- `cli_output` — terminal output from ctxslice
- `instruction` — guidance telling Claude how to use HIGH / MEDIUM / DEPENDENCY SURFACE

### Prompt template for Claude MCP

Use a prompt like this:

```text
I'm working in /absolute/path/to/my-repo.

Use the ContextSlice MCP tool before doing any code work.

Task:
<describe the exact bug or feature>

Instructions:
- Call ctxslice_run first.
- Use the returned HIGH RELEVANCE chunks as the primary context.
- Use MEDIUM RELEVANCE only for related behavior.
- Use DEPENDENCY SURFACE for types, interfaces, imports, and contracts.
- Do not scan the entire repository unless the ContextSlice output clearly points to a missing file.
- Make the smallest correct change.
- Add or update focused tests.
- Run the relevant checks before finishing.
```

Example:

```text
I'm working in /Users/nishchay/Desktop/Workspace/Manasvi.

Use the ContextSlice MCP tool before doing any code work.

Task:
Debug why Telegram messages are accepted but no orchestration session is created.

Instructions:
- Start from the ingress to policy to orchestrator path surfaced by ContextSlice.
- Fix the failing handoff with the smallest change.
- Add a focused regression test.
- Run the relevant test command before summarizing.
```

### Tool parameters

`ctxslice_run` accepts:

| Parameter | Required | Description |
|---|---:|---|
| `task` | Yes | Natural language task description |
| `repo` | No | Absolute repo root. Use this whenever Claude is not already running inside your project |
| `file` | No | Active or most relevant file, relative to repo root or absolute |
| `tokens` | No | Output token budget. Defaults to `40000` |

`ctxslice_index` accepts:

| Parameter | Required | Description |
|---|---:|---|
| `repo` | No | Absolute repo root |
| `force` | No | `true` wipes and rebuilds the index |

`ctxslice_stats` accepts:

| Parameter | Required | Description |
|---|---:|---|
| `repo` | No | Absolute repo root |

### When to use MCP vs manual upload

Use MCP when:

- You use Claude Desktop
- You want Claude to run the context pre-step automatically
- You often switch tasks and do not want to upload `.ctxslice.md` every time
- You want a repeatable agent workflow

Use manual upload when:

- You use Claude in a browser without MCP tools
- You want to inspect `.ctxslice.md` yourself before sharing it
- You are sending context to a tool that cannot call MCP

### MCP safety notes

- The MCP server runs local shell commands using `ctxslice`.
- It reads `.ctxslice.md` from the repo root after generation.
- It does not edit files by itself.
- It does not send data anywhere except through Claude's normal tool-output channel.
- Claude may still choose to read or edit files after receiving context, depending on your prompt and tool permissions.

---

## Using with GitHub Copilot

Copilot works differently from Cursor and Claude — it doesn't have an explicit file attachment mechanism in most interfaces. The integration approach depends on which Copilot surface you're using.

### Copilot Chat in VS Code

VS Code Copilot Chat supports `#file` references, similar to Cursor's `@file`.

**Step 1 — Run ctxslice**

```bash
ctxslice run "add input validation to the registration form" \
  --file src/components/RegistrationForm.tsx
```

**Step 2 — Open Copilot Chat** (Ctrl+Shift+I or the chat icon in the sidebar)

**Step 3 — Reference the file using `#file`**

In the chat input:

```
#file:.ctxslice.md

Add input validation to the registration form — email format, password
minimum 8 characters, required fields. Use the context file for relevant
component and hook references.
```

**Step 4 — Copilot reads the file and responds**

---

### Copilot Chat in VS Code — workspace context

If `#file` is not picking up `.ctxslice.md` (it must be in the open workspace), make sure your VS Code workspace root is the same directory as your repo root where `.ctxslice.md` is written.

If you used `--output` to write to a custom path, adjust the `#file` reference accordingly:

```
#file:docs/context/my-task.md
```

---

### Copilot in the terminal (CLI)

GitHub Copilot CLI (`gh copilot`) doesn't support file attachments directly. The workaround is to pipe the context:

```bash
# Generate context
ctxslice run "optimize the database query in UserRepository" \
  --file src/repository/UserRepository.java \
  --tokens 15000

# Pipe into gh copilot explain or suggest
cat .ctxslice.md | gh copilot suggest "optimize the database query — see the context above for relevant files"
```

Keep `--tokens` low (10000–20000) when piping, since terminal input has practical length limits.

---

### Copilot Edits (VS Code)

Copilot Edits (the multi-file edit mode in VS Code) works best when you open only the files you want edited. ctxslice tells you exactly which files are relevant — use the output to decide what to open.

**Workflow:**

```bash
ctxslice run "add pagination to UserList" \
  --file src/components/UserList.tsx \
  --verbose
```

The `--verbose` flag shows the score distribution. Look at the HIGH tier section in `.ctxslice.md` — those are the files you should open in Copilot Edits. Open them, then start the edit session with a focused prompt.

This is more manual than Cursor/Claude but keeps Copilot Edits from wandering into unrelated files.

---

### Copilot in JetBrains IDEs

JetBrains Copilot plugin supports chat with file references. Open `.ctxslice.md` in the editor, then in Copilot Chat use:

```
Attached: [open the .ctxslice.md tab]

Using the context in the open file, implement X...
```

Or paste the HIGH RELEVANCE section directly into the chat for shorter tasks.

---

## Workflow tips

### Run ctxslice from the repo root

Always run from inside your project:

```bash
cd /path/to/my-project
ctxslice run "..." --file src/...
```

If you need to run from outside:

```bash
ctxslice run "..." \
  --repo /path/to/my-project \
  --file /path/to/my-project/src/Foo.ts
```

Both `--repo` and `--file` must be provided when running from outside.

---

### Token budget by task complexity

| Task type | Recommended `--tokens` |
|---|---|
| Single function fix | 15000–20000 |
| Feature in one module | 30000–40000 |
| Cross-module refactor | 50000–80000 |
| Architecture-level change | 80000–120000 |

Larger budgets include more MEDIUM-tier chunks. Start smaller and go larger if the AI is missing context.

---

### Use `--verbose` to diagnose poor results

If ctxslice is not surfacing the right files, run with `--verbose`:

```bash
ctxslice run "fix auth" --file src/auth/Auth.ts --verbose
```

This prints the tier distribution (HIGH / MEDIUM / DROPPED counts). If everything is DROPPED, your task description may be too vague. Make it more specific:

```bash
# Too vague
ctxslice run "fix auth"

# Better
ctxslice run "fix JWT token expiry not being checked on refresh endpoint"
```

---

### Re-index after large refactors

After renaming files, moving modules, or a large merge:

```bash
ctxslice index --force
```

This wipes and rebuilds the index from scratch, ensuring no stale entries for moved or deleted files.

---

### Keep `.ctxslice.md` task-specific

Don't reuse a context file across unrelated tasks. Each `ctxslice run` takes 2–5 seconds. Run it fresh per task. The index is persistent — only changed files are re-embedded.

---

## Troubleshooting

### `ctxslice: command not found`

The package isn't installed, or your Python environment's bin path isn't in `$PATH`.

```bash
# Check where pip installed it
pip show ctxslice

# Or run through the installed script
ctxslice run "..."
```

If you're using a virtual environment, make sure it's activated:

```bash
source .venv/bin/activate
ctxslice run "..."
```

---

### `Warning: index is empty`

The index hasn't been built yet. Run:

```bash
ctxslice index
```

If you've run this and still see the warning, check:

```bash
ctxslice stats
```

If status shows `empty`, check two things: all your source files may be in excluded directories (`node_modules`, `dist`, `build`, `.next`, `target`, etc.), or the repo may be empty. Note that ctxslice works on any language — files in unsupported extensions fall back to whole-file chunks and are still indexed.

---

### Embedding model download fails

The embedding model (`all-MiniLM-L6-v2`) is downloaded from HuggingFace on first run. If you're behind a proxy or firewall:

```bash
# Set HuggingFace mirror if needed
export HF_ENDPOINT=https://hf-mirror.com

ctxslice index
```

Or download the model manually and set:

```bash
export SENTENCE_TRANSFORMERS_HOME=/path/to/models
```

---

### `--file is outside --repo root`

You passed `--file` and `--repo` pointing to different locations. Either:

```bash
# Option A: run from inside the repo (--repo defaults to cwd)
cd /path/to/project
ctxslice run "..." --file src/Foo.ts

# Option B: pass both explicitly with matching paths
ctxslice run "..." \
  --repo /path/to/project \
  --file /path/to/project/src/Foo.ts
```

---

### Results feel irrelevant

1. Make the task description more specific (see [Workflow tips](#workflow-tips))
2. Always pass `--file` — it activates the import graph signal (25% of the score)
3. If you have uncommitted changes relevant to the task, stage them — this activates the git diff signal (20% of the score)
4. Try increasing `--top-k` to retrieve more candidates before scoring:
   ```bash
   ctxslice run "..." --file src/Foo.ts --top-k 150
   ```

---

### Index feels stale after moving files

Run a force rebuild:

```bash
ctxslice index --force
```

This wipes the old index entirely and rebuilds, so moved or renamed files are handled correctly.

---

### ChromaDB errors on startup

If the index directory gets corrupted (e.g. interrupted write):

```bash
ctxslice clear --yes
ctxslice index
```

This wipes and rebuilds cleanly.

---

### Claude Desktop does not show the ContextSlice tools

Check the MCP config path and JSON syntax first. A malformed JSON file can prevent Claude from loading tools.

Things to verify:

1. The config file is in the right location for your operating system.
2. The `args` path points to the real `mcp/server.py`.
3. The `command` Python can import and run ContextSlice.
4. Claude Desktop was fully restarted after editing the config.

Run this manually to check the server path:

```bash
python /absolute/path/to/ContextSlice/mcp/server.py
```

The command will wait for MCP JSON-RPC input on stdin. Press `Ctrl+C` to exit. If it immediately crashes, fix that error before reopening Claude.

---

### MCP tool returns `ctxslice exited with code ...`

This means Claude called the MCP server successfully, but the local `ctxslice run` command failed.

Common causes:

- `ctxslice` is not installed in the Python environment used by Claude Desktop
- `repo` points to the wrong directory
- `file` is outside the repo root
- the embedding model download failed
- the index is empty or corrupted

Debug from a terminal using the same repo:

```bash
cd /path/to/your-repo
ctxslice run "same task Claude used" --file path/to/file --verbose
```

If that works in your terminal but fails in Claude Desktop, configure the MCP server to use the same virtual environment Python and `PATH`.

---

### MCP generated context but Claude still reads too many files

Use a stricter prompt:

```text
Use ContextSlice first. After ctxslice_run returns, do not read files outside
the returned context unless you hit a concrete blocker. If you need another
file, explain why before reading it.
```

Also pass a more specific `task` and `file` so ContextSlice can produce a tighter context slice.
