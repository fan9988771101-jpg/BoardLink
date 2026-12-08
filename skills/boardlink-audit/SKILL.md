---
name: boardlink-audit
description: >-
  Pointer to the authoritative BoardLink Dual-Harness × Tri-Model Skill at
  the repository root (`../../SKILL.md`).
---

# BoardLink Multi-Board Interconnect Audit Skill

> **Authoritative Specification**: See the repository-root [SKILL.md](../../SKILL.md) for the complete **Dual-Harness (`Antigravity` + `DeepSeek Harness`) × Tri-Model (`Gemini` + `Claude` + `DeepSeek`)** workflow, file contracts (`mate_result.json` / `primary_input.json` / `blind_input.json`), strict `ReviewerOutput` JSON schema, defect classification, anti-false-positive rules, and blind-review prompt templates.

## Quick Command Reference

```powershell
# 1. Environment check
boardlink doctor

# 2. Prepare deterministic mating + primary/blind context packets
boardlink prepare --mating <mating.json> --out-dir <out_dir>

# 3. Run Primary + Isolated Blind Reviews following ../../SKILL.md
#    (Optional automated API/CLI fallback for blind review: `boardlink review`)

# 4. Deterministic 2/3 majority adjudication
boardlink adjudicate --mate <out_dir>/mate_result.json `
  --review <out_dir>/review_gemini.json `
  --review <out_dir>/review_claude.json `
  --review <out_dir>/review_deepseek.json `
  --out-json <out_dir>/report.json --out-md <out_dir>/report.md

# 5. Copy-on-Write writeback preview (--dry-run) & live JLCEDA Pro writeback
boardlink writeback --report <out_dir>/report.json `
  --mating <mating.json> `
  --out-project outputs/writeback/<case>_annotated --dry-run

boardlink writeback --report <out_dir>/report.json `
  --mating <mating.json> `
  --out-project outputs/writeback/<case>_annotated
```
