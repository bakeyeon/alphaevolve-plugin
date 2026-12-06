#!/usr/bin/env python3
"""Runs Mode B (OpenEvolve) in the background and tells the agent when something needs attention.

An agent cannot keep watching a run that takes hours, so the work is split:
  start   launch OpenEvolve in the background (--foreground: in this process, until it ends)
  watch   wait, then exit with one JSON report as soon as there is something to tell:
            question  OpenEvolve asks the agent for a mutation (--helper agent): answer it, watch again
            leap      a child beat the best score by at least --leap: check it before trusting it
            plateau   no improvement in the last N children: ask the user whether to bring in help
            failing   the last N iterations all failed before evaluation (e.g. a model too small to
                      follow the answer format): ask the user the same
            progress  --report-every seconds passed: give the user a one-line progress report
            done      the run ended (max iterations, early stopping, stopped, crashed)
  answer  reply to a question: --task ID --file reply.txt (in the prompt's answer format, like an LLM's
          reply: SEARCH/REPLACE blocks, or the whole evolve block when diff_based_evolution is false)
  status  where the run stands, without waiting
  stop    end the run; `start --resume` continues it from the latest checkpoint

Run `watch` with your agent's background-command feature (in Claude Code, run_in_background): the
agent is woken when it exits, reports to the user, and starts `watch` again.

Helpers. The user decides, usually when watch reports a plateau; never bring one in on your own:
  --helper none    the models in config.yaml only (by default the local model: free)
  --helper agent   --helper-share of the calls go to the agent session through OpenEvolve's manual
                   mode. No API bill, but each of those calls waits until the agent answers it.
  --helper claude  --helper-share of the calls go to the Claude API: billed, needs ANTHROPIC_API_KEY.
  For example, after a plateau:  python evolve_watch.py start --resume --helper agent --iterations 10

Files, all in openevolve_output/:
  run_config.yaml       config.yaml plus the helper and the evolution trace this script reads
  run.log               OpenEvolve's console output
  run_exit.json         written when the run ends: return code and reason
  watch_state.json      the current run and what watch has already reported
  evolution_trace.jsonl, evolution_trace_failures.jsonl   one line per child, per failed iteration
  leaps/                the code of every child reported as a leap
  manual_tasks_queue/   the agent's questions (<id>.json) and answers (<id>.answer.json)
Run it with the Python that has openevolve installed (it also needs PyYAML, which openevolve brings).
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

OUT = "openevolve_output"
LEAP = 0.05             # a new best this much above the old one (combined_score is in [0, 1]) is a leap
PLATEAU = 10            # children without improvement before a plateau report, if config.yaml has no patience
REPORT_EVERY = 900      # seconds between progress reports while nothing else happens
HELPER_SHARE = 0.25     # share of the LLM calls a helper takes
POLL_S = 2.0
CLAUDE = {"name": "claude-sonnet-5-5", "api_base": "https://api.anthropic.com/v1/",
          "api_key": "${ANTHROPIC_API_KEY}", "temperature": 1.0, "max_tokens": 16000, "timeout": 300}

NEXT = {
    "question": ("Read display_prompt in each task_file (the same prompt an LLM gets), write one reply with "
                 "that follows its directive in the prompt's answer format (SEARCH/REPLACE blocks, or the "
                 "whole evolve block in a code block), save it to a file and run "
                 "`answer --task ID --file reply.txt`. Write from the prompt only: never read evaluator.py's "
                 "data or the held-out split. Then run watch again. The run waits until you answer."),
    "leap": ("A big jump is more often a cheat than a better algorithm. Read the code in leaps/ and run "
             "`python evaluator.py <that file> --held-out`; tell the user what changed and whether it holds. "
             "Then run watch again."),
    "plateau": ("Tell the user the score has not improved, and ask: keep going as is, bring in help "
                "(`stop`, then `start --resume --helper agent`: no API cost, you write some mutations; or "
                "`--helper claude`: billed), or stop here. Do not decide for them. Run watch again meanwhile."),
    "failing": ("Iterations keep failing before evaluation (see failing.recent_errors): the model is not giving "
                "usable answers. Tell the user, and ask: keep going, use a larger local model (config.yaml, then "
                "`stop` and `start --resume`), or bring in help (`--helper agent`: no API cost; `--helper claude`: "
                "billed). Do not decide for them. Run watch again meanwhile."),
    "progress": "Give the user a one-line progress report, then run watch again.",
    "done": ("Report the result: openevolve_output/best/best_program.py. Check it with "
             "`python evaluator.py openevolve_output/best/best_program.py --held-out` before trusting it."),
}
# When the run has already ended, there is nothing to stop and no reason to watch again.
NEXT_AFTER_DONE = {
    "leap": ("A big jump is more often a cheat than a better algorithm. Read the code in leaps/ and run "
             "`python evaluator.py <that file> --held-out`; tell the user what changed and whether it holds."),
    "plateau": ("The run ended without improving. Ask the user: stop here, or continue with help "
                "(`start --resume --helper agent`: no API cost, you write some mutations; or "
                "`--helper claude`: billed). Do not decide for them."),
    "failing": ("Most iterations failed before evaluation (see failing.recent_errors): the model did not give "
                "usable answers. Tell the user, and ask: stop here, use a larger local model (config.yaml, then "
                "`start --resume`), or continue with help (`--helper agent`: no API cost; `--helper claude`: "
                "billed). Do not decide for them."),
}


# ------------------------------------------------------------------ small helpers

def _yaml():
    try:
        import yaml
    except ImportError:
        raise SystemExit("PyYAML is missing: run this with the Python environment that has openevolve installed")
    return yaml


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path: Path, data) -> None:
    """Writes through a temporary file, so a reader never sees half a file."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _print(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _latest_checkpoint(out: Path) -> Path | None:
    found = [(int(p.name.rsplit("_", 1)[1]), p) for p in (out / "checkpoints").glob("checkpoint_*")
             if p.is_dir() and p.name.rsplit("_", 1)[1].isdigit()]
    return max(found)[1] if found else None


def _score(metrics: dict) -> float | None:
    """A child's full score, or None when it failed or was scored on the cascade's stage-1 subset only."""
    if not isinstance(metrics, dict) or not metrics.get("valid", 1.0) or metrics.get("cascade_stage") == "quick":
        return None
    score = metrics.get("combined_score")
    return float(score) if isinstance(score, (int, float)) else None


# ------------------------------------------------------------------ start

def build_run_config(ws: Path, helper: str, share: float) -> dict:
    """config.yaml plus the helper model and the evolution trace that watch reads."""
    cfg = _yaml().safe_load((ws / "config.yaml").read_text(encoding="utf-8"))
    out = (ws / OUT).resolve()
    llm = cfg.setdefault("llm", {})
    models = [dict(m) for m in llm.get("models") or []]
    if not models:
        raise SystemExit("config.yaml has no llm.models")
    if helper != "none":
        if not 0 < share < 1:
            raise SystemExit("--helper-share must be between 0 and 1")
        claude = next((m for m in models if "anthropic.com" in str(m.get("api_base", ""))), None)
        if helper == "claude":
            if not os.environ.get("ANTHROPIC_API_KEY"):
                raise SystemExit("ANTHROPIC_API_KEY is not set. Ask the user to set it in their environment "
                                 "(never in a file), or use --helper agent, which costs no API fee.")
            models = [m for m in models if m is not claude]   # replaced by the helper entry below
        total = sum(float(m.get("weight", 1.0)) for m in models)
        for m in models:   # the configured models keep their ratio and share what the helper leaves
            if total > 0:
                m["weight"] = round(float(m.get("weight", 1.0)) / total * (1 - share), 4)
            else:
                m["weight"] = round((1 - share) / len(models), 4)
            m.setdefault("manual_mode", False)
        if helper == "agent":
            # OpenEvolve writes these calls to manual_tasks_queue/ and waits for an answer file.
            llm["manual_mode"] = True
            models.append({"name": "agent", "manual_mode": True, "weight": share})
        else:
            models.append({**CLAUDE, **(claude or {}), "weight": share})
    llm["models"] = models
    # run_config.yaml sits in openevolve_output/, and OpenEvolve resolves template_dir next to the
    # config file, so point it at the workspace's prompts/ explicitly.
    prompt = cfg.setdefault("prompt", {})
    if prompt.get("template_dir"):
        prompt["template_dir"] = str((ws / prompt["template_dir"]).resolve())
    cfg["evolution_trace"] = {"enabled": True, "format": "jsonl", "include_code": True, "include_prompts": False,
                              "include_failures": True, "buffer_size": 1,
                              "output_path": str(out / "evolution_trace.jsonl")}
    return cfg


def cmd_start(ws: Path, a: argparse.Namespace) -> None:
    out = ws / OUT
    out.mkdir(parents=True, exist_ok=True)
    state = _read_json(out / "watch_state.json", {})
    if state.get("run_id") and not _run_exit(out, state) and not a.force:
        raise SystemExit("a run is already going (openevolve_output/watch_state.json). Run stop first, or pass "
                         "--force if its process is gone.")
    checkpoint = None
    if a.resume:
        checkpoint = _latest_checkpoint(out)
        if checkpoint is None:
            raise SystemExit("no checkpoint in openevolve_output/checkpoints to resume from")
    elif _latest_checkpoint(out) is not None and not a.force:
        # A fresh run would mix its checkpoints with the old ones. Never delete the user's results here.
        raise SystemExit("openevolve_output already holds an earlier run. Continue it with --resume, or move "
                         "openevolve_output away first (or pass --force to start over in the same folder).")
    run_config = out / "run_config.yaml"
    run_config.write_text(_yaml().safe_dump(build_run_config(ws, a.helper, a.helper_share), sort_keys=False),
                          encoding="utf-8")
    runner = [sys.executable, str(Path(a.runner).resolve())] if a.runner else [sys.executable, "-m", "openevolve.cli"]
    cmd = runner + [str(ws / "initial_program.py"), str(ws / "evaluator.py"), "--config", str(run_config),
                    "--output", str(out.resolve())]
    if checkpoint:
        cmd += ["--checkpoint", str(checkpoint.resolve())]
    if a.iterations:
        cmd += ["--iterations", str(a.iterations)]
    for name in ("run_exit.json", "stop_requested"):
        (out / name).unlink(missing_ok=True)
    trace, failures = out / "evolution_trace.jsonl", out / "evolution_trace_failures.jsonl"
    state = {"run_id": time.strftime("%Y%m%dT%H%M%S"), "started_at": time.time(), "helper": a.helper,
             "helper_share": a.helper_share if a.helper != "none" else 0.0, "cmd": cmd,
             "checkpoint": str(checkpoint) if checkpoint else None,
             "trace_offset": trace.stat().st_size if trace.exists() else 0,
             "failure_offset": failures.stat().st_size if failures.exists() else 0,
             "log_offset": (out / "run.log").stat().st_size if (out / "run.log").exists() else 0,
             # A resumed run starts from the best of the runs before it.
             "best": _best_so_far(trace) if checkpoint else None, "best_iteration": None, "children": 0, "failures": 0,
             "fail_errors": {}, "since_improvement": 0, "plateau_reported": False, "last_report": time.time()}
    _write_json(out / "watch_state.json", state)
    result = {"started": state["run_id"], "helper": a.helper, "helper_share": state["helper_share"],
              "resumed_from": state["checkpoint"], "run_config": str(run_config), "log": str(out / "run.log")}
    if a.foreground:
        _print({**result, "mode": "foreground"})
        sys.stdout.flush()
        _supervise(ws)
        _print(_run_exit(out, state))
        return
    proc = _spawn_detached([sys.executable, str(Path(__file__).resolve()), "_supervise", "--workspace", str(ws)], ws)
    _print({**result, "mode": "background", "supervisor_pid": proc.pid,
            "next": "Run `watch` with your agent's background-command feature; it exits when there is news."})


def _spawn_detached(cmd: list[str], ws: Path) -> subprocess.Popen:
    """Starts cmd so that it outlives this process and opens no window."""
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                    "cwd": str(ws), "close_fds": True}
    if os.name != "nt":
        return subprocess.Popen(cmd, start_new_session=True, **kwargs)
    # CREATE_NO_WINDOW rather than DETACHED_PROCESS: OpenEvolve's worker processes inherit a hidden
    # console instead of each opening a window. Breaking away from the caller's job keeps the run alive
    # when the agent's shell closes; some jobs forbid it, so fall back to staying in the job.
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kwargs)   # CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        return subprocess.Popen(cmd, creationflags=flags, **kwargs)


def _best_so_far(trace: Path) -> float | None:
    best = None
    for rec in _records(trace, 0)[0]:
        for score in (_score(rec.get("parent_metrics")), _score(rec.get("child_metrics"))):
            if score is not None and (best is None or score > best):
                best = score
    return best


def _exit_reason(log_text: str, returncode: int | None, stopped: bool) -> str:
    if stopped:
        return "stopped on request"
    if returncode:
        return "crashed"
    if "Early stopping triggered" in log_text:   # every run logs "Early stopping enabled" at the start
        return "early stopping: no improvement for early_stopping_patience iterations"
    if "Maximum iterations reached" in log_text:
        return "maximum iterations reached"
    return "finished"


def _supervise(ws: Path) -> None:
    """Runs OpenEvolve, ends it on a stop request, and writes run_exit.json with the reason."""
    out = ws / OUT
    state = _read_json(out / "watch_state.json", {})
    env = {**os.environ, "PYTHONUTF8": "1"}   # OpenEvolve logs emoji; Windows consoles cannot encode them
    stopped = False
    with open(out / "run.log", "ab") as log:
        proc = subprocess.Popen(state["cmd"], cwd=str(ws), stdout=log, stderr=subprocess.STDOUT, env=env)
        while proc.poll() is None:
            if (out / "stop_requested").exists():
                stopped = True
                if os.name == "nt":   # end OpenEvolve's worker processes too, not only the main one
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
                else:
                    proc.terminate()   # OpenEvolve shuts down gracefully on SIGTERM
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break
            time.sleep(1)
    text = (out / "run.log").read_bytes()[state.get("log_offset", 0):].decode("utf-8", "replace")
    reason = _exit_reason(text, proc.returncode, stopped)
    exit_info = {"run_id": state.get("run_id"), "returncode": proc.returncode, "reason": reason,
                 "ended_at": time.time(), "latest_checkpoint": str(_latest_checkpoint(out) or "")}
    if proc.returncode and not stopped:
        exit_info["log_tail"] = text.strip().splitlines()[-15:]
    _write_json(out / "run_exit.json", exit_info)
    (out / "stop_requested").unlink(missing_ok=True)


def _run_exit(out: Path, state: dict) -> dict | None:
    info = _read_json(out / "run_exit.json", None)
    return info if info and info.get("run_id") == state.get("run_id") else None


# ------------------------------------------------------------------ watch

def _records(path: Path, offset: int) -> tuple[list[dict], int]:
    """Complete JSON lines from byte offset on, and the offset after the last complete line."""
    if not path.exists():
        return [], offset
    data = path.read_bytes()[offset:]
    end = data.rfind(b"\n") + 1   # a line still being written is left for the next read
    records = []
    for line in data[:end].splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records, offset + end


def _pending_questions(out: Path) -> list[dict]:
    queue = out / "manual_tasks_queue"
    if not queue.exists():
        return []
    tasks = [p for p in queue.glob("*.json") if not p.name.endswith(".answer.json")]
    pending = [p for p in tasks if not p.with_name(p.stem + ".answer.json").exists()]
    return [{"id": p.stem, "task_file": str(p)} for p in sorted(pending, key=lambda p: p.stat().st_mtime)]


def _plateau_limit(out: Path, override: int | None) -> int:
    if override:
        return override
    try:
        patience = _yaml().safe_load((out / "run_config.yaml").read_text(encoding="utf-8")).get("early_stopping_patience")
    except (OSError, SystemExit, AttributeError):
        patience = None
    return patience if isinstance(patience, int) and patience > 0 else PLATEAU


def scan(
    out: Path,
    state: dict,
    leap: float,
    plateau: int,
    report_every: float,
    now: float,
    write_leaps: bool = True,
) -> tuple[dict, list[str], dict]:
    """Reads what happened since the last report. Returns the new state, the events and their details."""
    state = dict(state)
    events, details = [], {}
    records, state["trace_offset"] = _records(out / "evolution_trace.jsonl", state.get("trace_offset", 0))
    fails, state["failure_offset"] = _records(out / "evolution_trace_failures.jsonl", state.get("failure_offset", 0))
    state["failures"] = state.get("failures", 0) + len(fails)
    errors = dict(state.get("fail_errors") or {})
    # Children and failures in iteration order, so a run of failures is counted correctly.
    merged = sorted([(r.get("iteration") or 0, 1, r) for r in records] + [(f.get("iteration") or 0, 0, f) for f in fails],
                    key=lambda item: (item[0], item[1]))
    for iteration, is_child, rec in merged:
        state["iteration"] = max(state.get("iteration") or 0, iteration)
        if not is_child:
            state["fail_streak"] = state.get("fail_streak", 0) + 1
            error = str(rec.get("error", "unknown"))[:80]
            errors[error] = errors.get(error, 0) + 1
            continue
        state["fail_streak"], state["failing_reported"] = 0, False
        errors = {}
        state["children"] = state.get("children", 0) + 1
        if state.get("best") is None:
            state["best"] = _score(rec.get("parent_metrics"))   # the first parent is the starting program
        score = _score(rec.get("child_metrics"))
        if score is not None and (state["best"] is None or score > state["best"]):
            jump = score - state["best"] if state["best"] is not None else 0.0
            if jump >= leap and jump > details.get("leap", {}).get("jump", -1):
                code_file = out / "leaps" / f"iter_{rec.get('iteration')}_{str(rec.get('child_id'))[:8]}.py"
                if write_leaps and rec.get("child_code"):
                    code_file.parent.mkdir(exist_ok=True)
                    code_file.write_text(rec["child_code"], encoding="utf-8")
                details["leap"] = {"iteration": rec.get("iteration"), "from": round(state["best"], 6),
                                   "to": round(score, 6), "jump": round(jump, 6),
                                   "code_file": str(code_file) if (write_leaps and rec.get("child_code")) else None}
            state["best"], state["best_iteration"] = score, rec.get("iteration")
            state["since_improvement"], state["plateau_reported"] = 0, False
        else:
            state["since_improvement"] = state.get("since_improvement", 0) + 1
    state["fail_errors"] = errors
    if "leap" in details:
        events.append("leap")
    questions = _pending_questions(out)
    if questions:
        events.append("question")
        details["questions"] = questions
    if state.get("since_improvement", 0) >= plateau and not state.get("plateau_reported"):
        events.append("plateau")
        state["plateau_reported"] = True
    # OpenEvolve's early stop skips failed iterations, so a model that never gives a usable
    # answer runs to max_iterations without a plateau. Say so once.
    if state.get("fail_streak", 0) >= plateau and not state.get("failing_reported"):
        events.append("failing")
        state["failing_reported"] = True
        details["failing"] = {"in_a_row": state["fail_streak"], "recent_errors": dict(errors),
                              "log": str(out / "evolution_trace_failures.jsonl")}
    exit_info = _run_exit(out, state)
    if exit_info:
        events.append("done")
        details["exit"] = exit_info
    if not events and now - state.get("last_report", now) >= report_every:
        events.append("progress")
    return state, events, details


def _summary(state: dict, plateau: int) -> dict:
    return {"helper": state.get("helper"), "helper_share": state.get("helper_share"),
            "iteration": state.get("iteration"), "children": state.get("children", 0),
            "failed_iterations": state.get("failures", 0),
            "best_score": None if state.get("best") is None else round(state["best"], 6),
            "best_iteration": state.get("best_iteration"),
            "since_improvement": state.get("since_improvement", 0), "plateau_after": plateau,
            "minutes_running": round((time.time() - state.get("started_at", time.time())) / 60, 1)}


def cmd_watch(ws: Path, a: argparse.Namespace) -> None:
    out = ws / OUT
    state = _read_json(out / "watch_state.json", None)
    if not state:
        raise SystemExit("no run: use start first")
    plateau = _plateau_limit(out, a.plateau)
    deadline = time.time() + a.max_wait if a.max_wait else None
    while True:
        now = time.time()
        new_state, events, details = scan(out, state, a.leap, plateau, a.report_every, now)
        if not events and deadline and now >= deadline:
            events = ["progress"]
        if events:
            new_state["last_report"] = now
            _write_json(out / "watch_state.json", new_state)
            # The most urgent event first: a finished run, then a question the run is waiting on.
            order = ["done", "question", "failing", "leap", "plateau", "progress"]
            events.sort(key=order.index)
            if "done" in events:   # a finished run waits on no one
                events = [e for e in events if e != "question"]
                details.pop("questions", None)
            texts = {**NEXT, **NEXT_AFTER_DONE} if "done" in events else NEXT
            _print({"event": events[0], "events": events, "run": _summary(new_state, plateau), **details,
                    "next": " ".join(texts[e] for e in events)})
            return
        time.sleep(a.poll)


# ------------------------------------------------------------------ answer, status, stop

def cmd_answer(ws: Path, a: argparse.Namespace) -> None:
    queue = ws / OUT / "manual_tasks_queue"
    task = queue / f"{a.task}.json"
    if not task.exists():
        raise SystemExit(f"no question {a.task} in {queue}")
    answer = task.with_name(f"{a.task}.answer.json")
    if answer.exists():
        raise SystemExit(f"question {a.task} is already answered")
    text = Path(a.file).read_text(encoding="utf-8")
    if "<<<<<<< SEARCH" not in text and "EVOLVE-BLOCK-START" not in text:
        print("warning: the reply has neither a SEARCH/REPLACE block nor the evolve block, so OpenEvolve "
              "will find no change in it", file=sys.stderr)
    _write_json(answer, {"answer": text, "answered_by": "agent", "answered_at": time.time()})
    _print({"answered": a.task, "remaining": [q["id"] for q in _pending_questions(ws / OUT)]})


def cmd_status(ws: Path, a: argparse.Namespace) -> None:
    out = ws / OUT
    state = _read_json(out / "watch_state.json", None)
    if not state:
        raise SystemExit("no run: use start first")
    plateau = _plateau_limit(out, a.plateau)
    # Reads from the last report on without saving or writing leap files, so watch still reports these events.
    new_state, events, details = scan(out, state, a.leap, plateau, float("inf"), time.time(), write_leaps=False)
    _print({"run": _summary(new_state, plateau), "running": _run_exit(out, state) is None,
            "unreported_events": events, **details})


def cmd_stop(ws: Path, a: argparse.Namespace) -> None:
    out = ws / OUT
    state = _read_json(out / "watch_state.json", {})
    if not state.get("run_id") or _run_exit(out, state):
        raise SystemExit("no run is going")
    (out / "stop_requested").write_text("stop", encoding="utf-8")
    for _ in range(60):
        info = _run_exit(out, state)
        if info:
            _print({"stopped": state["run_id"], **info,
                    "next": "Resume with `start --resume` (optionally with a helper)."})
            return
        time.sleep(1)
    raise SystemExit("asked the run to stop, but it has not ended within 60 s; check openevolve_output/run.log")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Run OpenEvolve in the background and report what needs attention")
    p.add_argument("action", choices=["start", "watch", "answer", "status", "stop", "_supervise"])
    p.add_argument("--workspace", default=".", help="the evolve workspace (with config.yaml)")
    p.add_argument("--helper", choices=["none", "agent", "claude"], default="none", help="(start) who helps the models")
    p.add_argument("--helper-share", type=float, default=HELPER_SHARE, help="(start) share of calls the helper takes")
    p.add_argument("--resume", action="store_true", help="(start) continue from the latest checkpoint")
    p.add_argument("--iterations", type=int, default=None, help="(start) iterations for this run")
    p.add_argument("--foreground", action="store_true", help="(start) run in this process until the run ends")
    p.add_argument("--force", action="store_true", help="(start) start even if the last run looks unfinished")
    p.add_argument("--runner", default=None, help="(start) a script taking openevolve.cli's arguments (tests)")
    p.add_argument("--leap", type=float, default=LEAP, help="(watch) score jump reported as a leap")
    p.add_argument("--plateau", type=int, default=None, help="(watch) children without improvement = plateau")
    p.add_argument("--report-every", type=float, default=REPORT_EVERY, help="(watch) seconds between progress reports")
    p.add_argument("--max-wait", type=float, default=None, help="(watch) report progress after this many seconds")
    p.add_argument("--poll", type=float, default=POLL_S, help=argparse.SUPPRESS)
    p.add_argument("--task", help="(answer) question id")
    p.add_argument("--file", help="(answer) file with the reply")
    a = p.parse_args()
    ws = Path(a.workspace).resolve()
    if a.action == "start":
        cmd_start(ws, a)
    elif a.action == "watch":
        cmd_watch(ws, a)
    elif a.action == "answer":
        if not (a.task and a.file):
            raise SystemExit("answer needs --task and --file")
        cmd_answer(ws, a)
    elif a.action == "status":
        cmd_status(ws, a)
    elif a.action == "stop":
        cmd_stop(ws, a)
    else:
        _supervise(ws)


if __name__ == "__main__":
    main()
