# Contributing

Thanks for helping improve WeChat Draft Publisher.

## Before Opening a Pull Request

```bash
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
python3 -m wechat_draft_publisher.cli --help
python3 plugins/wechat-draft-publisher/skills/wechat-draft-publisher/scripts/wechat_draft.py --help
```

## Guardrails

- Keep final publication manual. Do not add `freepublish` calls.
- Do not commit credentials, tokens, receipts, account identifiers, or draft
  IDs.
- Add focused tests for behavior changes.
- Keep the CLI help, README, and Codex skill instructions synchronized.

Use GitHub Issues for bugs and scoped feature proposals. Redact account-specific
information before attaching logs.
