# Claude Academy

Learn Claude with Claude. When you ask how to use or build with Claude, this plugin helps Claude answer your question and, when there is a strong match, adds the right [Claude Academy](https://academy.claude.com) course, tutorial, or use case to the answer, without you having to ask.

## What's in the plugin

- **The `academy-guide` skill** tells Claude when to look for Academy content and how to recommend it: answer first, suggest at most two items unless you ask for a list, and never invent content.
- **The Claude Academy connector** lets Claude search and read Academy content. It is read-only and needs no sign-in. The skill uses its `search_academy`, `get_content`, and `list_content` tools.

## Set up the connector

- **claude.ai and Cowork:** adding the plugin doesn't always add the connector to your account. Open the plugin's **Connectors** tab and, unless the connector shows as **Connected**, add or connect it there. On Team and Enterprise plans, an Owner adds the connector for the organization first, so ask an Owner if you can't add it yourself. In a chat, check that it's turned on in the tools menu.
- **Claude Code:** enabling the plugin adds the connector, with no separate setup.

If you already use the Claude Academy connector, the plugin uses that same server.

## What it sends and fetches

- When the connector is available, Claude sends its search words, any filters it uses, and which items and images it reads or shows you to `https://academy.claude.com/mcp`.
- When the connector isn't available, the skill has Claude try to fetch the public catalog at `https://academy.claude.com/assets/data/catalog.json`. If the fetch is refused or fails, as can happen on claude.ai, the skill tells Claude not to name a course, tutorial, or use case. If you're looking for learning content, it has Claude link to an Academy product or topic page, or the searchable library, instead.

The plugin connects only to academy.claude.com, apart from fonts it may load from assets.claude.ai. The connector is anonymous. Where search ranks by meaning, one of Anthropic's service providers also processes the search words. See Anthropic's [Privacy Policy](https://www.anthropic.com/legal/privacy) and Academy's FAQ, [What happens to what I type in search?](https://academy.claude.com/help/faq#search-privacy)

## Try asking

- "How do I get started with Claude projects?"
- "What can Claude Code do? I've never used it."
- "Is there a course on rolling Claude out to my team?"

## Learn more

- Documentation: [Claude Academy connector help](https://academy.claude.com/help/mcp)
- Support: [Claude Academy help](https://academy.claude.com/help/faq)

## Maintenance status

Maintained by Anthropic and provided as is, without warranty. Report problems through the support messenger in the corner of the [Claude Academy help page](https://academy.claude.com/help/faq), not through GitHub issues. We triage what you report but won't fix every bug or add every feature, and we don't accept outside contributions.

## License

Copyright 2026 Anthropic PBC.

Apache-2.0. See `LICENSE`.
