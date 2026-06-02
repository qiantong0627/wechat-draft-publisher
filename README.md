# WeChat Draft Publisher

A safety-first CLI and Codex plugin for saving reviewed Markdown or styled HTML
articles to a WeChat Official Account draft box.

The project intentionally stops at the draft box. It does not expose a final
publication command or call WeChat's `freepublish` endpoints.

## Why This Exists

Content teams often want an agent to handle repetitive draft preparation while
keeping the irreversible publication decision human-controlled. This tool:

- renders Markdown into WeChat-friendly inline HTML;
- uploads local body images and a cover through the official server API;
- creates, inspects, lists, and updates drafts;
- preserves design-heavy HTML blocks with an optional hybrid screenshot mode;
- stores credentials locally with file mode `600`;
- keeps final preview, approval, and publication in the WeChat admin console.

## Install

```bash
git clone https://github.com/qiantong0627/wechat-draft-publisher.git
cd wechat-draft-publisher
python3 -m pip install .
```

For hybrid HTML capture:

```bash
python3 -m pip install '.[hybrid]'
playwright install chromium
```

## Configure

```bash
wechat-draft configure
wechat-draft public-ip
wechat-draft doctor
```

`configure` prompts for the WeChat Official Account `AppID` and `AppSecret`.
Do not pass the secret on the command line unless necessary, because shell
history may retain it. Credentials are stored under:

```text
~/.config/wechat-draft-publisher/
```

See [setup.md](plugins/wechat-draft-publisher/skills/wechat-draft-publisher/references/setup.md) for IP
whitelist troubleshooting.

## Use

Start from the bundled
[article template](plugins/wechat-draft-publisher/skills/wechat-draft-publisher/assets/article-template.md).

```bash
# Local preview without a WeChat API call
wechat-draft render article.md --output /tmp/article.html

# Validate the payload without writing a draft
wechat-draft create article.md --dry-run

# Create or update a reviewed Markdown draft
wechat-draft create article.md
wechat-draft update MEDIA_ID article.md

# Preserve a styled HTML layout
wechat-draft create-html article.html --title "Draft title" --digest "Summary"

# Capture selected design-heavy blocks as uploaded images
wechat-draft create-html article.html --title "Draft title" --hybrid

# Inspect recent drafts
wechat-draft list
wechat-draft get MEDIA_ID
```

Receipts are written to:

```text
~/.local/share/wechat-draft-publisher/receipts/
```

Override that location with `wechat-draft configure --archive-dir PATH` or
`WECHAT_DRAFT_ARCHIVE_DIR`.

## Codex Plugin

The repository includes a Codex plugin manifest and a reusable
`$wechat-draft-publisher` skill. The skill teaches Codex the review-first
workflow and keeps the no-auto-publish boundary explicit.

After this repository is available on GitHub, add its marketplace:

```bash
codex plugin marketplace add qiantong0627/wechat-draft-publisher
```

Then restart Codex and install `wechat-draft-publisher` from the plugin
directory.

## Develop

```bash
python3 -m pip install -e .
./scripts/validate.sh
```

When the Codex built-in validation helpers are installed, the script runs them
as well. Contributors without Codex still get unit tests, CLI smoke checks, and
the repository scan.

## Security Boundary

- Never commit `AppID`, `AppSecret`, access tokens, receipts, or draft IDs.
- Never paste `AppSecret` into an agent chat.
- Review the generated draft in the WeChat admin console before publication.
- Do not add final-publication automation to this repository.

See [SECURITY.md](SECURITY.md) for reporting guidance.
