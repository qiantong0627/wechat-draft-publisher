---
name: code-change-verification
description: Verify WeChat Draft Publisher changes before handoff. Use after editing CLI code, packaging, plugin metadata, tests, or user workflow documentation.
---

# Code Change Verification

Run from the repository root:

```bash
python3 -m pip install -e .
./scripts/validate.sh
```

Expected result:

- unit tests pass;
- both CLI help commands succeed;
- the skill and plugin validators pass;
- secret scans show only intentional documentation, variable names, and
  guardrail references;
- no final-publication endpoint is present.
