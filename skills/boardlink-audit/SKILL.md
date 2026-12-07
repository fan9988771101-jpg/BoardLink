---
name: boardlink-audit
description: >-
  Run BoardLink multi-board interconnect poka-yoke audits across two or more
  JLCEDA / EasyEDA Pro (.eprj3) projects: deterministic geometry & FPC pin
  mapping, primary semantic review, isolated blind review, consensus
  adjudication, and CLI annotation write-back.
---

# BoardLink Multi-Board Interconnect Audit Skill

> **Status**: Milestone M0 scaffold. Full subcommands (`inspect`, `audit`, `annotate`, `benchmark`) will be enabled progressively across Milestones M1–M5.

## Core Principles

1. **Never mentally simulate 3D mirror transformations.** Always run the deterministic Python geometry engine to compute physical `Pin-to-Pin` mappings from `.eprj3` PCB pad coordinates, mounting layer (`TOP`/`BOTTOM`), and mating rules.
2. **Isolate the blind reviewer.** When invoking a secondary model (e.g., DeepSeek / DSH) for independent verification, pass ONLY the deterministic pin-mapping JSON and extracted local subcircuit netlists—never pass the primary reviewer's reasoning or conclusions.
3. **Require concrete evidence for every finding.** Every reported defect must cite board names, connector designators, physical pin pairs, net names, and supporting subcircuit/geometry evidence.

## Workflow (Target)

1. Run `boardlink doctor` to verify Python runtime and `lceda-pro` / `easyeda-pro` CLI availability.
2. Prepare or generate `interconnect.yaml` specifying the `.eprj3` project paths, mating connectors, and physical mating mode.
3. Run deterministic extraction and geometry projection to produce `pin_mapping.json` and Fail-Fast physical/power rule checks.
4. Run primary semantic audit + context-isolated blind audit + evidence arbitration.
5. Export the Markdown audit report and (when requested) write confirmed annotations back into the `.eprj3` schematic via `lceda-pro` CLI.
