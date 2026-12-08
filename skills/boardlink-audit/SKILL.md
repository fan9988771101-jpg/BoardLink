---
name: boardlink-audit
description: >-
  Pointer to the authoritative BoardLink Agent Skill at the repository root
  (`../../SKILL.md`).
---

# BoardLink Multi-Board Interconnect Audit Skill

> **Authoritative Specification**: See the repository-root [SKILL.md](../../SKILL.md) for the complete 3-step zero-config default workflow (auto-discovery `prepare --project` → single-model review & `adjudicate` → in-place colored `writeback` & `--clean`), plus the optional **Dual-Harness × Tri-Model** blind-review mode, strict `ReviewerOutput` JSON schema, defect classification, and anti-false-positive rules.

## Quick Command Reference (Default 3-Step Flow)

> Activate the repository virtual environment first (`.\.venv\Scripts\Activate.ps1` on Windows PowerShell, or `source .venv/bin/activate` on macOS/Linux).

```bash
# 1. Auto-discover connector pairings & prepare review packets (no mating.json needed)
boardlink prepare --project <path.eprj3> --out-dir <out_dir>

# 2. Current host model reviews primary_input.json -> review_primary.json, then adjudicates
boardlink adjudicate --mate <out_dir>/mate_result.json `
  --review <out_dir>/review_primary.json `
  --out-json <out_dir>/report.json --out-md <out_dir>/report.md

# 3. Default in-place red-text writeback (reuses live desktop session if open; blocks cases/)
boardlink writeback --report <out_dir>/report.json --project <path.eprj3>

# After engineer fixes the schematic, one-click clean all [BoardLink] annotations:
boardlink writeback --project <path.eprj3> --clean
```

## Optional Multi-Model Blind Review (High-Risk / Benchmark Mode)

```bash
boardlink adjudicate --mate <out_dir>/mate_result.json `
  --review <out_dir>/review_gemini.json `
  --review <out_dir>/review_claude.json `
  --review <out_dir>/review_deepseek.json `
  --out-json <out_dir>/report.json --out-md <out_dir>/report.md

# For frozen benchmark directories under cases/, always pass --out-project:
boardlink writeback --report <out_dir>/report.json `
  --project cases/case3_mixed_signal/project `
  --out-project outputs/writeback/case3_annotated
```
