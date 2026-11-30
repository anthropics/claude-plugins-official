# Changelog

Each release gets a new number in `.claude-plugin/plugin.json`; Claude Code only offers an update when that number changes.

## 1.2.0

- **Rule extraction has no target count.** Extractors were told to aim for one rule per 40 to 80 lines, so dense code such as stored procedures came back as a few rules that each held many decisions. The number of rules now follows the business logic: separate decisions get separate rules, and every threshold and outcome must appear in one. Plumbing is still skipped. Dense code yields more rules and so uses more agents; the estimate and the question before a large run account for that.
- **Smaller shards for rule extraction.** An extractor given thousands of lines of dense logic leaves thresholds and whole checks out of its answer. Shards built from the directory tree now hold about 1,000 lines instead of 5,000, and a file longer than 1,500 lines is cut into line ranges, one extractor each. Large systems get more shards, so more agents, and some need several runs.
- **Fewer rules and files dropped without notice.** Two rules in one file are duplicates only when their names match and their lines overlap; names in non-Latin scripts and names that differ by a sign such as `<` or `≥` no longer collide. The shard builder reads more database file types (`.prc`, `.pls`, `.trg`, `.fnc`, `.pc` and others) and UTF-16 files, calls a system tiny only when it also has at most 1,000 lines, and reports unrecognized extensions, unreadable files and source files the map leaves out (`--unmapped` shards them too). Edge cases are cut at 1,000 characters instead of 200.

## 1.1.0

- **Target versions are looked up, not remembered.** Every command that proposes, confirms or builds for a version checks that it is still supported, writes a **Target versions** table (support end, source, date checked) and proposes nothing out of support. A version you named is kept, with a warning and the supported alternative; one that could not be checked is marked `unverified` for a person to confirm.

## 1.0.0

- **A front door.** `/code-modernization:modernize` asks what you want done (once), records it in `analysis/<system>/INTENT.md`, shows the road and gives the exact first command. `--source <path>` links the code so nothing has to be copied.
- **Same-stack version moves.** `modernize-uplift` catalogs what changes between two versions of the same technology, records a measured baseline, migrates one pilot unit and then the rest by playbook.
- **Independent proof.** `modernize-verify` re-runs the tests from clean, re-runs your own canary, tries inputs nobody used and gives each module one verdict, PROVEN, PARTLY PROVEN or NOT PROVEN, computed by a script from files it parses itself.
- **People decide what only they can.** `modernize-review` records a person's verdict on each flagged rule; the plan, the build and the tests read it. A difference the proof finds is accepted once per input by a person, never by the tool.
- **Comparison that fits real output.** Floating-point output can be compared within a declared, justified tolerance; masks and approvals are listed in the result.
- **Proportional rule extraction.** The same rule found in several files is folded into one, and the number of rules follows the size of the code.
- **A one-page report** (`REPORT.html`, works offline) with the proof, the rules, the map and a next step you can copy.
- **A live progress pane** (early access, terminal): the estate map, the rule review deck, the sign-off dialog and the proof at a glance.
- **Usage counts** (whole numbers only, off by switch): which commands run, how far a system gets, what the plugin runs on (operating system, python status, path problems on Windows), and which kinds of failure happen (python missing, blocked by a permission rule, model errors, the plugin's own script errors). Once per version and machine at session start it also says what it runs on. See the Telemetry section of the README.
