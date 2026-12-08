#!/usr/bin/env python3
"""Local archive & evaluation CLI for agent-driven AlphaEvolve loops (Mode A).

Commands:
  init      evaluate initial_program.py and start archive.json
  sample    show parents to mutate next: top scorers + diverse picks
  evaluate  register a candidate file, score it, update best_program.py
  status    best candidate and recent history

One loop iteration in Mode A:
  1. `sample` to pick a parent program. It also draws a `directive` for this child.
  2. The agent writes a mutated copy of that parent, following the directive.
  3. `evaluate --candidate new.py --parent-id gen_XXX --directive "..." --rationale "..."` to score it.
  Repeat. The archive remembers every attempt; best_program.py always holds the winner.

Prompt diversification: as in AlphaEvolve, each child gets a randomly drawn directive (a new
algorithm, a simplification, parameter tuning, ...), so the same parent is pushed in different
directions instead of getting the same kind of edit every time. `status` counts how often each
directive was tried and how often it beat its parent. DIRECTIVES matches config.yaml (Mode B).

Cascade: when the evaluator has evaluate_stage1 and CASCADE = True, a child is first scored on a
small subset. Only a valid child scoring at least CASCADE_RATIO x the best full score gets the
full evaluation. A child stopped at stage 1 is marked stage1_only and never becomes best.

Budget: if the workspace has task_spec.json, its budget section is read. evaluate refuses to run
past budget.max_generations, and every result carries `progress`, with `stop_suggested` once the
budget is used up or budget.plateau_generations children in a row brought no improvement.

Workspace files:
  archive.json         every generation with its parent, rationale and metrics
  candidates/gen_*.py  a frozen copy of each evaluated program
  best_program.py      copy of the highest scoring valid candidate

Multi-track mode: pass `--track <name>` (e.g. `--track compact` or `--track ablation`) to keep
isolated `archive_<name>.json`, `best_program_<name>.py`, and `candidates_<name>/` in the same
workspace without overwriting the default run.
"""

import argparse
import importlib.util
import json
import random
import re
import shutil
import sys
import time
from pathlib import Path


def _track_paths(workspace: Path, track: str = "") -> tuple[Path, Path, Path]:
    """Returns `(archive_path, best_path, candidates_dir)` for the default run or a named track."""
    if not track:
        return workspace / "archive.json", workspace / "best_program.py", workspace / "candidates"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", track):
        raise SystemExit(f"invalid --track name {track!r}: use letters, digits, '-' or '_' only")
    return (
        workspace / f"archive_{track}.json",
        workspace / f"best_program_{track}.py",
        workspace / f"candidates_{track}",
    )


def load_evaluator(workspace: Path):
    """Imports the workspace's evaluator.py, so each workspace can have its own evaluator."""
    spec = importlib.util.spec_from_file_location("evaluator", str(workspace / "evaluator.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_archive(workspace: Path, track: str = "") -> dict:
    path, _, _ = _track_paths(workspace, track)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"generations": []}


def save_archive(workspace: Path, data: dict, track: str = "") -> None:
    path, _, _ = _track_paths(workspace, track)
    if track:
        data["track"] = track
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _score(g: dict) -> float:
    # A generation without a score sorts last instead of raising an error.
    return g["metrics"].get("combined_score", float("-inf"))


def _valid(g: dict) -> bool:
    # Evaluators that do not report "valid" are treated as valid.
    return bool(g["metrics"].get("valid", 1.0))


def _fully_scored(g: dict) -> bool:
    # A child stopped after cascade stage 1 has a score from a small subset only. It can still be an
    # explore parent, but it never becomes best_program.py and is never an exploit parent.
    return g["metrics"].get("cascade_stage") != "quick"


def _budget(workspace: Path) -> dict:
    """The budget section of the workspace's task_spec.json, or {} when there is none."""
    path = workspace / "task_spec.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("budget", {})
    except (OSError, json.JSONDecodeError):
        return {}


def _since_improvement(archive: dict) -> int:
    """Children evaluated after the current best one: the length of the plateau. Children stopped at
    cascade stage 1 or rejected count too: each is an attempt that did not improve the best."""
    gens = archive["generations"]
    best_idx = next((i for i, g in enumerate(gens) if g["id"] == archive.get("best_id")), 0)
    return len(gens) - best_idx - 1


def _progress(workspace: Path, archive: dict) -> dict:
    """Where the run stands against task_spec.json's budget, and whether to stop."""
    budget = _budget(workspace)
    children = len(archive["generations"]) - 1
    plateau = _since_improvement(archive)
    result = {"children_evaluated": children, "generations_since_improvement": plateau}
    if budget:
        result["budget"] = budget
        limit, patience = budget.get("max_generations"), budget.get("plateau_generations")
        if isinstance(limit, int) and children >= limit:
            result["stop_suggested"] = f"budget reached: {children} of {limit} children evaluated"
        elif isinstance(patience, int) and plateau >= patience:
            result["stop_suggested"] = (f"plateau: no improvement in the last {plateau} children "
                                        f"(plateau_generations = {patience}); verify with status --held-out")
    return result


# What each child should try. Same list as prompt.template_variations.directive in config.yaml.
DIRECTIVES = [
    "Make one focused change aimed at the weakest case named in the evaluator feedback.",
    "Try a different algorithmic idea instead of tuning the current one.",
    "Simplify: make the code shorter or clearer without lowering the score.",
    "Tune constants, thresholds and orderings only; keep the structure.",
    "Combine the strongest idea from the evolution history with the current program.",
    "Fix the edge cases the evaluator feedback mentions, such as empty or extreme inputs.",
]


def _directive_stats(archive: dict) -> dict:
    """For each directive: children that followed it, and how many beat their parent's score."""
    gens = archive["generations"]
    by_id = {g["id"]: g for g in gens}
    stats: dict[str, dict] = {}
    for g in gens:
        if not g.get("directive"):
            continue
        s = stats.setdefault(g["directive"], {"tried": 0, "beat_parent": 0})
        s["tried"] += 1
        parent = by_id.get(g["parent_id"])
        if parent and _valid(g) and _fully_scored(g) and _score(g) > _score(parent):
            s["beat_parent"] += 1
    return stats


# A valid child this many times faster than the baseline is flagged for a human look: a big jump in
# speed is more often cached or precomputed answers than a better algorithm. A flag never changes a score.
FAST_FLAG_RATIO = 0.1


def _flags(archive: dict, metrics: dict) -> list[str]:
    """Warnings about a newly scored child that the score alone would hide."""
    flags = []
    base = archive["generations"][0]["metrics"] if archive["generations"] else {}
    child_ms, base_ms = metrics.get("runtime_ms"), base.get("runtime_ms")
    if (metrics.get("valid", 1.0) and isinstance(child_ms, (int, float)) and isinstance(base_ms, (int, float))
            and base_ms > 0 and child_ms < FAST_FLAG_RATIO * base_ms):
        flags.append(f"suspiciously fast: {child_ms} ms vs baseline {base_ms} ms "
                     f"({base_ms / max(child_ms, 1e-9):.0f}x). Check for cached or precomputed answers "
                     f"before trusting this score.")
    return flags


def _entry(workspace: Path, gen_id: str, parent_id, path: Path, rationale: str, metrics: dict) -> dict:
    """One archive record. parent_id links generations into a family tree."""
    return {
        "id": gen_id,
        "parent_id": parent_id,
        "path": path.relative_to(workspace).as_posix(),   # relative, so the workspace can be moved
        "rationale": rationale,
        "metrics": metrics,
        "code_length": len(path.read_text(encoding="utf-8")),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def _update_best(workspace: Path, archive: dict, track: str = "") -> None:
    """Points best_id at the top valid, fully scored generation and copies it to best_program.py."""
    _, best_path, _ = _track_paths(workspace, track)
    valid = [g for g in archive["generations"] if _valid(g) and _fully_scored(g)]
    if valid:
        # Ties on score go to the earlier (usually simpler) program.
        # max() keeps the first maximum it sees, and generations are stored in order.
        best = max(valid, key=_score)
        archive["best_id"] = best["id"]
        shutil.copyfile(workspace / best["path"], best_path)


def cmd_init(workspace: Path, track: str = "") -> None:
    """Starts a fresh archive with initial_program.py as gen_000. Overwrites any old archive."""
    _, _, candidates = _track_paths(workspace, track)
    candidates.mkdir(parents=True, exist_ok=True)
    gen0 = candidates / "gen_000.py"
    shutil.copyfile(workspace / "initial_program.py", gen0)
    metrics = load_evaluator(workspace).evaluate(str(gen0))
    archive = {"generations": [_entry(workspace, "gen_000", None, gen0, "Initial baseline program", metrics)]}
    _update_best(workspace, archive, track=track)
    save_archive(workspace, archive, track=track)
    print(json.dumps(archive["generations"][0], indent=2, ensure_ascii=False))


def cmd_sample(workspace: Path, k: int, seed: int | None, track: str = "") -> None:
    """Exploit (top-k by score) + explore (random valid picks from other complexity buckets)."""
    gens = [g for g in load_archive(workspace, track=track)["generations"] if _valid(g)]
    if not gens:
        raise SystemExit("archive is empty or has no valid candidates; run init first")

    # Exploit: the k best fully scored programs. Mutating these refines what already works.
    top = sorted([g for g in gens if _fully_scored(g)], key=_score, reverse=True)[:k]
    rest = [g for g in gens if g not in top]

    # Explore: up to 2 programs from different size buckets. Mutating only the top
    # programs makes the population converge on one idea; these keep other ideas alive.
    # This is a lightweight stand-in for OpenEvolve's MAP-Elites grid.
    rng = random.Random(seed)
    explore = []
    if rest:
        by_bucket: dict[int, list] = {}
        for g in rest:
            # Bucket by code length in steps of 500 characters (0-499, 500-999, ...).
            by_bucket.setdefault(g["code_length"] // 500, []).append(g)
        for bucket in rng.sample(sorted(by_bucket), min(2, len(by_bucket))):
            explore.append(rng.choice(by_bucket[bucket]))

    # Each suggested parent comes with a directive drawn at random: what its child should try.
    fmt = lambda g, role: {"role": role, "id": g["id"], "score": _score(g), "path": g["path"],
                           "rationale": g["rationale"], "metrics": g["metrics"],
                           "directive": rng.choice(DIRECTIVES)}
    print(json.dumps([fmt(g, "exploit") for g in top] + [fmt(g, "explore") for g in explore],
                     indent=2, ensure_ascii=False))


def cmd_evaluate(workspace: Path, candidate: Path, parent_id: str, rationale: str, directive: str = "",
                 track: str = "") -> None:
    """Scores one candidate, stores it as the next generation and reports the change vs its parent."""
    archive = load_archive(workspace, track=track)
    if not archive["generations"]:
        raise SystemExit("run init first")
    # task_spec.json's budget is a hard limit: stop before spending more than the user agreed to.
    limit = _budget(workspace).get("max_generations")
    if isinstance(limit, int) and len(archive["generations"]) - 1 >= limit:
        raise SystemExit(f"budget reached: {limit} children already evaluated (task_spec.json budget.max_generations). "
                         f"Run status --held-out and report, or raise the budget with the user's consent.")
    # Generation ids are sequential: gen_000, gen_001, ...
    _, _, candidates_dir = _track_paths(workspace, track)
    gen_id = f"gen_{len(archive['generations']):03d}"
    stored = candidates_dir / f"{gen_id}.py"
    stored.parent.mkdir(parents=True, exist_ok=True)
    # Copy first, then evaluate the copy. Later edits to the original file
    # cannot change what was scored.
    if candidate.resolve() != stored.resolve():
        shutil.copyfile(candidate, stored)
    metrics, cascade = _score_candidate(load_evaluator(workspace), archive, stored)
    entry = _entry(workspace, gen_id, parent_id, stored, rationale, metrics)
    if directive:
        entry["directive"] = directive
    if cascade:
        entry["cascade"] = cascade
    flags = _flags(archive, metrics) if _fully_scored(entry) else []
    if flags:
        entry["flags"] = flags
    archive["generations"].append(entry)
    parent = next((g for g in archive["generations"] if g["id"] == parent_id), None)
    _update_best(workspace, archive, track=track)
    save_archive(workspace, archive, track=track)
    # Positive delta: the mutation helped. Negative: it hurt. None: unknown parent id.
    delta = None if parent is None else round(_score(entry) - _score(parent), 6)
    result = {"evaluated": entry, "delta_vs_parent": delta, "best_id": archive.get("best_id"),
              "progress": _progress(workspace, archive)}
    if not _fully_scored(entry):
        result["delta_note"] = "delta compares a stage-1 subset score with the parent's full score"
    print(json.dumps(result, indent=2, ensure_ascii=False))


def _score_candidate(evaluator, archive: dict, path: Path) -> tuple[dict, str | None]:
    """Cascade: score a cheap subset first (evaluate_stage1) and run the full evaluation only if the
    child is valid and its stage-1 score is at least CASCADE_RATIO x the best full score. Evaluators
    without evaluate_stage1, or with CASCADE = False, are always fully evaluated."""
    best = next((g for g in archive["generations"] if g["id"] == archive.get("best_id")), None)
    if not (getattr(evaluator, "CASCADE", False) and hasattr(evaluator, "evaluate_stage1") and best):
        return evaluator.evaluate(str(path)), None
    quick = evaluator.evaluate_stage1(str(path))
    if not quick.get("valid", 1.0):
        return quick, "rejected in cascade stage 1"
    ratio = getattr(evaluator, "CASCADE_RATIO", 0.9)
    gate = round(ratio * _score(best), 6)
    q = quick.get("combined_score", float("-inf"))
    if q < gate:
        return quick, (f"stopped after cascade stage 1: subset score {q} < {ratio} x best {_score(best)} = {gate}; "
                       f"full evaluation skipped")
    return evaluator.evaluate(str(path)), f"passed cascade stage 1 ({q} >= {gate}); fully evaluated"


def cmd_status(workspace: Path, held_out: bool = False, track: str = "") -> None:
    """Prints the best generation and a one-line history of every generation."""
    archive = load_archive(workspace, track=track)
    if not archive["generations"]:
        # No archive yet: still useful to see how the baseline scores.
        metrics = load_evaluator(workspace).evaluate(str(workspace / "initial_program.py"))
        print(json.dumps({"status": "uninitialized", "baseline_metrics": metrics}, indent=2))
        return
    best = next((g for g in archive["generations"] if g["id"] == archive.get("best_id")), None)
    table = [{"id": g["id"], "parent": g["parent_id"], "score": _score(g), "rationale": g["rationale"],
              **({"stage1_only": True} if not _fully_scored(g) else {}),
              **({"flags": g["flags"]} if g.get("flags") else {})}
             for g in archive["generations"]]
    result: dict = {"total_generations": len(table), "best_candidate": best, "history": table,
                    "progress": _progress(workspace, archive)}
    if track:
        result["track"] = track
    stats = _directive_stats(archive)
    if stats:
        result["directive_stats"] = stats
    if held_out and best is not None:
        evaluator = load_evaluator(workspace)
        try:
            result["held_out_metrics"] = evaluator.evaluate(str(workspace / best["path"]), held_out=True)
        except TypeError:
            result["held_out_metrics"] = {"error": "evaluator.evaluate() does not accept held_out=True"}
    print(json.dumps(result, indent=2, ensure_ascii=False))


def main() -> None:
    # Windows consoles default to a legacy code page; force UTF-8 so non-ASCII rationales print.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Local AlphaEvolve runner")
    p.add_argument("action", choices=["init", "sample", "evaluate", "status"])
    p.add_argument("--workspace", default=".", help="path to the evolve workspace")
    p.add_argument("--track", default="", help="optional track name for isolated archive/best/candidates")
    p.add_argument("--candidate", help="candidate .py file (evaluate)")
    p.add_argument("--parent-id", default="gen_000", help="parent generation id (evaluate)")
    p.add_argument("--rationale", default="", help="what the mutation changed and why (evaluate)")
    p.add_argument("--directive", default="", help="the directive sample gave for this child (evaluate)")
    p.add_argument("-k", type=int, default=3, help="number of top parents (sample)")
    p.add_argument("--seed", type=int, default=None, help="seed for explore picks (sample)")
    p.add_argument("--held-out", action="store_true", help="also score best_program.py on held-out data (status)")
    a = p.parse_args()

    ws = Path(a.workspace).resolve()
    if a.action == "init":
        cmd_init(ws, track=a.track)
    elif a.action == "sample":
        cmd_sample(ws, a.k, a.seed, track=a.track)
    elif a.action == "evaluate":
        if not a.candidate:
            raise SystemExit("--candidate is required for evaluate")
        cmd_evaluate(ws, Path(a.candidate), a.parent_id, a.rationale, a.directive, track=a.track)
    else:
        cmd_status(ws, held_out=a.held_out, track=a.track)


if __name__ == "__main__":
    main()
