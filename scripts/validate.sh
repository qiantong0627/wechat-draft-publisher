#!/usr/bin/env bash
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

python3 -m unittest discover -s tests -v
python3 -m wechat_draft_publisher.cli --help >/dev/null
python3 plugins/wechat-draft-publisher/skills/wechat-draft-publisher/scripts/wechat_draft.py --help >/dev/null

codex_home="${CODEX_HOME:-$HOME/.codex}"
skill_validator="$codex_home/skills/.system/skill-creator/scripts/quick_validate.py"
plugin_validator="$codex_home/skills/.system/plugin-creator/scripts/validate_plugin.py"

if [[ -f "$skill_validator" ]]; then
  python3 "$skill_validator" plugins/wechat-draft-publisher/skills/wechat-draft-publisher
else
  printf 'Skipping Codex skill validator: %s not found\n' "$skill_validator"
fi

if [[ -f "$plugin_validator" ]]; then
  python3 "$plugin_validator" plugins/wechat-draft-publisher
else
  printf 'Skipping Codex plugin validator: %s not found\n' "$plugin_validator"
fi

if command -v rg >/dev/null 2>&1; then
  printf '\nReviewing sensitive-reference scan output:\n'
  rg -n '/Users/|AppSecret|access_token|stable_token|freepublish|Tony' \
    --glob '!README.md' --glob '!SECURITY.md' --glob '!CONTRIBUTING.md' . || true

  if rg -n '/cgi-bin/freepublish|freepublish/' \
    --glob '!README.md' --glob '!SECURITY.md' --glob '!CONTRIBUTING.md' \
    --glob '!scripts/validate.sh' .; then
    printf '\nError: final-publication endpoint detected.\n' >&2
    exit 1
  fi
fi
