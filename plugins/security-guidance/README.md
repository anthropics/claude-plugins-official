<!--
Copyright 2026 Anthropic, PBC
SPDX-License-Identifier: Apache-2.0
-->

# security-guidance

Security review for Claude-generated code. Three layers:

1. **Pattern warnings** — instant regex-based reminders on `Edit`/`Write` for ~37 known-dangerous patterns (`yaml.load`, `torch.load(weights_only=False)`, `pickle.load` on untrusted data, raw `innerHTML`, hardcoded secrets, etc.). Some of them check your ciphers against the [U.S. government's public announcement on December 2, 2026](https://media.defense.gov/2026/Dec/01/2004039413/-1/-1/0/CSA_Immediate_Actions_Push_Toward_PQC.PDF). Not affiliated with or endorsed by the U.S. government. Scripts and configuration files are checked too, for example for `curl -k`, SSH host key checks that are turned off and old TLS versions.
2. **LLM diff review** — when Claude finishes a turn, the plugin sends the diff to a fast LLM call (the newest Opus by default) and feeds high-severity findings back to Claude so it can fix them before you see the response.
3. **Agentic commit review** — on `git commit`, an SDK-driven reviewer reads related files (`Read`/`Grep`/`Glob`) to trace data flow across the codebase, catching multi-file vulnerabilities pattern matching misses (IDOR, auth bypass, cross-file SSRF).

On `git commit` the plugin also looks for live keys in the lines the commit adds: access keys and tokens of about 20 providers, each with a format of its own, and private keys without a passphrase. This runs on your machine, without a model and without credentials, and covers files that are never sent for review, such as `.env`. It reads up to 256 KB of a line, 1 MB of what is added to a file and 5 MB of a commit. Claude is told the file, the line and the kind of key, never the key. Where the plugin does not find the repository of a commit, for example after `cd /c/repo` in Git Bash on Windows or a `cd` in the middle of a compound command, that commit is not searched, and the push review looks for no keys.

Findings cover common web-vulnerability classes — injection, XSS, SSRF, hardcoded secrets, IDOR, auth bypass, unsafe deserialization, and path traversal among others.

The two model reviews read source code in most languages, templates, scripts, build files, infrastructure as code, YAML, JSON and TOML, web server configuration (`nginx.conf`, `.htaccess`, `web.config` and the like) and dependency lists (`requirements.txt`, `go.mod`, `pom.xml`). They leave out plain text, documents, lock files, generated and vendored code, other `.conf`, `.ini` and `.xml` files, and files that hold secrets by convention: `.env*`, `.npmrc`, `.netrc`, `.pgpass`, `credentials`, SSH private keys and the like. A template is left out when the file it stands for is: `.env.j2`, `env.j2`, `wg0.conf.erb`. YAML, JSON and TOML files are read whatever their name, `secrets.yml` included.

## Install

```
/plugin install security-guidance@claude-plugins-official
```

Marketplace ships enabled by default in Claude Code — no setup beyond having the CLI itself.

## Prerequisites

- Claude Code CLI ≥ v2.1.144
- Python 3.10+ on `PATH` (`python3`, `python`, or `py -3` — the plugin picks the first that works; the LLM reviews need Python ≥3.10, while 3.8–3.9 can still run the pattern checks)
- Credentials for the LLM reviews: your Claude Code sign-in (a Claude apps gateway sign-in needs Claude Code 2.1.195 or later), an API key, or 3P provider config (see [Credentials](#credentials))

## Configuration

All configuration is via environment variables. None are required for default behavior.

### Selecting a model

By default both reviews run on the newest Claude Opus, and move to the next one when it is released — there is no model version to bump:

- The plugin asks your API endpoint (`GET /v1/models`) which Opus models it serves and uses the newest. The answer is cached for a day in the plugin's state directory.
- A diff review call that fails is retried on the newest Sonnet the endpoint lists.
- If the endpoint can't answer, the diff review uses `claude-opus-5-5` (retrying on `claude-sonnet-5-5`), and the agentic commit reviewer uses Claude Code's `opus` alias. When it does use the listed Opus, the agentic commit reviewer runs at medium effort unless you set `CLAUDE_CODE_EFFORT_LEVEL`.
- The agentic commit reviewer runs through your installed Claude Code. Every review in a session signed in to a Claude apps gateway with `/login` also does, and they use Claude Code's `opus` and `sonnet` aliases. On Bedrock, Vertex, and Foundry reviews use those aliases too, through the copy of Claude Code bundled with the Agent SDK, or `SG_AGENTIC_CLI_PATH` if set. On Windows the agentic commit reviewer runs through the bundled copy too, unless `SG_AGENTIC_CLI_PATH` is set. Where the Agent SDK has no bundled copy for Windows, those reviews run through `~\.local\bin\claude.exe`, or else a `claude.exe` on `PATH`; if there is neither, set `SG_AGENTIC_CLI_PATH`. If you set `ANTHROPIC_DEFAULT_OPUS_MODEL`, the agentic commit reviewer uses the `opus` alias so that setting applies. On a gateway that alias may name an older Opus than the newest one.
- The first session that can run a review, for which the plugin needs a sign-in (see [Credentials](#credentials)), installs the Agent SDK with `pip` into the plugin's data folder, `~/.claude/plugins/data/security-guidance-claude-plugins-official/` for an install from this marketplace (`~/.claude/security/` before 2.0.24 and on Claude Code before 2.1.78). If that fails, the plugin tries again after 10 minutes and doubles the wait after each failure, up to 4 hours (an hour if `pip` ran out of time, a day if it was killed). Once the cause is fixed, delete `agent-sdk-venv.failed`, `agent-sdk-venv.timeout` and `agent-sdk-venv.cooldown` in the folder it installs into, if they are there, to have it tried again in the next session.
- After an update from a version before 2.0.24 the Agent SDK is installed once more, into the new folder. Until that is done commits get the single-request review, also where it cannot be done because `pip` no longer works. Where every review needs the SDK (Bedrock, Vertex, Foundry and the other cloud providers, and sessions signed in to a Claude apps gateway), reviews use the old install meanwhile. The old install, `agent-sdk-venv` or `agent-sdk-libs` in `~/.claude/security/` (about 450 MB), is deleted at the start of a session once the new one works and is two weeks old. A Claude Code before 2.1.78 or an older version of the plugin on the same machine that still uses it then installs it again, and needs a working `pip` for that. Where the new one is not needed, because the reviews are off or cannot run for lack of a sign-in, or Python has the SDK itself, the old one stays and can be deleted by hand, and so can `old-sdk-venv` and `old-sdk-libs` there.

To pin a model, or to use a cheaper one:

```bash
# 1P / gateway: a canonical model id
SECURITY_REVIEW_MODEL=claude-opus-5-5

# Bedrock: use the inference-profile id
SECURITY_REVIEW_MODEL=us.anthropic.claude-opus-5-5

# Vertex / Foundry: the provider's model id
SECURITY_REVIEW_MODEL=claude-opus-5-5
```

`SECURITY_REVIEW_MODEL` controls the LLM diff review. `SG_AGENTIC_MODEL` (same syntax) controls the agentic commit reviewer.

### Credentials

The pattern warnings need no credentials. The LLM reviews (the diff review on Stop and the commit/push reviewer) use the first of these that applies:

- **A cloud provider (Bedrock, Vertex, Foundry, or Claude Platform on AWS)** — if Claude Code is configured for one, reviews run through Claude Code with that provider config.
- **Signed in to a Claude apps gateway (`/login`)** — Claude Code passes no sign-in to plugins on a gateway, so reviews run through your installed Claude Code, which uses its own stored sign-in. The plugin never reads that sign-in. As in Claude Code itself, this also applies when an API key is exported, on macOS and Linux, if Claude Code is where the native installer puts it and `SG_AGENTIC_CLI_PATH` is not set. Otherwise the key is used. Without a key, the plugin looks for Claude Code where the native installer puts it: `~/.local/bin/claude` on macOS and Linux, `~\.local\bin\claude.exe` on Windows. For any other install, set `SG_AGENTIC_CLI_PATH` to its full path.
- **`ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN` in the environment** — used as is, against `ANTHROPIC_BASE_URL` if you set one. If `CLAUDE_CODE_USE_GATEWAY` is on and all three are set, only the token is used, as in Claude Code. With no base URL, the commit/push reviewer treats a claude.ai token (`sk-ant-oat`) the way it treats a sign-in, below.
- **Signed in to Claude Code (`/login`)** — Claude Code passes your sign-in to the plugin's hooks, and reviews use that account. The commit/push reviewer's Claude Code runs on that token alone and does not renew the login you have stored.

Claude Code does not pass your sign-in to plugins in a session started with `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`, `DISABLE_TELEMETRY`, or `DO_NOT_TRACK` set. If no credentials reach the plugin, for that or any other reason, and the plugin cannot review through a Claude apps gateway sign-in, the LLM reviews are skipped and only the pattern warnings and the search of commits for live keys run. The plugin tells you so when Claude edits a file in a git repo, at most once a week. Set `ENABLE_CODE_SECURITY_REVIEW=0` if that is what you want; it also hides the notice.

On the default API host, a claude.ai token (`sk-ant-oat`) that arrives as `ANTHROPIC_API_KEY`, for example from an `apiKeyHelper`, is sent as a bearer token. On hosts other than Claude Code, any other `ANTHROPIC_AUTH_TOKEN` is not used without a base URL, because it is meant for a gateway: set `ANTHROPIC_BASE_URL` to that gateway.

On Claude Platform on Google Cloud the LLM reviews do not run, also when an API key or token is set. Only the pattern warnings and the search of commits for live keys do, and the plugin tells you so, as above.

### Enabling/disabling layers

| Variable | Default | What it does |
|---|---|---|
| `SECURITY_GUIDANCE_DISABLE=1` | unset | Kill switch — disables the entire plugin |
| `ENABLE_PATTERN_RULES=0` | on | Disable layer 1 (regex pattern warnings) |
| `ENABLE_CODE_SECURITY_REVIEW=0` | on | Disable all LLM reviews (Stop hook + commit/push) |
| `ENABLE_STOP_REVIEW=0` | on | Disable only the Stop-hook diff review, keeping commit/push reviews. Useful for multi-agent / shared-worktree setups where another agent can move HEAD between a worker's turns |
| `ENABLE_COMMIT_REVIEW=0` | on | Disable layer 3 (agentic commit review) and the search for live keys |
| `ENABLE_KEY_SCAN=0` | on | Disable only the search for live keys in commits |
| `MAX_COMMIT_REVIEWS_PER_HOUR=<n>` | `20` | The most commit reviews, and separately the most push reviews, that one session runs in a rolling hour. A commit or push past the limit still goes through, without a review and without a message; a later push can still review the commit. A value that is not a whole number is ignored; `0` or less runs none. It counts reviews, not tokens or cost, and does not limit the Stop-hook diff review |
| `SECURITY_GUIDANCE_PERSIST_SESSIONS=1` | unset | Keep the reviewer's own Claude Code runs as session transcripts (see [Privacy and data handling](#privacy-and-data-handling)) |

### Hook output for other hosts

```bash
SECURITY_GUIDANCE_PORTABLE_OUTPUT=1   # default: detected
```

The hooks' JSON output carries two fields that only Claude Code reads (`metrics` and `rewakeSummary`), and the SessionStart hook prints a separate `{"async": ...}` line first. A host that validates hook output against a closed schema rejects them. In portable mode they are left out, so every hook prints one JSON object with only the standard fields (`decision`, `reason`, `systemMessage`, `hookSpecificOutput`), and the SessionStart hook runs to completion before the host continues. It turns on by itself when the host passes `PLUGIN_ROOT` and does not identify itself as Claude Code; set the variable to `1` or `0` to force it either way.

### Higher-recall mode

```bash
SG_DUAL_OR=on   # default off
```

Runs two parallel review calls and unions the findings. Catches a few percentage points more vulnerabilities in our testing, at roughly 2× the API cost per review. Most users don't need it.

## Org-specific policies

Drop a `claude-security-guidance.md` in any of:

- `~/.claude/claude-security-guidance.md` — user-wide rules (when `CLAUDE_CONFIG_DIR` is set, the same file in that directory is read too)
- `<project>/.claude/claude-security-guidance.md` — project rules, intended to be committed
- `<project>/.claude/claude-security-guidance.local.md` — local overrides, intended to be `.gitignore`'d

The project files keep loading after the session moves to another folder of the project (`cd src`). A `.claude` in the folder it moved to is read too, after the project's. In a linked worktree, that worktree's own files are the project files.

Project files must be regular files: a link there, or a `.claude` folder that is a link, is skipped.

These are loaded and concatenated into the LLM diff review's prompt in the order user → project → project-local. If the combined size exceeds the 8 KB prompt budget, the tail is truncated, so user-wide rules are kept and project-local rules are dropped first. The agentic commit reviewer (layer 3) does not currently read this file. Example:

```markdown
# Acme security rules

- All SELECTs against the `customers` or `orders` tables MUST go through `db.replica`,
  never `db.primary`. Primary is for writes only.
- Background jobs must not use the user-context auth token; they get
  service-account creds from `jobs.get_service_account()`.
- Calls to `requests.get(url)` with a user-controlled `url` need
  the SSRF-allowlist wrapper at `acme.net.safe_request`.
```

Built-in rules cover common web-vulnerability classes without it — `claude-security-guidance.md` is for things specific to your codebase that the model can't infer.

## Privacy and data handling

The plugin sends data to a model endpoint to perform its reviews. Specifically, each Stop-hook diff review transmits the changed file paths, the diff hunks, and the relevant file contents in the diff; each agentic commit review additionally transmits any files the reviewer pulls in via `Read`/`Grep`/`Glob` while tracing data flow. Your `claude-security-guidance.md` contents (user, project, and local) are appended to the prompt on every review, so don't put secrets in it.

Files whose name says that they hold secrets, such as `.env` or a private key, are left out, mostly also in the change that gives them another name. So is, in the Stop-hook diff review, a file that the last commit holds encrypted (git-crypt, transcrypt, Ansible Vault, age, PGP, or, unless it is very short, a tool of your own whose output is not text), or a data file with SOPS values, while you have it in plaintext. While such a file is deleted or moved and that is not committed, this also goes for new files with its name, and mostly for those with its extension in its folder. For SOPS values and a tool of your own it goes only for files in its folder, with SOPS only for those with its name. The agentic commit review can still open any file in the repository. Any other file is sent whatever it holds, `secrets.yaml` for example.

Where that data goes depends on your Claude Code configuration:
- **Default (Anthropic API / subscription):** sent to `api.anthropic.com` and handled under Anthropic's [Commercial Terms](https://www.anthropic.com/legal/commercial-terms) and [Privacy Policy](https://www.anthropic.com/legal/privacy).
- **LLM gateway** (`ANTHROPIC_BASE_URL` set to a URL): sent to your gateway URL instead, with the headers in `ANTHROPIC_CUSTOM_HEADERS` (except `anthropic-beta`). The gateway operator's terms apply.
- **Claude apps gateway, signed in with `/login`:** your installed Claude Code sends the reviews to the gateway, using its own stored sign-in. The plugin never reads the sign-in. The gateway operator's terms apply. When the plugin uses an exported key instead (see [Credentials](#credentials)), the reviews go where that key goes.
- **3rd-party providers** (Bedrock / Vertex / Foundry / Mantle / Claude Platform on AWS): sent to your configured provider endpoint. The provider's data-handling terms apply (e.g., AWS / GCP / Azure).

The plugin writes its own debug log to `~/.claude/security/log.txt` (override with `SECURITY_GUIDANCE_DEBUG_LOG`). The log contains diffstate metadata, finding categories, the Agent SDK's own warnings and errors, and up to 20 lines of stderr from each Claude Code run the plugin starts for a review (20 in all for each agentic commit review, which starts several runs) — no full file contents or model prompts — and rotates at 1 MB. The log is not uploaded.

The agentic commit reviewer, and every review on a 3rd-party provider, runs an inner Claude Code through the Agent SDK. The plugin starts it with `--no-session-persistence`, so these runs are not saved as session transcripts under `~/.claude/projects/`. Set `SECURITY_GUIDANCE_PERSIST_SESSIONS=1` to keep them, for example to debug a review; a saved transcript contains the full review prompt, including diff hunks, and is removed by Claude Code's normal session cleanup (`cleanupPeriodDays`). A Claude Code older than 2.0.63 does not have the flag; the review then runs without it and is saved as before.

### Usage data

The plugin's hooks report numbers and true/false values about their own work to Claude Code, in the `metrics` field of their output. The plugin sends them nowhere itself. Claude Code can add them to its [usage metrics](https://code.claude.com/docs/en/data-usage#telemetry-services); that page says who receives those. The values cover:

- **Reviews:** whether a review ran or why it was skipped, how long it took, how many files it covered, how many findings and of which severity, how many live keys a commit added, tokens, estimated cost, and error codes. When a model call fails, also which network settings were in use (a proxy, a custom CA file, an empty certificate store).
- **Pattern warnings:** which built-in rules matched, and which were fixed or left at the end of the turn, as numbers. For your own rules, counts, timings and flags for how they are written, never their names or text.
- **The repository and the turn:** counts, sizes and timings (for example commits, changed and untracked files, files whose name looks like a secret, index entries, size of a diff), how changes relate to Claude's own edits, which kinds of settings that name programs for git the repository has (for example Git LFS or nbstripout), and a sample of Bash calls without a commit or push in them (that there was one, not the command).
- **The setup:** flags such as "no git repository", "no credentials", "reviews go through a gateway" or "on a WSL drive", the plugin's and Python's versions, other Pythons found, and how the hooks were started and the Agent SDK was installed (result codes, times, and a number from 0 to 999 computed from an install error line).

They hold no code, diffs, prompts, commands, text of findings, file names, paths, URLs or repository names.

Claude Code's metrics are off by default on Bedrock, Vertex, Foundry and Claude Platform on AWS, and `DISABLE_TELEMETRY=1`, `DO_NOT_TRACK=1` or `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` turns them off elsewhere. With a claude.ai sign-in these variables also stop the LLM reviews (see [Credentials](#credentials)); reviews on an API key, a cloud provider or a Claude apps gateway sign-in keep running. `SECURITY_GUIDANCE_DISABLE=1` stops the plugin's work but not the field. In [portable mode](#hook-output-for-other-hosts) the hooks leave the field out.

### Review usage and cost

The LLM reviews use your API path, so they cost tokens (or subscription usage) on top of your own session. The default reviewer is the newest Opus model. On the Anthropic API path the diff review on Stop calls the API directly, so it does not appear in Claude Code's own cost figures or transcripts. After each review the plugin writes one line to its debug log:

```
Review usage: review=stop session=<session id> model=claude-opus-5-5 calls=1 in=31994 out=3250 cache_read=0 cache_write=0 est_cost_usd=0.1930
```

- `review` is `stop`, `commit` or `push`; `session` is the Claude Code session that triggered it.
- `calls` counts API requests for the diff review and reviewer runs for the agentic commit/push review, where `model` is the model that was asked for (`opus` if the endpoint can't list its models).
- `est_cost_usd` is an estimate at list prices, not a bill: on a subscription the review counts against your usage limits instead. A trailing `~` means the model had no entry in the plugin's price table and the rate of a similar model, or a default one, was used. A review cut short (timeout, session exit) may not be counted.
- The log rotates at 1 MB, so copy these lines out if you need a longer history.

To spend less, set `SECURITY_REVIEW_MODEL` (diff review) and `SG_AGENTIC_MODEL` (commit/push review) to a cheaper model, or turn reviews off (see [Enabling/disabling layers](#enablingdisabling-layers)).

## Limitations

This is a best-effort assistive tool, not a guarantee. Treat findings as suggestions, not as a substitute for human code review, SAST/DAST, dependency scanning, or pen-testing. The reviewer can miss vulnerabilities, produce false positives, and may behave differently across codebases, languages, and model versions. **No warranty is provided** — use is subject to Anthropic's [Commercial Terms](https://www.anthropic.com/legal/commercial-terms).

## Troubleshooting

**Plugin doesn't seem to fire** — check that `~/.claude/claude-security-guidance.md` (or hook activity) shows in debug logs. Run Claude Code with `--debug-file /tmp/claude/debug.txt` and grep for `security_reminder_hook`. The plugin also writes its own log to `~/.claude/security/log.txt`.

**Looking into one commit review** — set `SECURITY_GUIDANCE_PERSIST_SESSIONS=1` before the run; the reviewer's prompt, tool calls and answer are then kept as session transcripts under `~/.claude/projects/`.

**Review never finds anything** — verify your API path works, and that credentials reach the plugin (see [Credentials](#credentials)): `~/.claude/security/log.txt` says `no API credentials` when they don't. When a commit or push review gets no usable answer from the model, Claude is told once per session for each kind of review and failure (for example "Commit security review did not complete: …"), and the reason is logged. If a commit whose review failed is pushed later from Claude Code, the push review checks it. On 3P providers, if you set `SECURITY_REVIEW_MODEL`, check it is a provider-specific id your account can invoke. On LLM gateways, check the gateway's logs for `POST /v1/messages` traffic from the plugin. In a session signed in to a Claude apps gateway with `/login`, reviews run only when `claude auth status` shows the gateway and that you are logged in. They run through the Claude Code at `~/.local/bin/claude`, where the native installer puts it on macOS and Linux, or on Windows at `~\.local\bin\claude.exe`. For any other install, if no key is set, set `SG_AGENTIC_CLI_PATH` to its full path.

**The log says `git failed`** — git itself failed at the end of a turn. The files that Claude's edit tools wrote are then reviewed at the end of the next turn, but not after four such turns in a row (two where the diff itself failed), nor when the diff took too long. Changes made only by shell commands are not kept.

**Too many false positives** — set `SECURITY_REVIEW_MODEL` to a cheaper model (`claude-sonnet-5-5`) and re-evaluate; if precision is the priority, stay on the default.

**Want to silence a specific finding** — add a comment to the line explaining why it's safe; the LLM reviewer treats inline justifications as exclusions. For systemic exclusions, document them in your `claude-security-guidance.md`.

## Reporting issues

Open an issue on the [security-guidance plugin repo](https://github.com/anthropics/claude-code/issues) with:
- The Claude Code CLI version (`claude --version`)
- Provider setup (1P / Bedrock / Vertex / LLM gateway / etc.)
- A minimal repro diff
- The relevant section of `~/.claude/security/log.txt`
