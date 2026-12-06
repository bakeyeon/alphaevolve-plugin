#!/usr/bin/env python3
"""Scaffolds an AlphaEvolve / OpenEvolve optimization workspace from ./templates.

Creates initial_program.py, evaluator.py, config.yaml, evolve_local.py (Mode A),
evolve_watch.py (Mode B in the background, with progress, leap and plateau reports) and
prompts/diff_user.txt (OpenEvolve's prompt with the diversification slots).
Existing files are never overwritten.

With --spec task_spec.json (made by task_spec.py), the spec is copied into the workspace
and its guard values are written into the new evaluator.py knobs (SEED, HELD_OUT_SEED,
TIMEOUT_S, MAX_CODE_CHARS, BLIND_MODE, FAILURE_SCORE, FORBIDDEN_IMPORTS, EMIT_INSIGHTS,
VERIFY_MODE, CHECK_OUTSIDE_BLOCK, BLOCK_INTROSPECTION, CHECK_DETERMINISM, CASCADE) and into
config.yaml (evaluator timeout, max_iterations, max_code_length, early_stopping_patience,
parallel_evaluations, cascade_evaluation, and the LLM models: the local model, plus Claude only
when llm.claude is true). evolve_local.py reads the spec's budget from the workspace copy.
Metrics, data loading and slice labels still have to be written by hand (or by the agent) from
the spec: the template is a knapsack example.
"""

import argparse
import json
import math
import re
import shutil
import sys
from pathlib import Path

# task_spec.py sits next to this script: same validation rules and LLM defaults.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from task_spec import LLM_DEFAULTS, validate_spec  # noqa: E402

# Templates live next to this script, so it works no matter which directory you run it from.
TEMPLATES = Path(__file__).resolve().parent / "templates"
# The files a workspace needs. Edit the copies in the workspace, not the templates.
FILES = ("initial_program.py", "evaluator.py", "config.yaml", "evolve_local.py", "evolve_watch.py",
         "prompts/diff_user.txt", "prompts/full_rewrite_user.txt")
# Up to this size (billions of parameters, read from tags like ":1.5b") a model rewrites the evolve
# block instead of writing diffs: qwen2.5-coder:1.5b wrote no applicable diff in 16 tries.
SMALL_MODEL_B = 3.0


def is_small_model(name: str) -> bool:
    """True for local model names tagged <= SMALL_MODEL_B (e.g. :1.5b, -3b, :270m)."""
    m = re.search(r"[:_-](?:[a-z]*-)?(?:(\d+(?:\.\d+)?)b|(\d{2,4})m)\b", name.lower())
    if not m:
        return False
    size_b = float(m.group(1)) if m.group(1) else float(m.group(2)) / 1000.0
    return size_b <= SMALL_MODEL_B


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
                        ("CHECK_DETERMINISM", g["check_determinism"]), ("CASCADE", spec["budget"]["cascade"])):
        source = _set_knob(source, name, value)
    return source


def _set_yaml(source: str, pattern: str, value: str) -> str:
    """Replaces the value matched by group 2 of `pattern` (group 1 is kept), keeping comments."""
    if not re.search(pattern, source, flags=re.M):
        raise SystemExit(f"config template has no line matching {pattern}")
    return re.sub(pattern, lambda m: m.group(1) + value, source, count=1, flags=re.M)


def _config_from_spec(spec: dict) -> str:
    source = (TEMPLATES / "config.yaml").read_text(encoding="utf-8")
    g, budget = spec["guards"], spec["budget"]
    # OpenEvolve's own timeout must stay above the evaluator's inner limits, so those fire first.
    # The full evaluation runs the candidate twice when check_determinism is on.
    runs = 2 if g["check_determinism"] else 1
    outer = max(60, math.ceil(runs * g["timeout_seconds"]) + 10)
    source = _set_yaml(source, r"^(evaluator:\n  timeout: )(\d+)", str(outer))
    source = _set_yaml(source, r"^(max_iterations: )(\d+)", str(budget["max_generations"]))
    source = _set_yaml(source, r"^(max_code_length: )(\d+)", str(g["max_code_chars"]))
    source = _set_yaml(source, r"^(early_stopping_patience: )(\S+)", str(budget["plateau_generations"]))
    source = _set_yaml(source, r"^(  parallel_evaluations: )(\d+)", str(budget["concurrency"]))
    source = _set_yaml(source, r"^(  cascade_evaluation: )(\S+)", "true" if budget["cascade"] else "false")
    return _llm_from_spec(source, {**LLM_DEFAULTS, **spec.get("llm", {})})


def _marked(source: str, name: str) -> re.Match:
    """The lines between `    # NAME-START` and `    # NAME-END` in config.yaml's llm.models."""
    m = re.search(rf"^    # {name}-START\n(.*?)^    # {name}-END\n", source, flags=re.M | re.S)
    if not m:
        raise SystemExit(f"config template has no {name}-START / {name}-END block")
    return m


def _llm_from_spec(source: str, llm: dict) -> str:
    """Writes the local model, and switches the Claude entry on only when llm.claude is true.
    Weights: local 1 - claude_weight, Claude claude_weight. A Claude weight of 1 drops the local model."""
    weight = llm["claude_weight"] if llm["claude"] else 0.0
    if weight < 1 and is_small_model(llm["local_model"]):
        source = _set_yaml(source, r"^(diff_based_evolution: )(\S+)", "false")
    local = _marked(source, "LOCAL")
    body = local.group(1)
    body = _set_yaml(body, r'^(    - name: )("[^"\n]*")', f'"{llm["local_model"]}"')
    body = _set_yaml(body, r'^(      api_base: )("[^"\n]*")', f'"{llm["local_api_base"]}"')
    body = _set_yaml(body, r"^(      weight: )(\S+)", f"{round(1 - weight, 4)}")
    if weight >= 1:
        body = ""   # Claude only: the user asked for every call to go to Claude
    source = source[:local.start(1)] + body + source[local.end(1):]
    if llm["claude"]:
        claude = _marked(source, "CLAUDE")
        body = re.sub(r"^    # ?", "    ", claude.group(1), flags=re.M)   # uncomment
        body = _set_yaml(body, r'^(    - name: )("[^"\n]*")', f'"{llm["claude_model"]}"')
        body = _set_yaml(body, r"^(      weight: )(\S+)", f"{round(weight, 4)}")
        source = source[:claude.start(1)] + body + source[claude.end(1):]
    return source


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
            dest.parent.mkdir(parents=True, exist_ok=True)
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
        result["applied_from_spec"]["budget"] = spec["budget"]
        llm = {**LLM_DEFAULTS, **spec.get("llm", {})}
        result["applied_from_spec"]["llm"] = llm
        if str(target_dir / "config.yaml") in skipped:
            result["warning_config"] = ("config.yaml already existed, so the spec's budget and LLM settings "
                                        "were not applied to it")
        else:
            small = is_small_model(llm["local_model"]) and not (llm["claude"] and llm["claude_weight"] >= 1)
            result["applied_from_spec"]["answer_mode"] = "full rewrite (small model)" if small else "diff"
        if str(target_dir / "config.yaml") not in skipped and llm["claude"]:
            result["note_llm"] = (f"Mode B mixes in Claude ({llm['claude_model']}, weight {llm['claude_weight']}): "
                                  f"those calls are billed. Set ANTHROPIC_API_KEY before the run, or set "
                                  f"llm.claude to false and scaffold again for a free run.")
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
