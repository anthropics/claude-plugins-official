# Claude Academy

Learn Claude with Claude. When you ask how to use or build with Claude, this plugin helps Claude answer your question and, when there is a strong match, adds the right [Claude Academy](https://academy.claude.com) course, tutorial, or use case to the answer, without you having to ask.

## What's in the plugin

- **The `academy-guide` skill** tells Claude when to look for Academy content and how to recommend it: answer first, suggest at most two items unless you ask for a list, and never invent content.
- **The Claude Academy connector** lets Claude search and read Academy content and, in apps that support it, show you an item as an interactive card. It is read-only and needs no sign-in. The skill uses its `search_academy`, `get_content`, `list_content`, and `show_content` tools.

## Install and set up

- **claude.ai and Cowork:** add the **Claude Academy** plugin (not just the connector of the same name) from the [plugins page](https://claude.ai/customize/plugins). Adding the plugin doesn't always add the connector to your account, so open the plugin, look under **Connectors** and, unless the connector shows as **Connected**, add or connect it there. On Team and Enterprise plans, an Owner adds the connector for the organization first, so ask an Owner if you can't add it yourself. In a chat, select **+** in the message box and check that Claude Academy is turned on under **Plugins** or **Connectors**.
- **Claude Code:** run `/plugin directory` (v2.1.287 or later) and pick **Claude Academy**. Enabling the plugin adds the connector, with no separate setup.

If you already use the Claude Academy connector, the plugin uses that same server. If you uploaded the `academy-guide` skill yourself, remove that copy first.

## What it sends and fetches

- When the connector is available, Claude sends its search words, any filters it uses, and which items it reads or shows you to `https://academy.claude.com/mcp`. The card loads its pages, images, and exercise code from there too.
- When the connector isn't available, the skill has Claude try to fetch the public catalog at `https://academy.claude.com/assets/data/catalog.json`. If the fetch is refused or fails, as can happen on claude.ai, the skill tells Claude not to name a course, tutorial, or use case. If you're looking for learning content, it has Claude link to an Academy product or topic page, or the searchable library, instead.

The plugin connects only to academy.claude.com, apart from fonts it may load from assets.claude.ai. The connector is anonymous. Where search ranks by meaning, one of Anthropic's service providers may also process the search words. See Anthropic's [Privacy Policy](https://www.anthropic.com/legal/privacy), the connector's [privacy notes](https://academy.claude.com/help/mcp#privacy), and Academy's FAQ, [What happens to what I type in search?](https://academy.claude.com/help/faq#search-privacy)

## Try asking

- "How do I get started with Claude projects?"
- "What can Claude Code do? I've never used it."
- "Is there a course on rolling Claude out to my team?"

## Learn more

- Documentation: [Claude Academy connector help](https://academy.claude.com/help/mcp)
- Support: [Contact Academy support](https://academy.claude.com/help/faq#contact-support)

## Maintenance status

Maintained by Anthropic and provided as is, without warranty. Report problems to [Academy support](https://academy.claude.com/help/faq#contact-support), not through GitHub issues. We triage what you report but won't fix every bug or add every feature, and we don't accept outside contributions.

## License

Copyright 2026 Anthropic PBC.

Apache-2.0. See `LICENSE`.
