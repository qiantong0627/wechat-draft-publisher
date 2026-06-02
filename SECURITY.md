# Security Policy

## Supported Versions

Security fixes are applied to the latest release.

## Reporting

Please report suspected credential exposure, unsafe endpoint behavior, or
security-sensitive bugs privately to the repository maintainer. Do not open a
public issue containing secrets, tokens, draft IDs, or account identifiers.

## Intended Boundary

This project writes reviewed content to a WeChat Official Account draft box.
It intentionally does not automate final publication and must not call
`freepublish` endpoints.

Credentials are stored locally under `~/.config/wechat-draft-publisher/` with
file mode `600`. They must never be committed to Git.
