# Claude Plugins

Anthropic's official collection of plugins for Claude Code.

> **Want to publish a third-party plugin?** Submit it through the [Claude Directory](https://claude.ai/directory/manage). Plugins submitted there are available across Claude products. Pull requests for third-party plugins are not monitored in this repository.

## What is changing

- Plugins are now submitted through the [Claude Directory](https://claude.ai/directory/manage) and published across Claude products.
- `.claude-plugin/marketplace.json` is being phased out for third-party plugins. It will gradually contain only Anthropic-maintained plugins.
- This repository is the home of Anthropic-maintained plugins. Repository checks apply to folders in this repository, not to plugins hosted elsewhere.

> **Security:** Always review a plugin before installing or updating it. Anthropic does not control the MCP servers, files, or other software included in a plugin and cannot guarantee that every plugin works as expected or has no effect on your system. Read each plugin's documentation before use.

## Repository structure

- [`plugins`](plugins/) — Plugins developed and maintained by Anthropic.
- [`external_plugins`](external_plugins/) — Third-party plugins added before submissions moved to the Claude Directory, plus Anthropic channel plugins such as Discord, fakechat, iMessage, and Telegram.

## Install a plugin

Plugins can be installed directly through Claude Code:

```text
/plugin install {plugin-name}@claude-plugins-official
```

Replace `{plugin-name}` with the name of the plugin you want to install.

You can also browse available plugins in Claude Code:

```text
/plugin > Discover
```

## Contributing

### Third-party plugins

Submit and manage third-party plugins through the [Claude Directory](https://claude.ai/directory/manage).

Do not open a pull request here for a third-party plugin. Marketplace pull requests are not monitored, and `.claude-plugin/marketplace.json` is being reduced to Anthropic's own plugins.

### Anthropic-maintained plugins

Plugins under [`plugins`](plugins/) are maintained by Anthropic team members. Use [`plugins/example-plugin`](plugins/example-plugin/) as a reference for the expected structure.

Every plugin folder is checked during pull requests, even if it is not listed in `marketplace.json`.

## Plugin structure

A plugin typically uses this structure:

```text
plugin-name/
├── .claude-plugin/
│   └── plugin.json      # Plugin metadata (required)
├── .mcp.json            # MCP server configuration (optional)
├── commands/            # Slash commands (optional)
├── agents/              # Agent definitions (optional)
├── skills/              # Skill definitions (optional)
└── README.md            # Plugin documentation
```

## Plugin names are permanent

The `name` field is a permanent identifier, or **immutable slug**. Once a plugin is published, do not change its `name`. Users install plugins using this slug, so changing it can make their existing installation stop working and return a `plugin-not-found` error.

To change the name shown in the Claude interface, update `displayName` instead.

If renaming is unavoidable, add a migration entry to the top-level `renames` map in `.claude-plugin/marketplace.json`:

```json
{
  "renames": {
    "old-name": "new-name"
  }
}
```

Claude Code reads this map and transparently redirects the old slug during the user's next marketplace sync.

## Skill-bundle plugins

If a plugin source repository contains skill folders with `SKILL.md` files but does not include a `.claude-plugin/plugin.json` manifest, the marketplace entry can declare the skills directly by using `strict: false` and a `skills` array:

```json
{
  "name": "example-bundle",
  "description": "Brief description of the bundled skills.",
  "author": { "name": "Author Name" },
  "category": "development",
  "source": {
    "source": "git-subdir",
    "url": "https://github.com/example-org/sdk.git",
    "path": "packages/agent-skills",
    "ref": "main",
    "sha": "<commit sha>"
  },
  "strict": false,
  "skills": [
    "./skill-a",
    "./skill-b",
    "./skill-c"
  ],
  "homepage": "https://github.com/example-org/sdk"
}
```

Each path in `skills` is relative to `source.path` and points to a directory containing a `SKILL.md` file. Paths may reference nested directories, so `./libA/skill-1` and `./libB/skill-2` can expose skills from separate subdirectories.

Claude Code registers each skill using the `<plugin-name>:<skill-name>` format.

For the schema details, see [Strict mode](https://code.claude.com/docs/en/plugin-marketplaces) in the marketplace documentation.

## License

Each plugin is subject to the license linked in its own repository or documentation.

## Documentation

For help building Claude Code plugins, see the [official plugin documentation](https://code.claude.com/docs/en/plugins).
