#!/usr/bin/env python3
"""Scaffolds an AlphaEvolve / OpenEvolve optimization workspace from ./templates.

Creates initial_program.py, evaluator.py, config.yaml and evolve_local.py.
Existing files are never overwritten.

With --spec task_spec.json (made by task_spec.py), the spec is copied into the workspace
and its guard values are written into the new evaluator.py knobs (SEED, HELD_OUT_SEED,
TIMEOUT_S, MAX_CODE_CHARS, BLIND_MODE, FAILURE_SCORE, FORBIDDEN_IMPORTS, EMIT_INSIGHTS,
VERIFY_MODE, CHECK_OUTSIDE_BLOCK, BLOCK_INTROSPECTION, CHECK_DETERMINISM) and
config.yaml's evaluator timeout. Metrics, data loading and slice labels still have to be written
by hand (or by the agent) from the spec: the template is a knapsack example.
"""

import argparse
import json
import math
import re
import shutil
import sys
from pathlib import Path

# Templates live next to this script, so it works no matter which directory you run it from.
TEMPLATES = Path(__file__).resolve().parent / "templates"
# The four files a workspace needs. Edit the copies in the workspace, not the templates.
FILES = ("initial_program.py", "evaluator.py", "config.yaml", "evolve_local.py")


def _set_knob(source: str, name: str, value) -> str:
    """Replaces the value of a top-level `NAME = value  # comment` line, keeping the comment."""
    pattern = re.compile(rf"^({re.escape(name)} = )(.*?)(\s+#.*)?$", re.M)
    if not pattern.search(source):
        raise SystemExit(f"evaluator template has no {name} knob")
    return pattern.sub(lambda m: m.group(1) + repr(value) + (m.group(3) or ""), source, count=1)


def _evaluator_from_spec(spec: dict) -> str:
    g = spec["guards"]
    source = (TEMPLATES / "evaluator.py").read_text(encoding="utf-8")
    for name, value in (("SEED", g["deterministic_seed"]), ("HELD_OUT_SEED", g["held_out_seed"]),
                        ("TIMEOUT_S", g["timeout_seconds"]), ("MAX_CODE_CHARS", g["max_code_chars"]),
                        ("BLIND_MODE", g["blind_mode"]), ("FAILURE_SCORE", float(spec["objective"]["failure_score"])),
                        ("FORBIDDEN_IMPORTS", list(g["forbidden_imports"])),
                        ("EMIT_INSIGHTS", spec["vve_pipeline"]["emit_slice_insights"]),
                        ("VERIFY_MODE", g["verification_mode"]), ("CHECK_OUTSIDE_BLOCK", g["check_outside_block"]),
                        ("BLOCK_INTROSPECTION", g["block_introspection"]),
                        ("CHECK_DETERMINISM", g["check_determinism"])):
        source = _set_knob(source, name, value)
    return source


def _config_from_spec(spec: dict) -> str:
    source = (TEMPLATES / "config.yaml").read_text(encoding="utf-8")
    # OpenEvolve's own timeout must stay above TIMEOUT_S, so the evaluator's inner limit fires first.
    outer = max(30, math.ceil(spec["guards"]["timeout_seconds"]) + 10)
    return re.sub(r"^(evaluator:\n  timeout: )\d+", lambda m: m.group(1) + str(outer), source, count=1, flags=re.M)


def scaffold(target_dir: Path, task_name: str, spec: dict | None = None, spec_path: Path | None = None) -> None:
    """Copies the templates into target_dir and prints what was created or skipped as JSON."""
    target_dir.mkdir(parents=True, exist_ok=True)
    # evolve_local.py stores each evaluated program here.
    (target_dir / "candidates").mkdir(exist_ok=True)
    created, skipped = [], []
    generated = {}
    if spec is not None:
        generated = {"evaluator.py": _evaluator_from_spec(spec), "config.yaml": _config_from_spec(spec)}
    for name in FILES:
        dest = target_dir / name
        # Never overwrite: an existing evaluator or program may already hold your own edits.
        if dest.exists():
            skipped.append(str(dest))
        elif name in generated:
            dest.write_text(generated[name], encoding="utf-8", newline="")
            created.append(str(dest))
        else:
            shutil.copyfile(TEMPLATES / name, dest)
            created.append(str(dest))
    result = {"task": task_name, "workspace": str(target_dir.resolve()),
              "created_files": created, "skipped_existing": skipped}
    if spec is not None:
        dest = target_dir / "task_spec.json"
        if dest.exists():
            skipped.append(str(dest))
        else:
            shutil.copyfile(spec_path, dest)
            created.append(str(dest))
        if str(target_dir / "evaluator.py") in skipped:
            result["warning"] = "evaluator.py already existed, so the spec's guard values were not applied to it"
        result["applied_from_spec"] = {k: spec["guards"][k] for k in
                                       ("deterministic_seed", "held_out_seed", "timeout_seconds", "max_code_chars",
                                        "blind_mode", "forbidden_imports", "verification_mode",
                                        "check_outside_block", "block_introspection", "check_determinism")}
        result["applied_from_spec"]["failure_score"] = spec["objective"]["failure_score"]
        result["applied_from_spec"]["emit_slice_insights"] = spec["vve_pipeline"]["emit_slice_insights"]
        vve = spec["vve_pipeline"]
        if not (vve["validate_output_type"] and vve["reject_nan_inf"]):
            result["note"] = ("the template's validate() stage always checks output types and NaN/inf; "
                              "the spec's false values were not applied, because skipping validation "
                              "lets malformed output reach the score")
        slices = ", ".join(vve["slice_keys"]) or "the spec names none"
        result["still_to_write"] = ("evaluator.py still scores the knapsack example: implement the spec's "
                                    "dataset loading, objective.components with their transforms and the "
                                    "held-out split, keep validate() / verify() / score() separate, and make "
                                    f"case_slices() return the spec's slice keys ({slices}).")
    # JSON output so an agent can parse the result directly.
    print(json.dumps(result, indent=2, ensure_ascii=False))


def _load_spec(path: Path) -> dict:
    # task_spec.py sits next to this script; import it for the same validation rules.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from task_spec import validate_spec
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"cannot read spec {path}: {exc}")
    errors = validate_spec(spec)
    if errors:
        raise SystemExit("invalid task_spec.json:\n  " + "\n  ".join(errors))
    return spec


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Scaffold an AlphaEvolve workspace")
    parser.add_argument("--target-dir", default="./evolve_workspace", help="directory to create")
    parser.add_argument("--task-name", default=None, help="name of the optimization task")
    parser.add_argument("--spec", default=None, help="task_spec.json from task_spec.py parse")
    args = parser.parse_args()
    spec = _load_spec(Path(args.spec)) if args.spec else None
    name = args.task_name or (spec["task_name"] if spec else "optimization_task")
    scaffold(Path(args.target_dir), name, spec, Path(args.spec) if args.spec else None)
