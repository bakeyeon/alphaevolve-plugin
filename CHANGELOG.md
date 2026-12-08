# Changelog

## 1.8.0 (2026-12-08)

Optional AST parsimony / MDL regularization for compact rule discovery, isolated multi-track Mode A
archives, and academic citation metadata.
- `evaluator.py`:
  - Reports `math_ops` (AST arithmetic/comparison/call ops) and `branch_count` (`If`, `IfExp`, `Match`)
    inside the `EVOLVE-BLOCK` on every valid candidate.
  - Adds five optional parsimony / anti-memorisation knobs (all off by default so the 0/1 knapsack
    baseline `0.986809` stays unchanged): `MAX_MATH_OPS`, `MAX_BRANCH_COUNT`, `BLOCK_LITERAL_TABLES`
    (rejects embedded `dict`/`set` literals and large constant lookup lists/tuples), `FREE_MATH_OPS`,
    and `PARSIMONY_GAMMA` (linear MDL penalty above `FREE_MATH_OPS`, paired with a `parsimony` insight).
- `evolve_local.py`:
  - Adds optional `--track <name>` to isolate `archive_<name>.json`, `best_program_<name>.py`, and
    `candidates_<name>/` inside the same workspace for parallel experiments or ablations. Omitting
    `--track` keeps the default `archive.json` / `best_program.py` / `candidates/` layout unchanged.
- `README.md` / `README.ko.md` / `SKILL.md`:
  - Documents the AST parsimony guards, `--track` archives, and adds a BibTeX `Citation` block.
  - Generalises example prompts and comments to domain-neutral names.
- Tests: 70 pass.

## 1.7.2 (2026-12-06)

- `evaluator.py`: `_run()` now launches child processes with `-B` and `PYTHONDONTWRITEBYTECODE=1` so
  overwriting the same candidate path within one second with the same byte length cannot silently execute
  a stale `.pyc` from `__pycache__`.
- `config.yaml`: `prompt.template_variations.reasoning` says `"Before the code, ..."` instead of
  `"Before the diff, ..."`, keeping the shared reasoning slot format-neutral for small models that use
  `prompts/full_rewrite_user.txt` (`diff_based_evolution: false`).
- `scaffold_evolve.py`: `is_small_model()` now also matches sub-1B `m`-tagged models (e.g. `gemma3:270m`,
  `smollm2:135m`) and hyphen/underscore model names used by LM Studio/GGUF (e.g. `qwen2.5-coder-1.5b`,
  `llama-3.2-3b-instruct`).
- `evolve_watch.py`:
  - `build_run_config()` guards against `total == 0` weights when rescaling models for a helper, and
    preserves custom fields (`timeout`, `max_tokens`, etc.) on an existing Claude entry in `config.yaml`.
  - `scan(..., write_leaps=False)` keeps `cmd_status()` strictly read-only without writing files to `leaps/`.
  - `state["fail_errors"]` persists error counts across scans during a `fail_streak`, so an intervening
    `progress` report no longer truncates `failing.recent_errors`.
- Tests: 64 pass.

## 1.7.1 (2026-12-06)

From the first run with a real local model (Ollama, qwen2.5-coder:1.5b, CPU only, Windows).
- Small models rewrite the evolve block instead of writing diffs. Given the same prompt, the 1.5B model
  wrote no applicable SEARCH/REPLACE diff in 16 tries: it copied the prompt's example, broke the markers,
  or returned the whole program. Asked for the whole evolve block instead, 6 of 8 replies were valid
  programs. The scaffold now sets `diff_based_evolution: false` when the local model's tag says 3B or
  less (`answer_mode` in its output), and the new `prompts/full_rewrite_user.txt` carries the same
  directive slots as `diff_user.txt`. Valid is not better: no 1.5B rewrite beat the starting program.
- evolve_watch:
  - New `failing` event: the last `early_stopping_patience` iterations all failed before evaluation, with
    the errors. OpenEvolve's early stop skips failed iterations, so such a run used up its budget
    without a plateau report.
  - `done` gave "early stopping" for a run that reached max_iterations, because every run logs "Early
    stopping enabled" at the start. It now looks for "Early stopping triggered".
  - The reported iteration counts failed iterations too.
  - `answer` and the question guidance accept a whole evolve block as well as SEARCH/REPLACE blocks.
- SKILL.md: model size and answer format, Ollama's slow first start without a GPU, `failing`.

## 1.7.0 (2026-12-06)

Mode B runs in the background, reports to the agent, and lets the user bring in help at a plateau.
- New `evolve_watch.py` (scaffolded into every workspace):
  - `start` writes `openevolve_output/run_config.yaml` (config.yaml plus OpenEvolve's evolution trace,
    with code and failures, and any helper) and launches OpenEvolve in the background under a small
    supervisor that records why the run ended in `run_exit.json`. A fresh start refuses to run over an
    earlier run's output; `--resume` continues from the latest checkpoint.
  - `watch` blocks until there is news and exits with one JSON report: `progress` (every 15 minutes),
    `leap` (a new best at least 0.05 above the old one; its code is saved to `leaps/` for a cheat check),
    `plateau` (no improvement in `early_stopping_patience` children, reported once), `question` or
    `done`, each with what to do next. Run as a background command, it wakes the agent.
  - Helpers, chosen by the user: `--helper agent` routes `--helper-share` (default 0.25) of the calls to
    the agent session through OpenEvolve's manual mode (no API cost; the agent answers with
    `answer --task ID --file reply.txt`), `--helper claude` to the Claude API (billed, needs
    `ANTHROPIC_API_KEY`). The configured models keep their ratio in the remaining share.
  - `status` and `stop` (on Windows the whole process tree is ended).
- `config.yaml`: `checkpoint_interval` 5 (was 10). OpenEvolve keeps no extra checkpoint on an early stop,
  so a smaller interval loses less when a run is resumed with a helper.
- Checked with OpenEvolve 0.4.1 and the scripted LLM on Windows: a detached run outlived the command that
  started it; watch reported leap, plateau, progress and done (early stopping); stop ended every process;
  a resumed run with `--helper agent` queued three questions, they were answered, and their children were
  evaluated.
- Also run for real, with a Claude Code session as the agent helper (`--helper-share 0.99`, no local
  model): the session answered 6 prompts from the prompt alone. Its exact DP for small tables lifted the
  knapsack example from 0.987 to 1.0, which held on the held-out split. watch reported each question,
  the leap and the early stop. That run showed the plateau advice was wrong for a run that had
  already ended (it said to stop and watch again); a finished run now gets its own wording and drops
  questions nobody waits on.

## 1.6.0 (2026-12-06)

Mode B runs free by default, and both modes get AlphaEvolve-style prompt diversification.
- `config.yaml`: the LLM is now a local model served by Ollama (`qwen2.5-coder:7b` at
  `http://localhost:11434/v1`), listed in `llm.models` with its own address, key and weight. A run needs
  no API key and costs nothing. Claude is an optional second entry, commented out by default; switched
  on, it takes `claude_weight` (default 0.2) of the calls, and only those are billed. The file explains
  how to start Ollama with a long enough context (`OLLAMA_CONTEXT_LENGTH`), because Ollama cuts long
  prompts off silently.
- `task_spec.py`: new `llm` section (`local_model`, `local_api_base`, `claude`, `claude_model`,
  `claude_weight`). Claude turns on only when the request asks for it ("클로드도 섞어서", "use Claude",
  "claude 30%"); "클로드 API 과금 없이" or simply addressing Claude keeps it off. A model tag
  ("ollama qwen2.5-coder:14b") and a local address are read too. `validate` warns while Claude is on.
  The section is optional, so older specs stay valid.
- `scaffold_evolve.py`: writes the local model into `config.yaml` and switches the Claude entry on only
  when `llm.claude` is true (a Claude share of 100% drops the local model). Also copies
  `prompts/diff_user.txt`.
- Prompt diversification: `prompts/diff_user.txt` (OpenEvolve's user prompt, rewritten) has `{directive}`
  and `{reasoning}` slots that OpenEvolve fills per call from `prompt.template_variations`: six
  directives (a different algorithm, simplify, tune only, combine ideas, fix edge cases, aim at the
  weakest case) and "reason step by step" or "answer short". In Mode A, `evolve_local.py sample` gives
  each parent a directive from the same list, `evaluate --directive` records it, and `status` reports
  `directive_stats` (tried, beat parent).
- Checked with OpenEvolve 0.4.1 and the scripted stand-in LLM: all six directives and both reasoning
  lines reached the prompts with no slot left unfilled; the default ensemble called only the local model
  and the Claude-on ensemble called both. Not yet run against a real local model or Claude.

## 1.5.2 (2026-12-06)

Fixes found in a full OpenEvolve 0.4.1 run (8 iterations, worker processes on Windows) with a scripted
stand-in LLM plugged in through OpenEvolve's `init_client` hook, so no API key was needed.
- `evaluator.py`: failed candidates now report `complexity` (code length) and `runtime_ms` (0.0).
  OpenEvolve places every result on the MAP-Elites grid and dropped failures with "Feature dimension
  'runtime_ms' ... not found", so their reason never reached the database or the prompt.
- `evaluator.py`: when OpenEvolve is the caller, `evaluate` and `evaluate_stage1` also return an
  `EvaluationResult` with the insights as an artifact (1.5.1 did this for `evaluate_stage2` only).
  OpenEvolve's prompt shows a parent's score but not its other metrics, so for a failed or stage-1-only
  parent the LLM saw only "Fitness: -1.0" and not why. The plain dict is still returned to
  `evolve_local.py`, the command line and tests.
- `SKILL.md`: on Windows, run OpenEvolve with `PYTHONUTF8=1` (its log messages contain emoji the console
  cannot print); failures must carry every feature dimension.

## 1.5.1 (2026-12-06)

Fixes found by driving OpenEvolve 0.4.1's own evaluator and prompt builder (no LLM calls).
- `evaluator.py`: `evaluate_stage2` returns an `EvaluationResult` with the insights as an artifact when
  OpenEvolve is installed. OpenEvolve drops non-numeric metrics when it merges cascade stages, so before this,
  `insights` never reached the prompt for any candidate that passed stage 1. Without OpenEvolve it still
  returns a dict.
- `evaluator.py`: the `CHECK_OUTSIDE_BLOCK` error now says to put imports and helpers inside the block.
- `config.yaml`: `enforce_evolve_blocks: true` (OpenEvolve undoes edits outside the EVOLVE-BLOCK, such as an
  import added at the top, instead of the child being rejected), `max_code_length` (set from the spec's
  `max_code_chars` by `scaffold_evolve.py --spec`), and a `prompt.system_message` stating the evaluator's
  rules. Notes that the file must stay ASCII: OpenEvolve opens it without an encoding.
- `SKILL.md`: what to adapt in `config.yaml` before a Mode B run.

## 1.5.0 (2026-12-06)

- New `scripts/task_spec.py`: turns a plain-language request (Korean or English) into a zero-null
  `task_spec.json` by deterministic keyword matching, with `auto_filled_defaults`, `evidence` and
  `review_notes` so inferred values are never mistaken for stated ones. `validate` checks a spec.
- `scaffold_evolve.py --spec task_spec.json`: copies the spec into the workspace and writes its guards into
  the new `evaluator.py` and `config.yaml`.
- `evaluator.py`: new `FAILURE_SCORE` knob (template default stays 0.0; specs use -1.0) and
  `FORBIDDEN_IMPORTS`, checked on the syntax tree, rejecting dynamic imports while set.
- `evaluator.py`: split into Validation → Verification → Evaluation stages (`validate`, `verify`, `score`).
  Rejected candidates report their `stage`. The runner no longer casts answers with `int()`, so floats,
  bools, NaN and wrong container types are rejected by `validate` instead of passing silently.
  **Note:** a candidate that returned a `set` or a generator used to pass; it now fails validation. Return a list or tuple.
- `evaluator.py`: slice insights. `case_slices` labels each case, `slice_report` adds `slice_*` scores and
  `insights` naming the weakest slices; `EMIT_INSIGHTS` and `SLICE_MIN_COUNT` knobs, with small
  slices hidden in `BLIND_MODE`. The knapsack baseline's `combined_score` is unchanged (0.986809).
  `insights` is a list of `{"label", "text"}` objects (`weakest slice`, `verification`, `cascade`,
  `<stage> failure`, ...); rejected candidates get one too.
- `evaluator.py`: cascade evaluation (`CASCADE = True`). `evaluate_stage1` scores a small subset
  (`CASCADE_QUICK_N`, one determinism run), `evaluate_stage2` is the full evaluation; metrics carry
  `cascade_stage`. `evolve_local.py` fully evaluates a child only if its stage-1 score reaches
  `CASCADE_RATIO` (0.9) x the best; stage-1-only children never become best and are marked `stage1_only`.
  `config.yaml` turns on OpenEvolve's `cascade_evaluation` with `cascade_thresholds: [0.5]`.
- `task_spec.py`: new `budget` section (`max_generations`, `plateau_generations`, `concurrency`, `cascade`),
  parsed from words such as `100세대`, `병렬 8`, `15세대 동안 개선 없으면`, `cascade off`. `scaffold_evolve.py --spec`
  writes it into `config.yaml` (`max_iterations`, `early_stopping_patience`, `parallel_evaluations`,
  `cascade_evaluation`). `evolve_local.py` refuses to evaluate past `max_generations` and reports `progress`
  with `stop_suggested`.
- `task_spec.py`: warns above five metrics (review note, and `warnings` in `validate`), and on a metric
  weighing under 0.05 or a plateau limit that can never fire (`spec_warnings`).
- `config.yaml`: evaluator `timeout` raised from 30 to 60, because the determinism check runs a candidate
  twice; `scaffold_evolve.py --spec` sets it to `max(60, 2 x timeout_seconds + 10)`. Adds
  `early_stopping_patience: null` and `parallel_evaluations: 4`.
- `evaluator.py`: partial credit. `VERIFY_MODE = "partial"` (default) scores a rule-breaking answer 0 on its
  instance instead of rejecting the candidate, and reports `verification_pass_fraction`; `"strict"` keeps the
  old behaviour. **Note:** candidates that broke a rule on some instances used to score `FAILURE_SCORE`;
  they now get a low positive score.
- `evaluator.py`: reward-hacking guards, all on by default. `CHECK_OUTSIDE_BLOCK` (only the EVOLVE-BLOCK may
  change), `BLOCK_INTROSPECTION` (`sys`, `os`, `open`, `getattr`, `sys._getframe`, `__dict__`... rejected on
  the syntax tree), `CHECK_DETERMINISM` (repeats and a second fresh-process run must agree; rejected with
  stage `determinism`). `_import_violation` is now `_static_violation`. **Note:** candidates that import
  `os`/`sys` or use unseeded randomness are now rejected; set the knob to False if your task needs that.
- `evolve_local.py`: flags a valid child more than 10x faster than the baseline (`flags`, `FAST_FLAG_RATIO`).
- `task_spec.py`: new guards `verification_mode`, `check_outside_block`, `block_introspection`,
  `check_determinism` (parsed from words such as `엄격하게 채점`, `getattr 허용`, `결정론 체크 꺼줘`), a note when
  randomness is mentioned, and `scaffold_evolve.py --spec` writes them into the evaluator.
- `SKILL.md`: Step 0 (request → spec → review), plus evaluator rules for failure scores, import checks,
  cascade and the 3–5 metric limit; the Mode A loop reads `progress.stop_suggested`; Mode B takes the
  iteration count from `config.yaml` instead of `--iterations 50`.
- README (English and Korean): "Describe the task in plain words" section.
- Adds `tests/test_task_spec.py` (`python -m unittest discover -s tests`).

## 1.4.2 (2026-11-20)

- README: adds a beta notice at the top (English and Korean).
- README: adds "How is this different from deep learning?" comparing neural-network weights with readable evolved code for junior researchers (English and Korean).

## 1.4.1 (2026-11-20)

- README, `SKILL.md`, `evaluator.py` comment: describe `BLIND_MODE` as a leak guard that closes one path
  (error messages), not GDPR or IRB compliance. Note that a Read deny rule does not block Bash, so the real
  file belongs outside the project, and that an offline Mode B setup needs `api_base`, model names and
  `api_key` changed together. English and Korean.

## 1.4.0 (2026-11-20)

- `evaluator.py`: enables **`BLIND_MODE = True` by default** for GDPR / private-corpus protection. Crash reports now strip exception message strings and raw `stderr` (reporting only exception type and file/line location), and constraint failures omit raw data values so corpus text or participant data cannot leak into the cloud agent context.
- `SKILL.md` & README: adds a dedicated guide for working with private or GDPR/IRB-regulated datasets (using a 3-row synthetic schema sample, keeping `BLIND_MODE = True`, and optional air-gapped local LLM execution via Mode B).

## 1.3.0 (2026-11-20)

- `evaluator.py` & `evolve_local.py`: adds built-in **held-out verification** (`HELD_OUT_SEED`, `evaluate(path, held_out=True)`, `evaluator.py --held-out`, and `evolve_local.py status --held-out`) so `best_program.py` can be tested on data never seen during evolution.
- `evaluator.py`: adds `MAX_CODE_CHARS` guard against lookup-table memorisation, plus guidance on loading external corpus/CSV/TSV datasets directly inside `_RUNNER` instead of piping large files over `stdin`.
- `SKILL.md`: adds evaluator rules for held-out verification, anti-memorisation size caps, and corpus file loading.
- README & `LICENSE`: adds MIT License and Acknowledgements section (AlphaEvolve, OpenEvolve, Antigravity, Claude Code) clarifying that this is a free, independent community plugin (English and Korean).
- README: the main grading check is now "ask the agent to write the grading rule as code, with no AI
  calls or human judgment". The two-assistant test stays as a thought experiment, and comparing two
  agent sessions is described as a warning sign only, since agreement between copies of one model is not proof.

## 1.2.0 (2026-11-16)

- README: adds "Is this plugin right for my problem?" with a three-question check, good-fit and
  not-needed use cases across fields, guidance for large training code, and a start guide for
  non-programmers (English and Korean).
- README: the fit check now asks whether a machine could grade each attempt like a multiple-choice
  exam, with grading examples, the two-assistant test, and research-experiment examples (held-back
  data, backtesting, language divergence) with their limits.
- README: adds a copy-paste starting prompt that checks whether the plugin fits your research,
  with variations for code, drafts, and quick answers.
- README: adds "Local evolve code at a glance", a function-by-function overview of the Mode A scripts.
- `config.yaml`: OpenEvolve (Mode B) now uses the Claude API through `ANTHROPIC_API_KEY`, with
  settings Claude accepts and comments on cost and setup.
  **Note:** Mode B workspaces created from this template now need `ANTHROPIC_API_KEY`. To keep another
  provider such as Gemini, change `api_base`, the model names and `api_key` together.
  Existing workspaces keep their own `config.yaml` and are not affected.
- Explanatory comments in all skill scripts.

## 1.1.0 (2026-11-13)

### Evaluator
- Checks correctness against an exact dynamic-programming reference on 40 seeded random instances plus 5 edge cases. Before, it used 3 hard-coded cases, which let evolution memorize answers.
- Runs each candidate in a separate process with a 20-second limit, so an infinite loop or crash no longer stalls the run.
- `combined_score` now reflects solution quality only, so it is reproducible. Runtime is reported separately as the median of repeated `solve()` calls, excluding import time.
- Candidate `print` output no longer corrupts results.
- Adds the missing `import json` in the evaluator's command-line entry point.

### Archive tool (`evolve_local.py`)
- Adds the `sample` command that `SKILL.md` already referenced. It returns top scorers (exploit) and diverse valid picks (explore).
- `evaluate` now reports the score change against the parent (`delta_vs_parent`).

### Structure and docs
- Templates moved out of string literals into `skills/alphaevolve/scripts/templates/`, so they can be read and tested directly.
- `SKILL.md` and the README work for Claude Code as well as Antigravity, with install steps and evaluator rules.
- Adds the recommended L1 → L2 → L3 → evolve path.
- English README; the Korean README is now `README.ko.md`.

## 1.0.0 (2026-11-13)
- First release: AlphaEvolve-style skill with an agent-driven loop (Mode A), OpenEvolve scaffolding (Mode B), and a 0/1 knapsack example.
