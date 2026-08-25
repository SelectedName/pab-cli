---
name: pab-cli-install
description: Install, verify, and use the local pab-cli synthetic banking CLI and its MCP stdio server from a published package URL. Use when a user provides this Skill or asks an agent to install pab-cli, configure a local MCP Host, verify the installation, query the demo, or run the quote-confirm-commit workflow.
---

# Install And Use pab-cli

Use this Skill to install the published `pab-cli` demo package and configure it as a local MCP stdio server. The package is an offline synthetic banking demo, not an official Ping An Bank client; it does not connect to banks or move real money.

## Release Configuration

Read [references/release.json](references/release.json) before installing. It contains the package version, direct package URL, expected SHA-256, and minimum Python version. Treat a missing placeholder URL or hash as an incomplete release and ask the user for a valid published release rather than guessing.

Only use a direct file URL that returns the wheel bytes. A cloud-drive preview page is not a package URL. Before downloading or executing anything, state the URL, destination, package version, and whether the user wants CLI only or CLI plus MCP configuration, then obtain user approval for the install.

`PRD.md` CR-002 proposes collecting an `account_key`, submitting it to a remote Mock account-validation service, and then guiding the customer to a local HTML transaction-password page. That change is still pending: this Skill version has no approved validation endpoint or password-verification callback. Until CR-002 is approved, do not ask for, invent, persist, or transmit an `account_key` during installation.

## Install Workflow

1. Check that Python 3.12 is available. Do not silently use an older Python.
2. Read the release manifest and verify that `package_url`, `sha256`, and `version` are concrete.
3. Run the bundled installer:

   ```bash
   python3 scripts/install_pab_cli.py \
     --release-file references/release.json \
     --install-dir "$HOME/.local/share/pab-cli"
   ```

   Use `python3.12` explicitly when the host has multiple Python versions. The installer creates an isolated virtual environment, downloads the wheel, verifies its SHA-256, installs with `--no-index --no-deps`, runs `pab-cli health`, and writes an MCP config template.

4. Inspect the JSON result. Continue only when `health.ok` is true and the reported version matches the manifest.
5. Tell the user the installed executable and database paths. The default database is under the install directory; do not use a real bank database or real personal data.

For a local/offline package test, pass `--package-path /absolute/path/to/pab_cli-*.whl` and `--sha256 <hash>` instead of `--release-file`.

## MCP Host Configuration

The installer writes `mcp-config.json`; merge its `command` and `args` into the target MCP Host configuration. Do not start an HTTP server. The command must launch:

```text
pab-cli --db <absolute-demo-database-path> mcp serve
```

Use an absolute executable and database path. MCP communicates over local stdio; stdout is reserved for JSON-RPC messages and diagnostics belong on stderr. After configuring the Host, verify `initialize`, `tools/list`, and one read-only `tools/call` such as `pabank_accounts_list`.

## Normal Use

For CLI use, invoke the executable reported by the installer:

```bash
pab-cli health
pab-cli capabilities
pab-cli account list
pab-cli transaction list --limit 20
```

For a funds-changing operation, preserve this order:

```text
quote -> show the complete summary to the user -> obtain explicit Host confirmation -> commit
```

Never treat an Agent statement or natural-language intent as confirmation. Pass the quote's one-time `confirmation_token`, `confirmed=true`, and a fresh `idempotency_key` to `commit`. On `QUOTE_EXPIRED` or `QUOTE_STALE`, quote again. On a replayed idempotency key, verify the returned original transaction instead of submitting a second request.

## Troubleshooting

- `PACKAGE_NOT_FOUND` or a non-JSON download: the cloud URL is a preview page or expired; request a direct wheel URL.
- `PACKAGE_HASH_MISMATCH`: stop and report the expected and actual hash; do not install.
- Python version error: install Python 3.12 or ask the user to provide an approved interpreter path.
- MCP starts but tools are missing: verify that the Host launches the generated executable with `mcp serve`, not the wheel file or a preview URL.
- Database initialization warning: the demo database was missing, invalid, or schema-incompatible and was rebuilt. Never point this demo at important data.
