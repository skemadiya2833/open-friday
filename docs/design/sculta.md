# Sculta — optional agent CAD (MCP)

[Sculta](https://github.com/wrong-nebula/sculta) is a ~1.7 MB pure-Rust headless 3D polyhedral engine with a declarative `Sculta-Pipe` language, zero-GPU studio PNG/SVG, and a 4-tool MCP server (`eval`, `inspect`, `tx`, `export`). npm package: `sculta-3d` (WASM CLI + MCP).

## Fit vs FreeCAD + Taiga

| | **Sculta** | **FreeCAD + Taiga-S1** |
|--|------------|------------------------|
| Goal | Fast agent-native mesh/CAD for chat | PartDesign in a real FreeCAD document |
| Footprint | ~1.7 MB / ~0.8 MB WASM; ~6–14 MB RAM | FreeCAD install + torch worker + weights |
| Interface | MCP / CLI / SKILL.md | Socket + GUI macro |
| Outputs | `.glb` `.step` `.3mf` `.stl` `.obj` `.png` `.svg` (+ optional `.blend` bridge) | `.FCStd` (+ PNG) |
| Best for | Brackets, flanges, enclosures, print-ready solids, previews | Owner already in FreeCAD / FCStd handoff |

They are complementary. Do not replace FreeCAD with Sculta; route by ask:

- “Make a flange / box / enclosure / GLB / STL / STEP” → prefer Sculta when enabled.
- “Open FreeCAD / FCStd / PartDesign / Taiga” → existing `cad` skill.

## Integration (Friday)

1. **MCP** — `sculta` in `config/mcp_servers.yaml`, started when Systems pref `sculta_enabled` is on (same pattern as `cua` / `artemis`). Command: `npx -y -p sculta-3d sculta-mcp`. Needs Node 18+.
2. **Skill** — `friday/skills/builtin/sculta` plans `Sculta-Pipe` (`friday/sculta/planner.py`) and builds via MCP (`friday/sculta/runner.py`) into `data/workspace/cad/sculta/`.
3. **Intent** — conversational CAD asks route to `sculta` when the pref is on; FreeCAD / `.fcstd` / Taiga / PartDesign stay on `cad` (`friday/assistant/intent.py` → `_cad_skill_id`).
4. **No GPL vendoring** — do not copy Sculta source into the Friday tree. Clone under `_vendor/sculta` for local study only (gitignored). License is **GPL-3.0-or-later**.
5. **Optional later** — agentskills `SKILL.md` quarantine install; GBNF for constrained local decode (`sculta spec --gbnf`).

## Config

| Pref / env | Purpose |
|------------|---------|
| `sculta_enabled` / `FRIDAY_SCULTA` | Start Sculta MCP with Friday |

Default unit for mechanical / print work: `mm` (`units("mm")` in scripts or CLI `--unit mm`).

## Smoke (owner machine)

```powershell
npx -y sculta-3d --version
# Systems → CAD → Sculta MCP on, restart Friday
# Chat: "make a 40x30x10 flange with a 6mm hole"
# Artifacts: data/workspace/cad/sculta/part_*.glb (+ .png)
```

Reference clone (optional): `_vendor/sculta` — never commit.
