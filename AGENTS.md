# Repository Guide

## Project Layout

- CLI implementation: `plugins/wechat-draft-publisher/src/wechat_draft_publisher/cli.py`
- Codex plugin manifest: `plugins/wechat-draft-publisher/.codex-plugin/plugin.json`
- Installable Codex skill: `plugins/wechat-draft-publisher/skills/wechat-draft-publisher/`
- Tests: `tests/`

## Mandatory Rules

- Never add a final-publication command or call WeChat `freepublish` endpoints.
- Never commit credentials, access tokens, receipts, account identifiers, or
  real draft IDs.
- Keep CLI changes synchronized with the README and bundled skill when user
  workflows change.
- Run `$code-change-verification` before handing off code changes.

## Build And Test

```bash
python3 -m pip install -e .
./scripts/validate.sh
```
