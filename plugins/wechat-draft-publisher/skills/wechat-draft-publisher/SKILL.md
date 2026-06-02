---
name: wechat-draft-publisher
description: Save, inspect, and update Markdown or styled HTML articles in a WeChat Official Account draft box through the official server API. Use when the user asks to configure WeChat Official Account credentials, test draft-box access, render a public-account article, upload article images or a cover, save an article to the WeChat draft box, preserve an HTML article layout while saving a draft, list WeChat drafts, inspect a draft, or overwrite an existing draft after review. This skill deliberately does not publish articles; final publication remains a manual user action in the WeChat Official Account admin console.
---

# WeChat Draft Publisher

Use the official WeChat server API to write reviewed articles into the draft box. Never automate final publication.

## Command

```bash
wechat-draft <command>
```

If the shell alias is unavailable, use:

```bash
python3 scripts/wechat_draft.py <command>
```

## Workflow

1. Keep the article source in the user's workspace. Do not move source files unless requested.
2. For a first-time setup request, read [setup.md](references/setup.md) and guide the user through `configure`, IP whitelist setup, and `doctor`.
3. Before writing a draft, confirm the title, digest, cover, author, and source path.
4. Run `render` for a local HTML preview when formatting changed substantially.
5. Run `create` to add a new draft or `update` to overwrite an existing draft after review.
6. Report the returned draft `media_id`, title, local receipt path, and remind the user to preview and publish manually in the WeChat admin console.

## Article Format

Start from [article-template.md](assets/article-template.md). The frontmatter supports:

```yaml
title: Required title, at most 32 characters
author: Optional author, at most 16 characters
digest: Optional summary, at most 128 characters
cover: Required local cover image path unless --cover-media-id is used
source_url: Optional read-more URL
comments: false
fans_only_comments: false
cover_crop_235_1: Optional crop string, such as 0_0_1_1
cover_crop_1_1: Optional crop string, such as 0_0_1_1
```

Use local Markdown image paths for new body images. The script uploads them through the official content-image endpoint and rewrites the HTML. It compresses oversized body images to fit the API limit.

## Common Commands

```bash
# One-time local credential setup. AppSecret is prompted without echo.
wechat-draft configure

# Show the public IP to add to the WeChat API whitelist.
wechat-draft public-ip

# Verify credentials, IP whitelist, and draft-box access.
wechat-draft doctor

# Preview rendered HTML without calling WeChat.
wechat-draft render article.md --output /tmp/article.html

# Save a new draft.
wechat-draft create article.md

# Preserve an existing styled HTML layout. The .cover element becomes the cover image.
wechat-draft create-html article.html --title "Draft title" --digest "Draft summary"

# Preserve design-heavy HTML blocks as uploaded body images while keeping paragraphs editable.
wechat-draft create-html article.html --title "Draft title" --digest "Draft summary" --hybrid

# Overwrite the first article inside an existing draft after review.
wechat-draft update MEDIA_ID article.md

# Overwrite an HTML-based draft after review.
wechat-draft update-html MEDIA_ID article.html --title "Draft title" --digest "Draft summary"

# Update an HTML draft with high-fidelity body images for the cover, frameworks, timeline, and tables.
wechat-draft update-html MEDIA_ID article.html --title "Draft title" --digest "Draft summary" --hybrid

# Inspect recent drafts.
wechat-draft list
```

## Guardrails

- Never ask the user to paste `AppSecret` into chat.
- Never store credentials inside a workspace or any Git repository.
- Never add a publish command or call a `freepublish` endpoint.
- Use `update` instead of `create` when the user wants to revise an existing draft.
- Prefer `--hybrid` for desktop-oriented HTML reports whose visual modules would lose fidelity after WeChat compaction. The default selectors are `.cover`, `.framework`, `.timeline`, and `table`; use repeated `--hybrid-selector` flags to override them.
- Treat API errors `40164`, `89503`, `89506`, and `89507` as IP whitelist or administrator-confirmation issues; read [setup.md](references/setup.md). For `40164`, trust the IPv4 address reported by WeChat over a generic public-IP lookup because local proxies may route domains differently.
- If official API access cannot be enabled, explain that browser-assisted draft editing is the fallback.

## Resources

- Script: [wechat_draft.py](scripts/wechat_draft.py)
- Setup guide: [setup.md](references/setup.md)
- Article source template: [article-template.md](assets/article-template.md)
