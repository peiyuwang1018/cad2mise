# Reference models

Assemblies used to test cad2mise beyond the Remibot gripper. Everything in this folder except this
README is ignored by git: the models stay on your machine and keep their own licences (Voron, for
example, is GPL-3.0; lab and vendor models often may not be shared at all).

## Layout

One folder per model:

```
reference_models/
  voron-2.4-z-drive/
    model.step        # STEP AP214 or AP242, assembly tree and part names kept
    notes.md          # source, licence, units, which sub-assembly, what to treat as bought units
    config.yaml       # optional: only / unit / base / joints, as in eval/gripper/config.yaml
  remibot-j1/
    model.step
    notes.md
```

`notes.md` records where the model comes from and how it is cut: the URL or file it was exported
from, the version, the licence, which sub-assembly, the units. For a model used as a blind test, it
does **not** record the assembly order: that is written down only after the planner has run, in a
separate `reference.yaml`, so the result cannot be tuned towards it.

## Blind tests

1. Write only the configuration (what to read, bought units, base part, joints the geometry cannot
   show such as glue or a set screw). No code changes.
2. Run the planner and the checker, and record the result as it is.
3. A person judges the plan and writes `reference.yaml`. If something is wrong, it goes into the
   handbook's work log; after code is changed because of a model, that model is no longer blind.

## Running

```bash
cad2mise reference_models/voron-2.4-z-drive/model.step -o reference_models/voron-2.4-z-drive/out \
    --config reference_models/voron-2.4-z-drive/config.yaml
cad2mise-check reference_models/voron-2.4-z-drive/model.step \
    --config reference_models/voron-2.4-z-drive/config.yaml \
    --plan reference_models/voron-2.4-z-drive/out/assembly_plan.json
```
