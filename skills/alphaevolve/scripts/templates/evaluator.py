"""Automated evaluator for AlphaEvolve / OpenEvolve candidates (0/1 knapsack example).

Design rules (keep these when you adapt the evaluator to a new problem):

1. Correctness is judged against a trusted reference (`reference_solve`, an exact DP),
   on many seeded random instances plus edge cases. A handful of hard-coded cases
   lets evolution memorise answers instead of improving the algorithm.
2. The candidate runs in a separate Python process with a hard timeout, so an
   infinite loop or crash in one candidate cannot stall the whole run.
3. `combined_score` depends only on solution quality, so it is deterministic and
   reproducible. Runtime is measured separately (median of repeats, import time
   excluded) and reported as a feature for MAP-Elites, not mixed into the score.
4. Validation -> Verification -> Evaluation are separate stages. `validate` checks the shape
   of the output (types, NaN/inf), `verify` checks the problem's rules (indices, capacity), and
   only an output that passes both reaches `score`. Keeping checks out of the scoring code means
   a change to the score cannot quietly loosen a rule.
5. Next to the score, `insights` says where the candidate is weakest (per-slice aggregates).
   A bare number tells evolution that a program is worse; insights tell it where.
   In BLIND_MODE they hold aggregate numbers only, and slices too small to be anonymous are hidden.
6. Partial credit beats nothing (VERIFY_MODE = "partial"): an answer that breaks a rule scores 0 on
   its instance instead of sinking the whole candidate, so evolution can see it is getting closer.
7. Assume the candidate will cheat if cheating scores. Guards against cheats seen in practice:
   only the EVOLVE-BLOCK may change (CHECK_OUTSIDE_BLOCK); no introspection, file or process access
   (BLOCK_INTROSPECTION: sys._getframe, getattr, open, os...); the same input must give the same
   answer, within one run and in a second fresh run (CHECK_DETERMINISM). Never let candidates read
   this file or the data it scores against.

8. Spend the full evaluation on promising candidates only (cascade). evaluate_stage1 scores a small
   subset; evolve_local.py and OpenEvolve run the full evaluation (evaluate_stage2 = evaluate) only
   if stage 1 clears a threshold. Stage-1 scores are never compared with full scores for "best".

Flow of one evaluation:
    static checks (code size, EVOLVE-BLOCK, imports, introspection) -> make_instances()
    -> run candidate in child process (_RUNNER) -> validate() -> second run (determinism)
    -> verify() -> score() -> metrics with insights.
A rejected candidate's metrics name the stage that rejected it:
static, run, validation, determinism or verification.
"""

import ast
import json
import math
import os
import random
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

# Knobs to tune when you adapt this file. Changing SEED or N_INSTANCES changes every
# score, so do not change them in the middle of a run or old scores stop being comparable.
SEED = 12345          # fixed so every candidate sees the same evolution instances
HELD_OUT_SEED = 67890 # untouched seed for final held-out check (--held-out)
N_INSTANCES = 40      # random instances (plus edge cases below)
REPEATS = 3           # timing repeats per instance; the median is used
TIMEOUT_S = 20        # wall-clock limit for one candidate, all instances together
MAX_CODE_CHARS = 8000 # guards against embedding a lookup table of per-item answers
BLIND_MODE = True     # private-data leak guard (default ON): strips exception messages,
                      # candidate stderr/prints, and raw item values from error reports so that
                      # no corpus text or participant data can leak into the agent context.
                      # It closes one leak path only; it is not GDPR compliance by itself.
FAILURE_SCORE = 0.0   # combined_score of a rejected candidate. It must be at or below the lowest
                      # valid score, or crashing pays better than answering. Valid scores here are in
                      # [0, 1]; task_spec.json sets -1.0 so a crash can never tie with a real answer.
FORBIDDEN_IMPORTS = []  # top-level modules a candidate may not import, e.g. ["numpy", "sklearn"].
                        # Checked on the syntax tree, not by text search. When the list is not empty,
                        # dynamic imports (__import__, importlib, exec, eval) are rejected too, because
                        # they hide the module name. This is a static check, not a sandbox.
EMIT_INSIGHTS = True  # add per-slice scores (slice_*) and a few `insights` lines to the metrics
SLICE_MIN_COUNT = 3   # in BLIND_MODE, a slice with fewer instances is hidden, so that an
                      # aggregate cannot stand for one item or one participant
VERIFY_MODE = "partial"  # "partial": an answer that breaks a rule scores 0 on its instance and the rest
                         # still count, so a nearly-right program gets a gradient instead of nothing.
                         # A broken answer never beats a valid one (valid answers score >= 0).
                         # "strict": one broken answer rejects the whole candidate.
# Reward-hacking guards. Each one closes a cheat that evolution has been seen to find.
CHECK_OUTSIDE_BLOCK = True  # code outside EVOLVE-BLOCK must match initial_program.py next to this file,
                            # so a candidate cannot rewrite the harness around solve()
BLOCK_INTROSPECTION = True  # reject modules and names that can reach the evaluator or the file system:
                            # sys, os, inspect, getattr, open, frame and __dict__-style attributes...
                            # Turn off only if your task really needs them. Static check, not a sandbox.
CHECK_DETERMINISM = True    # run the candidate a second time in a fresh process (other hash seed) and
                            # reject it if any answer differs; repeats inside one run are compared too
# Cascade: score a cheap subset first and run the full evaluation only for promising candidates.
CASCADE = True        # evolve_local.py uses evaluate_stage1 first; False always runs the full evaluation
CASCADE_QUICK_N = 8   # random instances in stage 1 (plus the edge cases), out of N_INSTANCES
CASCADE_RATIO = 0.9   # evolve_local.py: full evaluation only if the stage-1 score >= this x the best score.
                      # OpenEvolve (Mode B) uses its own absolute cascade_thresholds in config.yaml instead.
# Optional AST parsimony / MDL guards for compact symbolic-rule and formula discovery (all off by
# default, so the 0/1 knapsack baseline is unchanged). Turn them on when evolving closed-form rules
# on small datasets where lookup tables or deep if/elif trees overfit.
MAX_MATH_OPS = None           # hard cap on AST math/comparison/call ops in EVOLVE-BLOCK (None = off)
MAX_BRANCH_COUNT = None       # hard cap on conditional branches (If, IfExp, Match); 0 = branch-free, None = off
BLOCK_LITERAL_TABLES = False  # reject dict/set literals (>= 2 items) or constant lists/tuples (>= 12 literals)
FREE_MATH_OPS = 25            # ops allowed before the linear MDL parsimony penalty starts
PARSIMONY_GAMMA = 0.0         # per-op penalty subtracted from combined_score above FREE_MATH_OPS (0.0 = off)

# What BLOCK_INTROSPECTION rejects. Edit the lists, not the check, when you adapt the evaluator.
BANNED_MODULES = ["os", "sys", "inspect", "shutil", "subprocess", "ctypes", "gc", "importlib",
                  "builtins", "socket", "pathlib", "io", "pickle", "marshal", "threading",
                  "multiprocessing", "signal", "atexit", "tempfile", "glob"]
BANNED_NAMES = ["eval", "exec", "compile", "__import__", "getattr", "setattr", "delattr", "globals",
                "locals", "vars", "open", "breakpoint", "input", "__builtins__", "memoryview"]
BANNED_ATTRS = ["__dict__", "__globals__", "__code__", "__closure__", "__builtins__", "__subclasses__",
                "__bases__", "__mro__", "__class__", "__getattribute__", "__import__", "__loader__",
                "__spec__", "_getframe", "f_back", "f_globals", "f_locals", "f_builtins", "gi_frame",
                "cr_frame", "tb_frame", "func_globals"]
BLOCK_START, BLOCK_END = "# EVOLVE-BLOCK-START", "# EVOLVE-BLOCK-END"

# Runs inside the child process: imports the candidate, solves every case, times solve() only.
# It is a string because it is passed to `python -c`. The parent sends the test cases on
# stdin as JSON and reads the answers back from stdout as JSON.
# The answers are sent back as returned, not converted: validate() in the parent judges them,
# so a wrong type is reported as such instead of being silently cast (int(1.7) == 1).
# Tip for corpus / CSV / TSV tasks: instead of piping a large dataset through stdin,
# load the dataset file read-only inside _RUNNER (or pass its path via sys.argv).
_RUNNER = r"""
import contextlib, importlib.util, json, pathlib, statistics, sys, time, traceback
path, repeats, blind = sys.argv[1], int(sys.argv[2]), sys.argv[3] == "1"
cases = json.load(sys.stdin)
# Keep a handle on the real stdout before redirecting, so only our JSON goes there.
real_stdout = sys.stdout

def plain(x):
    # JSON-safe copy of a result. Unknown objects become a type tag, so the parent can say
    # "solve() returned set" instead of the runner crashing inside json.dump.
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    if x is None or isinstance(x, (bool, int, float, str)):
        return x
    if type(x).__module__ == "numpy" and hasattr(x, "item"):   # numpy scalars -> Python numbers
        return plain(x.item())
    return {"__type__": type(x).__name__}

answers, total, differs = [], 0.0, None
try:
    with contextlib.redirect_stdout(sys.stderr):   # candidate prints must not corrupt the result
        # Import the candidate file as a module. Import time is not part of the timing below.
        spec = importlib.util.spec_from_file_location("candidate", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for idx, (items, cap) in enumerate(cases):
            items = [tuple(x) for x in items]       # JSON turns tuples into lists; restore them
            times = []
            for rep in range(repeats):
                t = time.perf_counter()
                res = mod.solve(list(items), cap)   # fresh copy: candidates may mutate input
                times.append(time.perf_counter() - t)
                # Every repeat must give the same answer: a program that answers differently on the
                # same input uses hidden state (unseeded randomness, the clock, globals it mutates).
                # Compared as JSON text, so NaN equals NaN here; validate() rejects NaN later.
                key = json.dumps(plain(res))
                if rep == 0:
                    first, first_key = plain(res), key
                elif key != first_key:
                    differs = idx
            if differs is not None:
                break
            answers.append(first)
            # Median is robust to one slow repeat (GC pause, OS scheduling).
            total += statistics.median(times)
    if differs is not None:
        json.dump({"ok": False, "nondeterministic": True,
                   "error": f"answers differ between repeats on instance #{differs}"}, real_stdout)
    else:
        json.dump({"ok": True, "answers": answers, "solve_ms": total * 1000.0}, real_stdout)
except BaseException as exc:
    # In BLIND_MODE, never include str(exc) or raw stderr: exceptions like KeyError('secret_word')
    # or ValueError(f"bad token {row}") would leak private corpus text to the cloud agent.
    frames = [f"{pathlib.Path(f.filename).name}:{f.lineno} in {f.name}"
              for f in traceback.extract_tb(exc.__traceback__)]
    loc = " -> ".join(frames[-3:]) if frames else "unknown location"
    err = f"{type(exc).__name__} at {loc}" if blind else f"{type(exc).__name__}: {exc} ({loc})"
    json.dump({"ok": False, "error": err}, real_stdout)
"""


def make_instances(seed: int = SEED, n: int = N_INSTANCES) -> list[tuple[list[tuple[int, int]], int]]:
    """Builds the test set: n seeded random instances followed by fixed edge cases."""
    # A private Random object, so the global random state cannot change the instances.
    rng = random.Random(seed)
    cases = []
    for _ in range(n):
        k = rng.randint(5, 40)                                   # number of items
        items = [(rng.randint(1, 100), rng.randint(1, 50)) for _ in range(k)]  # (value, weight)
        # Capacity up to half the total weight, so the problem is never trivial
        # (taking everything would never fit) but still has room to choose.
        capacity = rng.randint(10, max(10, sum(w for _, w in items) // 2))
        cases.append((items, capacity))
    # Edge cases catch candidates that only work on "normal" inputs.
    cases += [
        ([], 10),                    # no items
        ([(5, 20)], 10),             # nothing fits
        ([(5, 0), (3, 4)], 4),       # zero-weight item
        ([(7, 3)], 0),               # zero capacity
        ([(10, 5), (10, 5)], 5),     # ties
    ]
    return cases


def reference_solve(items: list[tuple[int, int]], capacity: int) -> int:
    """Exact optimum value by dynamic programming, O(n * capacity)."""
    # best[c] = highest value reachable with total weight at most c, using the items seen so far.
    best = [0] * (capacity + 1)
    for value, weight in items:
        # Walk c downwards so each item is used at most once (the 0/1 rule).
        # Walking upwards would let the same item be added again (unbounded knapsack).
        for c in range(capacity, weight - 1, -1):
            best[c] = max(best[c], best[c - weight] + value)
    return best[capacity]


def case_slices(items: list[tuple[int, int]], capacity: int) -> dict[str, str]:
    """Labels that break the score down, one per dimension. Replace them for your problem:
    region, category, input size, data source... Each label must be computable from the case alone.

    size:     tiny (< 5 items), small (5-14), medium (15-29), large (30+)
    capacity: capacity as a share of the total weight; tight (< 25%), medium (25-50%), loose (>= 50%)
    """
    n = len(items)
    size = "tiny" if n < 5 else "small" if n < 15 else "medium" if n < 30 else "large"
    total = sum(w for _, w in items)
    share = capacity / total if total else 1.0
    room = "tight" if share < 0.25 else "medium" if share < 0.5 else "loose"
    return {"size": size, "capacity": room}


def _fail(error: str, stage: str) -> dict[str, Any]:
    """Metrics for a rejected candidate. valid=0 keeps it out of best_program.py, and
    FAILURE_SCORE keeps it at the bottom for tools that only read combined_score (OpenEvolve).
    `stage` says which check rejected it: static, run, validation, determinism or verification."""
    metrics = {"combined_score": FAILURE_SCORE, "valid": 0.0, "stage": stage, "error": error}
    if EMIT_INSIGHTS:
        metrics["insights"] = [_insight(f"{stage} failure", error)]
    return metrics


def _outside_block(code: str) -> str | None:
    """The code outside EVOLVE-BLOCK, or None if the markers are missing, repeated or out of order.
    Line endings, trailing spaces and blank lines are ignored: they are formatting, not a change."""
    lines = [line.rstrip() for line in code.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    starts = [i for i, line in enumerate(lines) if line.strip() == BLOCK_START]
    ends = [i for i, line in enumerate(lines) if line.strip() == BLOCK_END]
    if len(starts) != 1 or len(ends) != 1 or starts[0] > ends[0]:
        return None
    return "\n".join(line for line in lines[:starts[0] + 1] + lines[ends[0]:] if line)


def _harness_violation(code: str) -> str | None:
    """CHECK_OUTSIDE_BLOCK: only the EVOLVE-BLOCK may change. The reference is initial_program.py
    next to this evaluator; without one (or without markers in it) the check is skipped."""
    if not CHECK_OUTSIDE_BLOCK:
        return None
    reference = Path(__file__).resolve().with_name("initial_program.py")
    if not reference.exists():
        return None
    expected = _outside_block(reference.read_text(encoding="utf-8"))
    if expected is None:
        return None
    actual = _outside_block(code)
    if actual is None:
        return f"EVOLVE-BLOCK markers missing, repeated or out of order (need one {BLOCK_START} and one {BLOCK_END})"
    if actual != expected:
        return ("code outside the EVOLVE-BLOCK was changed; only the block may evolve. "
                "Put new imports and helper functions inside the block")
    return None


def _static_violation(code: str) -> str | None:
    """Returns why the code breaks FORBIDDEN_IMPORTS or BLOCK_INTROSPECTION, or None.
    Reads the syntax tree, so "sk" + "learn" tricks are caught as the dynamic call they need.
    It is a static check, not a sandbox: run untrusted code where those modules are missing too."""
    if not FORBIDDEN_IMPORTS and not BLOCK_INTROSPECTION:
        return None
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"syntax error at line {exc.lineno}"
    banned = set(FORBIDDEN_IMPORTS)
    if FORBIDDEN_IMPORTS or BLOCK_INTROSPECTION:
        # importlib and builtins can load any module by a computed name, so they hide what is imported.
        banned |= {"importlib", "builtins"}
    if BLOCK_INTROSPECTION:
        banned |= set(BANNED_MODULES)
    names = {"__import__", "exec", "eval", "compile"} | (set(BANNED_NAMES) if BLOCK_INTROSPECTION else set())
    attrs = {"import_module"} | (set(BANNED_ATTRS) if BLOCK_INTROSPECTION else set())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            modules = []
        for module in modules:
            if module.split(".")[0] in banned:
                return f"forbidden import '{module.split('.')[0]}' at line {node.lineno}"
        # Any use of a banned name counts, not only a call: `f = getattr` is enough to reach it later.
        if isinstance(node, ast.Name) and node.id in names:
            return f"'{node.id}' at line {node.lineno} is not allowed (it can reach the evaluator or hide an import)"
        if isinstance(node, ast.Attribute) and node.attr in attrs:
            return f"attribute '.{node.attr}' at line {node.lineno} is not allowed (introspection)"
    return None


def _evolve_block_line_range(code: str) -> tuple[int, int]:
    """1-based inclusive line range of the EVOLVE-BLOCK, or the full file when markers are absent."""
    lines = code.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    starts = [i + 1 for i, line in enumerate(lines) if line.strip() == BLOCK_START]
    ends = [i + 1 for i, line in enumerate(lines) if line.strip() == BLOCK_END]
    if len(starts) == 1 and len(ends) == 1 and starts[0] < ends[0]:
        return starts[0], ends[0]
    return 1, len(lines)


def _is_constant_expr(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) or (
        isinstance(node, ast.UnaryOp) and isinstance(node.operand, ast.Constant)
    )


def _ast_complexity(code: str) -> tuple[int, int, str | None]:
    """Counts AST math/comparison/call ops and conditional branches inside the EVOLVE-BLOCK,
    and checks optional parsimony / lookup-table guards (MAX_MATH_OPS, MAX_BRANCH_COUNT,
    BLOCK_LITERAL_TABLES)."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return 0, 0, f"syntax error at line {exc.lineno}"
    lo, hi = _evolve_block_line_range(code)
    branch_types: tuple[type, ...] = (ast.If, ast.IfExp)
    if hasattr(ast, "Match"):
        branch_types = (*branch_types, ast.Match)
    math_ops, branch_count = 0, 0
    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", 0)
        if not (lo <= lineno <= hi):
            continue
        if isinstance(node, (ast.BinOp, ast.UnaryOp, ast.Compare, ast.BoolOp, ast.Call)):
            math_ops += 1
        if isinstance(node, branch_types):
            branch_count += 1
        if BLOCK_LITERAL_TABLES:
            if isinstance(node, ast.Dict) and len(node.keys) >= 2:
                return math_ops, branch_count, (
                    f"literal dict table ({len(node.keys)} entries) at line {lineno} is not allowed "
                    f"(BLOCK_LITERAL_TABLES)"
                )
            if isinstance(node, ast.Set) and len(node.elts) >= 2:
                return math_ops, branch_count, (
                    f"literal set table ({len(node.elts)} items) at line {lineno} is not allowed "
                    f"(BLOCK_LITERAL_TABLES)"
                )
            if isinstance(node, (ast.List, ast.Tuple)) and len(node.elts) >= 12 and all(
                _is_constant_expr(el) for el in node.elts
            ):
                return math_ops, branch_count, (
                    f"large constant table ({len(node.elts)} literals) at line {lineno} is not allowed "
                    f"(BLOCK_LITERAL_TABLES)"
                )
    if MAX_BRANCH_COUNT is not None and branch_count > MAX_BRANCH_COUNT:
        return math_ops, branch_count, (
            f"too many conditional branches ({branch_count} > {MAX_BRANCH_COUNT}): keep rules compact"
        )
    if MAX_MATH_OPS is not None and math_ops > MAX_MATH_OPS:
        return math_ops, branch_count, (
            f"too many AST ops ({math_ops} > {MAX_MATH_OPS}): keep formulas compact"
        )
    return math_ops, branch_count, None


def _type_name(x: Any) -> str:
    """Type of a value sent back by the runner (unknown objects arrive as a type tag)."""
    if isinstance(x, dict) and "__type__" in x:
        return x["__type__"]
    return type(x).__name__


def validate(cases: list, out: dict) -> str | None:
    """Stage 1, validation: is the output well-formed? Shape, types and finite numbers only;
    the problem's rules are verify()'s job. Messages name types and instance numbers, never values,
    so they are safe in BLIND_MODE."""
    answers = out.get("answers")
    if not isinstance(answers, list) or len(answers) != len(cases):
        got = len(answers) if isinstance(answers, list) else _type_name(answers)
        return f"expected {len(cases)} answers, got {got}"
    for idx, answer in enumerate(answers):
        if not isinstance(answer, list):
            return f"instance #{idx}: solve() returned {_type_name(answer)}, expected a list of int indices"
        for x in answer:
            if isinstance(x, float) and not math.isfinite(x):
                return f"instance #{idx}: NaN or inf in the answer"
            # bool is a subclass of int, so True would otherwise pass as index 1.
            if not isinstance(x, int) or isinstance(x, bool):
                return f"instance #{idx}: answer holds {_type_name(x)}, expected int indices"
    ms = out.get("solve_ms")
    if not isinstance(ms, (int, float)) or isinstance(ms, bool) or not math.isfinite(ms):
        return "runner reported no valid timing"
    return None


def verify(cases: list, answers: list[list[int]]) -> list[tuple[str, str] | None]:
    """Stage 2, verification: does each answer obey the problem's rules? Returns one entry per
    instance: None if it does, else (kind, message). evaluate() decides what a broken answer costs
    (VERIFY_MODE); in either mode it can never score above a valid answer."""
    problems: list[tuple[str, str] | None] = []
    for idx, ((items, capacity), chosen) in enumerate(zip(cases, answers)):
        # Each index must be in range and used at most once.
        if len(set(chosen)) != len(chosen) or any(i < 0 or i >= len(items) for i in chosen):
            problems.append(("invalid indices",
                             f"invalid indices (duplicate or out-of-range index on instance #{idx})" if BLIND_MODE
                             else f"invalid indices {chosen[:10]} for {len(items)} items on instance #{idx}"))
            continue
        weight = sum(items[i][1] for i in chosen)
        if weight > capacity:
            problems.append(("capacity exceeded",
                             f"constraint violated: capacity exceeded on instance #{idx}" if BLIND_MODE
                             else f"constraint violated: weight={weight} > capacity={capacity} on instance #{idx}"))
            continue
        problems.append(None)
    return problems


def score(cases: list, answers: list[list[int]], broken: list[bool] | None = None) -> tuple[list[float], list[bool]]:
    """Stage 3, evaluation: quality of each answer as value / optimum (1.0 = optimal).
    An answer marked broken by verify() scores 0 on its instance."""
    ratios, optimal = [], []
    for idx, ((items, capacity), chosen) in enumerate(zip(cases, answers)):
        if broken and broken[idx]:
            ratios.append(0.0)
            optimal.append(False)
            continue
        value = sum(items[i][0] for i in chosen)
        optimum = reference_solve(items, capacity)
        ratios.append(1.0 if optimum == 0 else value / optimum)   # optimum 0: any valid answer is optimal
        optimal.append(value == optimum)
    return ratios, optimal


def _insight(label: str, text: str) -> dict[str, str]:
    """One insight: a short label to group by, and one line of text. The same {label, text} shape
    as the Google Cloud AlphaEvolve service uses, so insights can be passed on unchanged."""
    return {"label": label, "text": text}


def slice_report(cases: list, ratios: list[float], optimal: list[bool]) -> tuple[dict[str, float], list[dict]]:
    """Per-slice mean quality as numeric metrics (slice_<dimension>_<label>), plus short
    {"label", "text"} insights: the weakest slices first. Aggregates only, never single items."""
    groups: dict[str, list[int]] = {}
    for idx, (items, capacity) in enumerate(cases):
        for dim, label in case_slices(items, capacity).items():
            groups.setdefault(f"{dim}={label}", []).append(idx)

    overall = sum(ratios) / len(ratios)
    metrics: dict[str, float] = {}
    rows, hidden = [], 0
    for key, idxs in sorted(groups.items()):
        if BLIND_MODE and len(idxs) < SLICE_MIN_COUNT:
            hidden += 1
            continue
        mean = sum(ratios[i] for i in idxs) / len(idxs)
        metrics["slice_" + re.sub(r"\W+", "_", key)] = round(mean, 6)
        rows.append((mean, key, len(idxs), sum(optimal[i] for i in idxs)))
    rows.sort()   # weakest first; ties broken by name, so the order is deterministic

    insights = []
    below = [r for r in rows if r[0] < overall - 1e-9]
    for n, (mean, key, count, n_opt) in enumerate(below[:3]):
        insights.append(_insight("weakest slice" if n == 0 else "weak slice",
                                 f"{key}: quality {mean:.4f} vs {overall:.4f} overall, {n_opt}/{count} optimal"))
    if rows and not below:
        insights.append(_insight("balanced", f"no slice is below the overall quality {overall:.4f}"))
    missed = sum(not o for o in optimal)
    if missed:
        gaps = [1.0 - r for r, o in zip(ratios, optimal) if not o]
        insights.append(_insight("optimality gap", f"{missed}/{len(ratios)} instances below optimum, "
                                                   f"mean gap {sum(gaps) / len(gaps):.4f}"))
    if hidden:
        insights.append(_insight("privacy", f"{hidden} slice(s) with fewer than {SLICE_MIN_COUNT} instances "
                                            f"hidden (BLIND_MODE)"))
    return metrics, insights


def _for_caller(metrics: dict[str, Any]):
    """The metrics dict, or, when OpenEvolve is the caller, an EvaluationResult that also carries the
    insights as an artifact.

    OpenEvolve's prompt shows a parent's combined_score but not its other metrics, and it drops
    non-numeric metrics when it merges cascade stages. Artifacts are the one channel that reaches
    the next prompt ("Last Execution Output"), so without this the LLM never learns why a program
    failed or which slice is weakest. OpenEvolve is the caller when it is already imported in this
    process; evolve_local.py, the command line and tests get the plain dict."""
    if "openevolve.evaluation_result" not in sys.modules:
        return metrics
    from openevolve.evaluation_result import EvaluationResult
    lines = [f"[{i['label']}] {i['text']}" for i in metrics.get("insights", [])]
    return EvaluationResult(metrics=metrics, artifacts={"insights": "\n".join(lines)} if lines else {})


def evaluate(program_path: str, held_out: bool = False):
    """Evaluates a candidate program and returns metrics including combined_score (higher is better).
    Called by OpenEvolve, it returns an EvaluationResult instead (see _for_caller).

    Args:
        program_path: Path to the candidate .py file.
        held_out: If True, evaluates on HELD_OUT_SEED (unseen during evolution) to check generalisation.
    """
    return _for_caller(_evaluate(program_path, held_out=held_out, quick=False))


def evaluate_stage1(program_path: str):
    """Cascade stage 1: static checks plus the first CASCADE_QUICK_N instances and the edge cases,
    without the second determinism run. It costs a fraction of a full evaluation and filters out
    broken or weak candidates. OpenEvolve calls it by this name when cascade_evaluation is on and
    runs evaluate_stage2 only if combined_score >= cascade_thresholds[0]; evolve_local.py runs the
    full evaluation only if this score is at least CASCADE_RATIO x the best score so far."""
    return _for_caller(_evaluate(program_path, held_out=False, quick=True))


def evaluate_stage2(program_path: str):
    """Cascade stage 2: the full evaluation. Its metrics replace stage 1's."""
    return _for_caller(_evaluate(program_path, held_out=False, quick=False))


def _evaluate(program_path: str, held_out: bool, quick: bool) -> dict[str, Any]:
    """One evaluation: the full one, or the cheap cascade stage 1 (quick=True)."""
    code = Path(program_path).read_text(encoding="utf-8")
    metrics = _evaluate_code(program_path, code, held_out, quick)
    if not metrics.get("valid"):
        # OpenEvolve places every result, failures too, on the MAP-Elites grid by the
        # feature_dimensions in config.yaml, and drops a result that lacks one. A failure gets
        # its code length and the lowest runtime, so it never stretches the runtime scale.
        metrics.setdefault("complexity", len(code))
        metrics.setdefault("runtime_ms", 0.0)
    return metrics


def _evaluate_code(program_path: str, code: str, held_out: bool, quick: bool) -> dict[str, Any]:
    # Static checks: cheap, and they need no run.
    if len(code) > MAX_CODE_CHARS:
        return _fail(f"code too long ({len(code)} chars > {MAX_CODE_CHARS}): rules must stay general, "
                     f"not memorise items", "static")
    violation = _harness_violation(code) or _static_violation(code)
    if violation:
        return _fail(violation, "static")
    math_ops, branch_count, ast_err = _ast_complexity(code)
    if ast_err:
        return _fail(ast_err, "static")

    # The quick set is the first CASCADE_QUICK_N random instances of the same seed, plus the edge
    # cases: a subset of the full set, so the two stages never disagree about what a case is.
    cases = make_instances(seed=HELD_OUT_SEED if held_out else SEED, n=CASCADE_QUICK_N if quick else N_INSTANCES)

    # Run the candidate in its own process with a hard time limit.
    out = _run(program_path, cases, REPEATS, hash_seed="1")
    if "error" in out:
        return out
    # Stage 1: well-formed? Nothing about an answer is trusted before this passes.
    error = validate(cases, out)
    if error:
        return _fail(error, "validation")
    answers = out["answers"]

    # Determinism: a fresh process with another hash seed must give the same answers. This catches
    # unseeded randomness, set-order dependence and state kept between runs (files, caches).
    if CHECK_DETERMINISM and not quick:   # stage 1 stays cheap; repeats inside the run still must agree
        again = _run(program_path, cases, 1, hash_seed="2")
        if "error" in again:
            return _fail("second run failed: " + again["error"], "determinism")
        if json.dumps(again.get("answers")) != json.dumps(answers):
            return _fail("answers differ between two runs on the same input", "determinism")

    # Stage 2: rule-abiding? In strict mode one broken answer rejects the candidate; in partial mode
    # a broken answer scores 0 on its instance, so a nearly-right program still gets a gradient.
    problems = verify(cases, answers)
    broken = [p is not None for p in problems]
    if any(broken) and (VERIFY_MODE == "strict" or all(broken)):
        return _fail(next(p for p in problems if p)[1], "verification")

    # Stage 3: score. Only combined_score decides the best program.
    # runtime_ms and complexity are features for MAP-Elites (diversity), not part of the score.
    ratios, optimal = score(cases, answers, broken)
    quality = round(sum(ratios) / len(ratios), 6)
    parsimony_penalty = (
        round(PARSIMONY_GAMMA * max(0, math_ops - FREE_MATH_OPS), 6) if PARSIMONY_GAMMA > 0 else 0.0
    )
    combined = round(quality - parsimony_penalty, 6)
    metrics: dict[str, Any] = {
        "combined_score": combined,
        "valid": 1.0,
        "split": "held_out" if held_out else "evolve",
        "cascade_stage": "quick" if quick else "full",
        "optimality_ratio": quality,
        "optimal_fraction": round(sum(optimal) / len(cases), 4),
        "verification_pass_fraction": round(1 - sum(broken) / len(cases), 4),
        "runtime_ms": round(out["solve_ms"], 3),
        "complexity": len(code),   # code length in characters, a rough size measure
        "math_ops": math_ops,
        "branch_count": branch_count,
    }
    if parsimony_penalty > 0:
        metrics["parsimony_penalty"] = parsimony_penalty
    if EMIT_INSIGHTS:
        slice_metrics, insights = slice_report(cases, ratios, optimal)
        if parsimony_penalty > 0:
            insights.insert(0, _insight(
                "parsimony",
                f"MDL penalty -{parsimony_penalty:.4f} ({math_ops} ops > {FREE_MATH_OPS} free ops); "
                f"simplify the expression to recover score",
            ))
        if any(broken):
            kinds: dict[str, int] = {}
            for p in problems:
                if p:
                    kinds[p[0]] = kinds.get(p[0], 0) + 1
            detail = ", ".join(f"{k}: {n}" for k, n in sorted(kinds.items()))
            insights.insert(0, _insight("verification", f"{sum(broken)}/{len(cases)} answers broke a rule "
                                                        f"and scored 0 ({detail})"))
        if quick:
            insights.append(_insight("cascade", f"quick stage only: {len(cases)} of {N_INSTANCES + len(cases) - CASCADE_QUICK_N} "
                                                f"instances; not comparable with full scores"))
        metrics.update(slice_metrics)
        metrics["insights"] = insights
    return metrics


def _run(program_path: str, cases: list, repeats: int, hash_seed: str) -> dict[str, Any]:
    """Runs the candidate on every case in a child process. Returns the runner's output,
    or _fail() metrics (which contain "error") if it timed out, crashed or answered differently
    between repeats."""
    # Disable bytecode caching (-B / PYTHONDONTWRITEBYTECODE): if the same candidate path is
    # overwritten within one second with the same byte length, a stale .pyc would otherwise run.
    env = dict(os.environ, PYTHONHASHSEED=hash_seed, PYTHONDONTWRITEBYTECODE="1")
    try:
        proc = subprocess.run(
            [sys.executable, "-B", "-c", _RUNNER, str(program_path), str(repeats), "1" if BLIND_MODE else "0"],
            input=json.dumps(cases),
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return _fail(f"timeout: candidate took longer than {TIMEOUT_S}s", "run")
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        if BLIND_MODE:
            return _fail(f"candidate process exited with code {proc.returncode} (output redacted in BLIND_MODE)", "run")
        return _fail("invalid runner output: " + (proc.stderr or proc.stdout).strip()[-400:], "run")
    if out.get("nondeterministic"):
        return _fail(out.get("error", "answers differ between repeats"), "determinism")
    if not out.get("ok", True):
        return _fail("candidate crashed: " + out.get("error", "unknown error"), "run")
    out.pop("error", None)   # a successful run carries no "error" key; callers test for it
    return out


if __name__ == "__main__":
    # Manual check: python evaluator.py [some_candidate.py] [--held-out]
    args = [a for a in sys.argv[1:] if a != "--held-out"]
    use_held_out = "--held-out" in sys.argv[1:]
    target = args[0] if args else "initial_program.py"
    print(json.dumps(evaluate(target, held_out=use_held_out), indent=2))
