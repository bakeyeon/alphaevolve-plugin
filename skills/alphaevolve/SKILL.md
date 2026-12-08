---
name: alphaevolve
description: >-
  Evolutionary coding and autonomous algorithm discovery/optimization inspired by
  Google DeepMind's AlphaEvolve and OpenEvolve. Use when the user mentions
  "AlphaEvolve", "OpenEvolve", "evolutionary coding", "evolve algorithm",
  "MAP-Elites code optimization", or wants to iteratively evolve, benchmark, and
  discover higher-performing algorithms or heuristics against an automated evaluator.
---

# AlphaEvolve Skill

AlphaEvolve-style evolutionary algorithm discovery for coding agents (Claude Code, Antigravity, and similar). Two modes:

1. **Mode A, agent-driven loop** (no extra API key): you, the agent, propose mutations; `evolve_local.py` scores them with `evaluator.py` and keeps the archive.
2. **Mode B, OpenEvolve CLI**: scaffolds files that the `openevolve` package runs for long autonomous runs. Free by default with a local model (Ollama); Claude can be mixed in as an option, and only then do calls cost money. `evolve_watch.py` runs it in the background and wakes you for progress, leaps and plateaus; at a plateau the user can bring you in to write some mutations (no API cost) or Claude (billed).

## First, check that evolution fits

Evolution only helps when the problem has a **score a program can compute**: heuristic quality, runtime, the size of a construction, a bound. If the task has one exact answer and a known optimal algorithm (for example Fibonacci by fast doubling), say so and implement that directly instead.

A good ladder before evolving:
1. **L1 baseline**: a direct, obviously correct implementation (slow is fine). Use it as the evaluator's **reference oracle**.
2. **L2 clean**: a readable, practical algorithm.
3. **L3 optimized**: the best known approach you can derive.
4. **Evolve** from L2 or L3 only when you want to search beyond what you can derive.

## Core architecture

1. **Target program (`initial_program.py`)**: only the region between markers is mutated.
   ```python
   # EVOLVE-BLOCK-START
   def solve(problem_input):
       ...
   # EVOLVE-BLOCK-END
   ```
2. **Evaluator (`evaluator.py`)**: `evaluate(program_path) -> dict` with a primary `combined_score` (higher is better), features such as `runtime_ms` and `complexity` for MAP-Elites, and `insights` on the weakest slices.
3. **Archive (`archive.json`)**: every candidate with its parent, rationale and metrics. `best_program.py` always holds the current best valid candidate.

## Evaluator rules (the template follows all of them; keep them when adapting)

- **Judge correctness against a trusted reference** (exact solver or the L1 baseline). Invalid output gets `valid: 0` and `FAILURE_SCORE`, which must sit below every valid score; otherwise crashing becomes a strategy that evolution can learn.
- **Keep Validation → Verification → Evaluation as separate stages.** `validate()` checks the output's shape (types, NaN/inf, no silent casting), `verify()` checks the problem's rules, and only then `score()` runs. A rejected candidate's metrics carry `stage` (`static`, `run`, `validation`, `determinism`, `verification`) so the next mutation knows what kind of failure to fix.
- **Return `insights` next to the score.** `insights` is a list of `{"label", "text"}` objects (labels such as `verification`, `weakest slice`, `weak slice`, `optimality gap`, `privacy`, `cascade`, or `<stage> failure` for a rejected candidate), so a reader can pick the kind of feedback it needs. `slice_report()` adds per-slice scores (`slice_<dimension>_<label>`) and insights naming the weakest slices, built from the labels in `case_slices()`. Replace those labels for the user's problem (region, tier, input size). In `BLIND_MODE` insights are aggregates only and slices with fewer than `SLICE_MIN_COUNT` instances are hidden, so one number cannot stand for one participant.
- **Give partial credit (`VERIFY_MODE = "partial"`, the default).** An answer that breaks a rule scores 0 on its instance and the rest still count, so a nearly-right program gets a gradient instead of nothing; `verification_pass_fraction` and an insight line say how many broke which rule. A broken answer can never beat a valid one. Use `"strict"` when any rule break must reject the program.
- **Evaluate in a cascade (`CASCADE = True`, the default).** `evaluate_stage1()` scores a small subset (`CASCADE_QUICK_N` seeded instances plus the edge cases, one determinism run) and `evaluate_stage2()` is the full evaluation. `evolve_local.py` runs the full evaluation only for a valid child whose stage-1 score is at least `CASCADE_RATIO` (0.9) x the best full score; OpenEvolve does the same with `cascade_thresholds`. A stage-1 score carries `cascade_stage: "quick"`, is never compared with full scores, and never becomes `best_program.py`. Keep stage 1 cheap and its instances representative, or good children are cut early.
- **Keep `combined_score` to 3–5 components.** With more, each weight is too small for the search to tell which one to improve. `task_spec.py` warns above five.
- **Assume the candidate will cheat if cheating scores.** The template guards against cheats seen in practice, all on by default:
  - `CHECK_OUTSIDE_BLOCK`: code outside the EVOLVE-BLOCK must match `initial_program.py` (line endings and blank lines ignored), so the harness around `solve()` cannot be rewritten.
  - `BLOCK_INTROSPECTION`: rejects `sys`, `os`, `inspect`, `open`, `getattr`, `sys._getframe`, `__dict__`-style attributes and similar (`BANNED_MODULES`, `BANNED_NAMES`, `BANNED_ATTRS`), which can reach the evaluator or delete data files. Turn it off only if the task truly needs them.
  - `CHECK_DETERMINISM`: repeats inside one run and a second run in a fresh process (another hash seed) must give the same answers. Stochastic candidates must seed their randomness.
  - `evolve_local.py` flags a valid child more than 10x faster than the baseline (`flags` in the archive): check it for cached answers before trusting its score.
  - Never let candidates read `evaluator.py` or the scoring data. In Mode A, write mutations from the parent code and its metrics only.
- **Block forbidden libraries on the syntax tree (`FORBIDDEN_IMPORTS`), not by text search.** `"sklearn" in code` misses `__import__("sk" + "learn")`. The template parses the code and, while the list is set, also rejects dynamic imports. It is a static check, not a sandbox: for untrusted code, also run candidates in an environment without those packages.
- **Use many seeded random instances plus edge cases**, not a few hard-coded ones. Otherwise evolution memorises answers.
- **Hold back a separate verification split (`held_out=True`).** Keep a second seed or held-out data slice untouched during evolution, and check `best_program.py` on it only at the end (`status --held-out` or `evaluator.py best_program.py --held-out`).
- **Prevent per-item memorisation (`MAX_CODE_CHARS`) and control AST complexity (`MAX_MATH_OPS`, `MAX_BRANCH_COUNT`, `BLOCK_LITERAL_TABLES`, `PARSIMONY_GAMMA`).** For rule-discovery and symbolic-formula tasks, cap code length or AST op/branch counts, reject embedded literal lookup tables (`dict`/`set`/long constant lists), and optionally apply a linear MDL parsimony penalty above `FREE_MATH_OPS` so evolved rules stay compact and generalisable.
- **Load large corpora/CSV/TSV files directly in the child runner.** Do not pipe large datasets through `stdin` on every evaluation; pass the file path or load read-only inside `_RUNNER`.
- **Protect private or personal (GDPR/IRB) data (`BLIND_MODE = True` by default).** When working with private corpora or participant data, remind the user to pre-mask/pseudonymise personal identifiers (`[NAME]`, `[LOC]`, `SPK_001`) before running experiments, and never read the raw dataset file into the agent context (`Read`, `cat`, `head`). Ask the user for a 3-line synthetic schema sample (`dummy_sample.tsv`), point `evaluator.py` at the real local file path, and keep `BLIND_MODE = True` so error messages only report exception types, line numbers, and aggregate counts, never exception strings, `stderr`, or raw data values. `BLIND_MODE` is a leak guard, not legal compliance: never tell the user it makes their project GDPR or IRB compliant. Recommend keeping the real file outside the project, since a Read deny rule does not block Bash.
- **Run each candidate in a separate process with a hard timeout.** One infinite loop must not stall the run.
- **Keep `combined_score` deterministic.** Report runtime separately (median of repeats, import excluded) instead of mixing noisy timings into the score.
- **Never edit the evaluator to make a candidate pass.** If the evaluator is wrong, fix it, then re-score the whole archive.

## Workflow

### Step 0: Turn the request into `task_spec.json`
When the user describes the task in plain words ("data/train.csv로 정확도+F1 높여줘, 암기금지, 순수파이썬, 홀드아웃 20%"), turn it into a spec before writing any evaluator code:
```bash
python "<path-to-this-skill>/scripts/task_spec.py" parse "<the user's words, verbatim>" -o ./task_spec.json
```
Pass the user's own words, not your paraphrase. The parser is deterministic keyword matching (Korean and English, no LLM call), and every field always holds a value (no `null`). Then review it with the user:
1. **`auto_filled_defaults`**: fields the user never stated. They are guesses. Ask about the ones that change the result (the metric, the data file, weights); leave guard defaults unless the user cares.
2. **`evidence`**: the words that set each stated value. Check that each match means what the parser assumed.
3. **`review_notes`**: things the parser could not settle (no metric found, weights not stated, speed requested).
Fix a field by editing the JSON with the user's answer, never with your own guess, then check it:
```bash
python "<path-to-this-skill>/scripts/task_spec.py" validate ./task_spec.json
```
`validate` also lists `warnings`: allowed but worth a look (more than five metrics, a metric weighing under 0.05, a plateau limit that can never fire).

`budget` is the cost limit the user agrees to before the run: `max_generations` (default 50 children), `plateau_generations` (default 10: stop after that many children in a row without improvement), `concurrency` (default 4 evaluations at once) and `cascade` (default on). Read from words like "100세대", "병렬 8", "15세대 동안 개선 없으면", "cascade 끄기". Confirm `max_generations` with the user when it is a default: in Mode B every generation is one LLM call, which takes time on a local model and costs money on Claude.

`llm` picks Mode B's models: `local_model` (default `qwen2.5-coder:7b`) at `local_api_base` (default Ollama, `http://localhost:11434/v1`), and `claude` (default **false**). It turns on only when the user asks for it in words ("클로드도 섞어서", "use Claude", "claude 30%"); then `claude_weight` (default 0.2) of the calls go to `claude_model` and are billed. Never switch it on yourself: this plugin's default is a run with no API cost. Addressing you ("클로드, ...") is not a request for the API. Specs from before 1.6.0 have no `llm` section; the defaults apply.

Spec rules that the evaluator must follow:
- `combined_score` is always higher-is-better and in [0, 1]: map each `objective.components[]` value with its `transform` (`identity`, `(x+1)/2` for correlations, `1-x` for error rates, `1/(1+x)` for unbounded errors), then take the weighted sum.
- `objective.failure_score` (default -1.0) is below every valid score, so a crash can never tie with or beat a real answer.
- `runtime_ms` stays a feature, never part of the score.
- `guards.held_out_ratio` and `guards.group_split_key`: for a data file, hold back that share of rows for `--held-out`, keeping all rows that share the group key on the same side.
- `vve_pipeline`: the template's `validate()` / `verify()` / `score()` stages already do this; `emit_slice_insights` sets `EMIT_INSIGHTS`, and `slice_keys` are the labels `case_slices()` should return for the user's data (for example `region`, so an insight reads `{"label": "weakest slice", "text": "region=north: quality 0.47 vs 0.62 overall, ..."}`).

### Step 1: Scaffold
```bash
python "<path-to-this-skill>/scripts/scaffold_evolve.py" --target-dir ./evolve_workspace --spec ./task_spec.json
# or, without a spec:
python "<path-to-this-skill>/scripts/scaffold_evolve.py" --target-dir ./evolve_workspace --task-name my_optimization
```
The templates are a 0/1 knapsack example (`scripts/templates/`). Rewrite `initial_program.py`, `make_instances`, `reference_solve` and the scoring in `evaluator.py` for the user's problem. Existing files are never overwritten. With `--spec`, the spec is copied into the workspace and its guards are written into the new `evaluator.py` knobs (`SEED`, `HELD_OUT_SEED`, `TIMEOUT_S`, `MAX_CODE_CHARS`, `BLIND_MODE`, `FAILURE_SCORE`, `FORBIDDEN_IMPORTS`, `EMIT_INSIGHTS`, `VERIFY_MODE`, `CHECK_OUTSIDE_BLOCK`, `BLOCK_INTROSPECTION`, `CHECK_DETERMINISM`, `CASCADE`), and its budget and models into `config.yaml` (`max_iterations`, `early_stopping_patience`, `parallel_evaluations`, `cascade_evaluation`, an evaluator timeout above the inner limits, the local model, and the Claude entry switched on only when `llm.claude` is true); the metrics, data loading, held-out split and insights still have to be written from the spec.

### Step 2: Verify the baseline
```bash
python ./evolve_workspace/evaluator.py ./evolve_workspace/initial_program.py
```
Check that the baseline is valid, that running it twice gives the same `combined_score`, and that one evaluation finishes in seconds.

### Step 3: Evolve

#### Mode A: agent-driven
```bash
python ./evolve_workspace/evolve_local.py init     --workspace ./evolve_workspace
python ./evolve_workspace/evolve_local.py sample   --workspace ./evolve_workspace -k 3
python ./evolve_workspace/evolve_local.py evaluate --workspace ./evolve_workspace \
    --candidate ./evolve_workspace/candidates/next.py --parent-id gen_000 \
    --directive "Try a different algorithmic idea instead of tuning the current one." \
    --rationale "Replaced greedy selection with DP over capacity"
python ./evolve_workspace/evolve_local.py status   --workspace ./evolve_workspace
```
Each generation:
1. `sample` returns top scorers (`exploit`) and a few diverse valid picks (`explore`), each with a `directive` drawn at random. Read the parent code and its metrics, especially `insights`: aim the next mutation at the weakest slice it names.
2. Write one child that changes **one idea** and **follows its parent's directive** (a different algorithm, a simplification, tuning only, combining ideas, edge cases). This is AlphaEvolve's prompt diversification: without it, every child of a parent tends to get the same kind of edit. Write the rationale before running it, and pass the directive to `evaluate --directive`; `status` then shows `directive_stats` (how often each directive was tried and beat its parent).
3. `evaluate` it, read `delta_vs_parent`, `insights`, any `flags`, `cascade` (whether it stopped at stage 1), and for a rejected child its `stage` and `error`, and use them as feedback for the next mutation.
4. If the agent supports subagents, generate up to `budget.concurrency` children from different parents in parallel, then evaluate them one by one.
5. Read `progress` in every `evaluate` result. When it has `stop_suggested`, stop, unless the user agreed to go on. `evaluate` refuses to run past `budget.max_generations`; raise it only with the user's consent.

Without a `task_spec.json`, stop when the score plateaus for several generations or hits the reference optimum. Then run `status --held-out` to verify that `best_program.py` generalises to the held-out split, present a generation table, and explain **why** the best program works. Flag improvements you cannot explain or that drop sharply on `held_out_metrics`: they may have overfitted the evolution instances.

#### Mode B: OpenEvolve CLI
The default LLM is a local model, so the run is free. Before the first run, ask the user to set it up (you cannot install it for them):
```bash
ollama pull qwen2.5-coder:7b                     # or the model named in llm.local_model
OLLAMA_CONTEXT_LENGTH=16384 ollama serve         # PowerShell: $env:OLLAMA_CONTEXT_LENGTH = "16384"; ollama serve
```
Ollama's default context is short and it cuts long prompts off silently, so keep the longer context. Any other OpenAI-compatible local server works too (LM Studio: `http://localhost:1234/v1`). On a machine without a supported GPU, Ollama's first start probes for one and answers no request until that times out (about 90 seconds on an Intel iGPU laptop); after that it runs on the CPU.

Model size matters for the answer format. Models of 3B parameters or fewer almost never write a SEARCH/REPLACE diff that applies (qwen2.5-coder:1.5b: 0 of 16), but they do rewrite the whole evolve block (6 of 8 valid). So the scaffold sets `diff_based_evolution: false` when the local model's tag says 3B or less, and the LLM then answers in the format of `prompts/full_rewrite_user.txt`. Valid is not better, though: in the same test no 1.5B rewrite beat the starting program. Tell the user that a small model mostly explores, and that 7B or larger (or a helper at a plateau) is what finds improvements.
```bash
pip install openevolve
python ./evolve_workspace/evolve_watch.py start --workspace ./evolve_workspace     # OpenEvolve in the background
python ./evolve_workspace/evolve_watch.py watch --workspace ./evolve_workspace     # run this as a background command
```
Run it through `evolve_watch.py`, not by calling `python -m openevolve.cli` and waiting: a run takes hours, and `watch` lets you report while it goes. `watch` blocks until there is news, then exits with one JSON report. Start it with your agent's background-command feature (Claude Code: `run_in_background`), so you are woken when it exits. Then act on `event`, follow `next`, and start `watch` again:
- `progress` (every 15 minutes by default, `--report-every`): one line to the user (iteration, best score, children since the last improvement).
- `leap` (a new best at least `--leap` 0.05 above the old one): a big jump is more often a cheat than a better algorithm. Read its code in `openevolve_output/leaps/`, score it with `evaluator.py <file> --held-out`, and tell the user what changed.
- `plateau` (no improvement in `early_stopping_patience` children): tell the user and **ask** what to do. Never choose for them:
  - keep going as is (free with the local model), or stop here;
  - `--helper agent`: you write a share of the mutations yourself. No API bill, but the run waits on each of those calls until you answer;
  - `--helper claude`: a share of the calls goes to the Claude API, billed, needs `ANTHROPIC_API_KEY`.
  To bring one in: `stop` if the run is still going, then `start --resume --helper agent --iterations 10` (`--helper-share`, default 0.25). The run continues from the latest checkpoint (`checkpoint_interval` 5).
- `failing` (the last `early_stopping_patience` iterations all failed before evaluation): the model is not giving usable answers; `failing.recent_errors` says why (usually diffs that do not apply). OpenEvolve's early stop skips failed iterations, so without this report such a run would quietly use up its budget. Tell the user and ask, as for a plateau, adding the option of a larger local model.
- `question` (only with `--helper agent`): OpenEvolve waits for your reply. Read `display_prompt` in the `task_file`, which is exactly what an LLM would get, and write one reply in its answer format (SEARCH/REPLACE blocks, or the whole evolve block when `diff_based_evolution` is false) that follows its directive. Write from that prompt only, as in Mode A: never read the scoring data or the held-out split. Save it and run `answer --task <id> --file reply.txt`, then `watch` again. Answer promptly; an unanswered question holds up one worker for good.
- `done`: the run ended (`exit.reason`: maximum iterations, early stopping, stopped, or crashed with `log_tail`). Report `openevolve_output/best/best_program.py`, checked with `--held-out`.

`status` shows where the run stands without waiting; `stop` ends it. A fresh `start` refuses to run over an earlier run's output: continue it with `--resume`, or ask the user before moving `openevolve_output` away. In an agent without background commands, run `watch --max-wait 600` in a loop instead. Checked on Windows in Claude Code: the background run outlives the command that started it, and `stop` leaves no processes behind. Not yet checked in Antigravity.

The number of iterations comes from `max_iterations` in `config.yaml` (set from `budget.max_generations` when scaffolded with `--spec`). `start --iterations N` overrides it; use it only for a short trial run or for a helper's stint. OpenEvolve calls `evaluate_stage1` / `evaluate_stage2` when `cascade_evaluation` is true and runs `parallel_evaluations` candidates at once. Plain `python -m openevolve.cli ./evolve_workspace/initial_program.py ./evolve_workspace/evaluator.py --config ./evolve_workspace/config.yaml` still works when no one needs reports.

Before a Mode B run, adapt `config.yaml` too:
- `prompt.system_message` is the only task description the LLM gets. Rewrite it for the user's problem: the signature to keep, the rules `verify()` enforces, that randomness must be seeded, and that imports and helpers go inside the EVOLVE-BLOCK. Keep the whole file ASCII: OpenEvolve reads it with the locale encoding, so one Korean character breaks loading on Korean Windows.
- `enforce_evolve_blocks: true` undoes LLM edits outside the EVOLVE-BLOCK before evaluation (OpenEvolve 0.4+); `CHECK_OUTSIDE_BLOCK` stays as the second check.
- OpenEvolve's prompt shows a parent's `combined_score` but not its other metrics, and it drops non-numeric metrics when it merges cascade stages. So when OpenEvolve is the caller, `evaluate`, `evaluate_stage1` and `evaluate_stage2` return an `EvaluationResult` that also carries the insights as an artifact, which the next prompt shows under "Last Execution Output" (the weakest slice, or why a program failed). Keep `_for_caller()` if you rewrite them.
- Every result, failures included, must contain every `feature_dimensions` metric, or OpenEvolve drops it. The template's failures report `complexity` (code length) and `runtime_ms` 0.0.
- On Windows, run with `$env:PYTHONUTF8 = "1"`: OpenEvolve's log messages contain emoji that the console encoding cannot print, and UTF-8 mode also makes it read `config.yaml` as UTF-8.
- Prompt diversification: every LLM call fills the `{directive}` and `{reasoning}` slots of `prompts/diff_user.txt` (or `prompts/full_rewrite_user.txt` for full rewrites) with a random line from `prompt.template_variations` (the same directives as Mode A, plus "reason step by step" or "answer short"). Keep `use_template_stochasticity: true`, keep `prompts/` next to `config.yaml`, and keep the lines ASCII without curly braces. Adapt the directives to the user's problem if they want, in both `config.yaml` and `evolve_local.py`.
- `llm.models` lists each model with its own `api_base`, `api_key` and `weight`; each call picks one by weight. The Claude entry is commented out unless `llm.claude` was true at scaffold time. To switch it on later, follow the comment in `config.yaml` and ask the user to set `ANTHROPIC_API_KEY` in their environment; never write keys into files, and never switch it on without the user asking.

Checked with OpenEvolve 0.4.1 through full 8-iteration runs with a scripted stand-in LLM (`init_client` hook, no network, no key): worker processes on Windows, diffs, `enforce_evolve_blocks`, cascade, failures and artifacts in the prompt, every directive reaching the prompt with no slot left unfilled, the local-only and local + Claude ensembles, and `evolve_watch.py` end to end (background run, leap, plateau, progress, early-stopping `done`, `stop`, `--resume --helper agent` with questions answered through the manual queue and their children scored). Real runs on Windows: a Claude Code session as the agent helper (6 answers; an exact DP took the knapsack example from 0.987 to 1.0, held on the held-out split) and Ollama with qwen2.5-coder:1.5b on the CPU (diffs failed, which led to the full-rewrite default for small models and the `failing` report). Not yet run: a 7B+ local model through a whole run, and the Claude API. Option names in `config.yaml` can differ between OpenEvolve versions, so check them against the installed version.

## Reference repositories
- DeepMind results: `https://github.com/google-deepmind/alphaevolve_results`
- DeepMind problem repository: `https://github.com/google-deepmind/alphaevolve_repository_of_problems`
- Google Cloud sample: `https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud`
- OpenEvolve: `https://github.com/algorithmicsuperintelligence/openevolve`
