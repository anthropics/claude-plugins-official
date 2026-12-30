# kotlin-lsp

Kotlin language server for Claude Code, providing code intelligence, refactoring, and analysis.

With the plugin enabled and `kotlin-lsp` on your `PATH`, Claude Code can use go-to-definition, find references, hover information, and diagnostics in Kotlin files.

## Supported Extensions
`.kt`
`.kts`

## Installation

Install the Kotlin LSP CLI.

```bash
brew install --cask kotlin-lsp
```

EAP builds expire, so run `brew upgrade --cask kotlin-lsp` regularly to keep the server working. If you installed the old formula, switch with:

```bash
brew uninstall --formula kotlin-lsp && brew install --cask kotlin-lsp
```

## More Information
- [kotlin LSP](https://github.com/Kotlin/kotlin-lsp)