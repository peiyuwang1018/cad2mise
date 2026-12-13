# Baseline: checker and planner 0.2-m3.6

Frozen on 13 Dec 2026 at git tag `v0.2-m3.6` as the reference for every later change.
Plans and checks were produced with `cad2mise-plan` (default settings: 2000 surface samples per
mesh, seed 0) from the STEP files named in each config. The files record version `0.2-m3.5`:
they were run just before the version string was raised to `0.2-m3.6`, with no other code change. The STEP files themselves are not in the
repository (gripper: `local/`, others: `reference_models/`, both git-ignored).

| Assembly | Steps | Order violations (evaluator of v0.2-m3.6) |
| --- | ---: | --- |
| gripper | 15 | 11 / 157 |
| voron24-front-idler-a | 3 | 0 / 13 |
| voron24-a-drive | 7 | 9 / 15 |
| voron24-z-drive | 6 | 43 / 71 |
| voron02-xy-joint-left | 3 | 3 / 6 |
| remibot-j1 | 18 | no reference yet |

Scores use `eval/<assembly>/reference.yaml` as of the tag (gripper: written by Peiyu; Voron: written
by Claude from the official manuals, not yet checked by a person). The evaluator of v0.2-m3.6 does
not score fasteners and counts pairs from the transitive closure of the stages.
