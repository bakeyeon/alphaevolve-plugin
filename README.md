# AlphaEvolve Plugin

[![Architecture diagram of bakeyeon/alphaevolve-plugin](https://gitdiagram.com/bakeyeon/alphaevolve-plugin/diagram.png)](https://gitdiagram.com/bakeyeon/alphaevolve-plugin?utm_source=readme&utm_medium=picture)

**English** | [한국어](README.ko.md)

An evolutionary algorithm discovery and code optimization plugin modeled on Google DeepMind's **AlphaEvolve** and the open-source **OpenEvolve**.
Works with Claude Code and Antigravity.

> **Beta.** This plugin is in early development and has not been fully tested yet. Check its results before you rely on them, and please [open an issue](https://github.com/bakeyeon/alphaevolve-plugin/issues) if something breaks.

## Install

**Claude Code**
```
/plugin marketplace add bakeyeon/alphaevolve-plugin
/plugin install alphaevolve@alphaevolve-plugin
```

**Antigravity**: add this repository as a plugin. It uses the root `plugin.json`.

## Features

1. **Agent-driven evolution loop (Mode A)**
   - No extra package or API key: the agent proposes mutations itself.
   - `evolve_local.py` scores each candidate and maintains `archive.json` and `best_program.py`.
   - Four commands: `init`, `sample`, `evaluate`, `status`.
2. **OpenEvolve CLI integration (Mode B)**
   - Scaffolds `initial_program.py`, `evaluator.py`, and `config.yaml` that work directly with `pip install openevolve`.
   - **Free by default**: the LLM is a local model served by Ollama (`qwen2.5-coder:7b`), so a run needs
     no API key and costs nothing. Claude can be mixed in as an option ("use Claude", "claude 30%" in
     the request, or `llm.claude` in `task_spec.json`); only those calls are billed.
   - **Runs in the background and reports**: `evolve_watch.py` starts OpenEvolve and wakes the agent for
     progress, a sudden leap (check it is not a cheat) or a plateau. At a plateau you decide whether to bring
     in help: the agent session writes some of the mutations itself (no API cost), or Claude does (billed).
3. **AlphaEvolve-style prompt diversification (Modes A and B)**
   - Each child gets a directive drawn at random (try a different algorithm, simplify, tune constants only,
     combine ideas, fix edge cases), so one parent is pushed in several directions instead of getting the
     same kind of edit every time. Mode B also varies "reason step by step" against "answer short".
4. **A trustworthy evaluator template**
   - Checks correctness against a reference solver (exact DP).
   - Tests on 40 seeded random instances plus edge cases, with a separate `--held-out` split for final verification.
   - Runs each candidate in its own process with a time limit and code-length cap (`MAX_CODE_CHARS`).
   - Keeps `combined_score` quality-only, so the same program always gets the same score. Runtime is recorded separately as a median.
5. **Private-data leak guard (`BLIND_MODE = True` by default)**
   - Strips exception messages, candidate `print`/`stderr` output, and raw data values from error reports, so error messages do not carry private corpus text or participant data into the cloud agent context.
   It closes one leak path; it does not make a project GDPR compliant on its own.

## Is this plugin right for my problem?

You do not need to be a programmer. You describe the problem in plain words; the agent writes the code,
the grading script, and runs the loop. What you bring is domain knowledge: what a good answer looks like
and which answers are not allowed.

**The idea in one picture.** Evolution here is "try many variations of a recipe, taste each one, keep
the best, repeat". It only works if tasting is automatic, fast, and fair. So ask three questions:

1. **Could a machine grade each attempt, like a multiple-choice exam rather than an essay?**
   The grading may only count, measure, and compare. No human judgment.
2. **Can the grading also check that an answer is allowed?** (No rule broken, same result as a
   trusted slow version.)
3. **Does grading one attempt take seconds, not hours?** Evolution needs tens to hundreds of attempts.

Three yes answers: this plugin fits. Any no: a simpler route is usually better.

### What "a machine can grade it" means

| Problem | How it is graded | Done by |
|---|---|---|
| Placing samples on 96-well plates | count replicate pairs that share a plate; 0 is perfect | counting |
| Booking shared instruments | add up every request's waiting time; lower is better | measuring |
| A slow preprocessing function | time it with a stopwatch, and check its output equals the original | measuring, comparing |
| A classification rule | count correct answers on 500 labeled examples | counting, comparing |
| Packing training batches | count the padding slots | counting |

Hard to grade by machine: "Is this figure pretty?", "Is this abstract persuasive?", "Is this hypothesis
new?" Different people give different scores, and the same person may score differently tomorrow.

**Test it: can the rule become code?** Ask the agent:
*"Write this grading rule as a Python function. Use only counting, measuring, and comparing: no AI
calls and no human judgment."* If it can, a machine can grade it. If the function needs a step like
"ask an AI" or "judge whether it is appropriate", it cannot. The evolution loop needs exactly this
script anyway, so this is the most direct test.

*Thought experiment:* imagine handing the rule to two research assistants. Would they always give the
same number? If not, the rule is still vague.

*Two agents as a warning sign:* you can give the same rule and the same example answers to two
separate agent sessions. If their scores differ, the rule is vague. If they match, that is not proof:
two copies of the same model think alike and can agree even on vague questions such as "is this
abstract persuasive?".

**Split a vague goal into countable parts.** "Is this a good experimental design?" cannot be graded as
it is, but its parts can: equal sample counts per condition (count the difference), controls spread
evenly across days (measure the imbalance), total cost within budget (compare).

You can ask an AI to "rate this from 1 to 10", but those scores wobble, and evolution tends to learn to
please the AI grader instead of solving the problem. Do not use it as the main score.

### Good fits: tasks

| Field | Problem in plain words | Score | Rule that must hold |
|---|---|---|---|
| Lab biology | Place samples on 96-well plates so replicates and controls are spread out | fewer constraint violations, better balance | every sample placed exactly once |
| Psychology | Order stimuli for each participant so no item is always early or late (counterbalancing) | position and order imbalance | every participant sees every item once |
| Any lab | Book shared instruments (sequencer, microscope) for many requests | total waiting time | no double booking, deadlines met |
| Linguistics, NLP | A text-cleaning or tokenizing function is too slow on a large corpus | run time on a fixed sample | output identical to the current function |
| Bioinformatics | A custom sequence-scoring function is the bottleneck of a pipeline | run time, memory | same scores as the original |
| Operations, logistics | Route field-survey visits or deliveries | total distance | every site visited, time windows kept |
| ML training | Pack variable-length sequences into batches with as little padding as possible | padding fraction, batches per epoch | every sequence used once, batch size limit |
| ML training | Speed up a data-preprocessing step or one custom layer | run time and peak memory on a fixed small input | same output as the reference |

**Large training code.** You cannot evolve a whole training run: one evaluation would take hours.
Instead, cut out the slow piece (a preprocessing step, a batching rule, one custom operation), give it a
fixed small input, and score its speed and memory in seconds while checking it still gives the same
result. The evaluator template measures run time; for memory, ask the agent to add a peak-memory
metric (for example with `tracemalloc`, or `torch.cuda.max_memory_allocated` on a GPU).
Then put the improved piece back into the full training code and confirm the gain there.

### Good fits: research experiments that look for a rule in data

Evolution can also search for an explanation: a small, readable program (a set of rules, a formula,
or a simple simulation) that reproduces your data. The program is the hypothesis, and you can read it.
One principle makes this work:

**Grade only on data the program has not seen.** Hold part of the data back, by time or by item, and
grade the program on that part alone. Otherwise evolution memorizes your data and the score means
nothing. A forecast cannot be graded against a future that has not happened, so pretend an earlier
year is "now" and grade the forecast against what really happened after it (this is called backtesting).

**Worked example: how language varieties diverge, and where they are heading.**
Turn the question into a gradable one. Two versions:

1. **Sound-change rules.** Data: older word forms and their attested forms in several dialects.
   Evolve: an ordered list of sound-change rules that turns the old forms into each dialect's forms.
   Grade: how many letters are wrong (edit distance) between predicted and attested forms, on words
   held back from training. Rule: only general sound rules, no per-word exceptions, so the program cannot
   simply store the answers. What you learn: a candidate rule order for each dialect, and the words that
   resist it, which may point to borrowing.
2. **Trends in variant use.** Data: how often each competing variant (for example two endings) appears
   per decade and region, from corpora or surveys. Evolve: a small model of change, such as a formula or a
   simulation of speakers who copy neighbors and prestige forms. Grade: fit on 1950 to 1990, predict 2000
   to 2020, and measure the error against what was observed. Then run the best model forward to project
   the trend.

| Field | Evolve | Grade on held-back data |
|---|---|---|
| Linguistics | a rule that guesses a speaker's dialect from a word list | accuracy on held-back speakers |
| Ecology | a population-growth rule with weather as input | error when predicting later years of counts |
| Epidemiology | a short-term case-forecasting rule | backtest error on past weeks |

Say these limits out loud in any write-up:
- **A good fit does not prove the cause.** Several different programs may fit equally well. Compare the
  top few, not only the winner, and judge them with your domain knowledge.
- **Little data means easy overfitting.** Keep the program small and the held-back data untouched.
- **Forecasts get less certain the further they go.** Report them as scenarios together with the
  backtest error, not as facts.

### How is this different from deep learning?

If you are new to computational linguistics or data science, the two can look similar from the outside
("feed data in, get a better predictor out"), but they produce completely different things:

| Question | Deep learning (neural networks, fine-tuning) | Code evolution (this plugin) |
|---|---|---|
| **What comes out at the end?** | A file of millions of numbers (weights). It predicts well, but you cannot read the numbers to see *why*. | `best_program.py`: a short Python function (rules, a formula, an ordering) that you can read line by line and put in a paper. |
| **How does it improve?** | By taking derivatives (gradients) of a smooth loss function and nudging weights. | By rewriting code and testing it. No derivatives needed, so discrete rules, orderings, and run time all work. |
| **How much data and hardware?** | Usually thousands to millions of examples and a GPU. Small datasets easily overfit. | Can run on a laptop CPU with a few hundred items—or zero data at all for scheduling and speed problems—as long as the code size is kept small. |
| **When should I use which?** | Meaning, acoustics, images, or open-ended text where no short rule exists. | When the hypothesis itself is an explicit rule order, formula, or heuristic, or when you want to speed up a slow piece of code. |

### Not needed: use something simpler

| Situation | Why evolution does not help | Use instead |
|---|---|---|
| A standard task with a known method (sorting, shortest path, linear regression, alignment) | Experts already found the best method | an existing library; ask the agent which one |
| Tuning a few numbers (learning rate, thresholds) | Searching numbers, not code | grid search or a tuner such as Optuna |
| Testing whether an effect is real (group A vs group B) | That is a statistics question, not a search | a standard statistical test |
| No automatic score (writing quality, figure design, "is this hypothesis interesting") | Nothing to compare attempts by | ask the agent directly, judge it yourself |
| Each evaluation takes minutes to hours (a full training run, an overnight simulation, a wet-lab experiment) | Hundreds of attempts would take weeks | shrink to a fast proxy problem first, or optimize by hand |
| The code is wrong or crashes | Evolution improves working code; it does not debug | ask the agent to fix the bug |
| A script you will run once | Saving seconds does not matter | the simplest version that works |

### Starting prompt: does it fit my research?

Not sure? Paste this into Claude Code (or any agent that can read web pages) and fill in the brackets.
It works whether or not the plugin is installed.

```text
Read https://github.com/bakeyeon/alphaevolve-plugin (the README and skills/alphaevolve/SKILL.md).
Then analyze whether any part of my research could use this plugin.

My research: [what you study, what data you have, what is slow, repetitive, or hard to decide]

Answer in this order:
1. Candidate parts: each piece of my work that could become a program to evolve.
2. For each part, the three-question check from the README (machine-gradable like a
   multiple-choice exam? can the grading check the rules? seconds per grading?), yes or no with a reason.
3. For each "yes": what the program would be, the score, the rules, and which data to hold back.
4. For each "no": why, and what I should use instead.
5. Your recommendation: the one best place to start, or "this plugin is not a good fit".
Use plain language; I am not a programmer. Do not write code yet.
```

Variations, used in place of the "My research" line:
- **You have code:** *"My analysis code is in [folder]. Find the slow parts and the hand-made rules or heuristics, then run the same check on each."*
- **You have a paper or draft:** *"My draft is [file]. Look at the methods section and run the same check on each step."*
- **Quick answer:** *"In three sentences, using the README's three-question check: would this plugin help with [task]?"*

### How a non-programmer starts

1. Describe the problem: *"I assign 300 samples to 96-well plates. Replicates of one sample must not
   share a plate, and each plate needs 4 controls. Make the plates as balanced as possible."*
2. The agent writes a simple, obviously correct version (L1) and a grading script.
3. **Check the grading script yourself.** Ask the agent to show a few example answers with their scores
   and rule checks, and ask whether the rule could be written as code. If a bad answer gets a good score, say so: the
   score is what evolution chases.
4. Run the Mode A loop and read `best_program.py` and the score history with the agent.

## Working with private or personal data (corpora, participant records)

Because AlphaEvolve separates **code generation** from **local evaluation**, the cloud agent only needs to see Python code and aggregate numeric scores, not your raw dataset.

To prevent accidental data leaks through crash tracebacks or debug prints, **`BLIND_MODE = True` is enabled by default** in `evaluator.py`:
- **Redacted crash reports**: If a candidate crashes (e.g., `KeyError('secret_word')` or `ValueError(raw_sentence)`), `BLIND_MODE` strips the exception message and raw `stderr`, returning only the exception type and line number (`KeyError at candidate.py:24 in solve`).
- **Silent stdout/stderr**: Anything a candidate prints is captured and discarded before results return to the agent.
- **Aggregate-only rule failures**: Constraint errors report only the instance index and rule name, never raw item values.

> **What `BLIND_MODE` does not do.** It closes one leak path: error messages. It does not make your
> project GDPR or IRB compliant. Under GDPR, pseudonymised data is still personal data, and your legal
> basis, data-use agreements and ethics approval still apply. Check with your data protection officer or ethics board.

**Four rules for GDPR / DSGVO / IRB-regulated datasets:**
1. **Pre-mask sensitive identifiers before loading the data.** Even when evaluating locally, always pseudonymise or mask personal identifiers (names, participant IDs, phone numbers, exact addresses, rare clinical/biographical details) into tokens such as `SPK_001`, `[NAME]`, or `[LOC]` before running any experiment.
2. **Give the agent a 3-row fake schema, not the real file.** Keep the real corpus outside the project folder, and put a 3-line synthetic file (`dummy_sample.tsv`) in the workspace so the agent knows the column format. A `permissions.deny` rule in `.claude/settings.json` is only a backup: blocking Read does not stop the agent from opening the file through Bash (`cat`, `python`).
3. **Keep `BLIND_MODE = True` in `evaluator.py`.** Have `evaluator.py` read the real local dataset path directly inside `_RUNNER` and return only aggregate numbers (`combined_score`, error counts by category).
4. **Need a fully offline setup?** Use Mode B (`openevolve`): its default LLM is already a local model (Ollama at `http://localhost:11434/v1`; LM Studio or vLLM work too, change `api_base` and the model name). Keep `llm.claude` off. Mode A always uses your cloud agent, so it is not offline.

## Recommended path: three levels, then evolve

1. **L1 baseline**: a direct, obviously correct implementation of the definition. It becomes the evaluator's reference.
2. **L2 clean**: a readable, practical algorithm.
3. **L3 optimized**: the best approach you can derive yourself.
4. **Evolve**: only when you want to search beyond L3. The problem needs a score that code can compute.

## Example prompts

- *"Evolve and optimize this algorithm AlphaEvolve-style."*
- *"Set up an AlphaEvolve / OpenEvolve evaluator and initial program for my optimization problem."*
- *"Evolve this function to maximize its heuristic score."*

## Describe the task in plain words: `task_spec.json`

Write what you want in one sentence, in Korean or English, and `task_spec.py` turns it into a
structured spec that the evaluator is built from:

```bash
python skills/alphaevolve/scripts/task_spec.py parse \
  "data/train.csv: raise accuracy and F1 60:40, no memorisation, pure python, held-out 20%" -o task_spec.json
python skills/alphaevolve/scripts/task_spec.py validate task_spec.json
python skills/alphaevolve/scripts/scaffold_evolve.py --target-dir ./evolve_workspace --spec task_spec.json
```

- **No AI in the parser.** It matches keywords, so the same sentence always gives the same JSON.
- **No `null`.** Every field has a value. What you did not say is filled with a default and listed in
  `auto_filled_defaults`; `evidence` shows which of your words set each other value; `review_notes`
  lists what still needs a decision. Read those three before you start.
- **One score.** `combined_score` is a weighted sum of your metrics, each mapped into [0, 1] first
  (correlations by `(x+1)/2`, error rates by `1-x`), so it is always "higher is better". A crashed
  program scores `failure_score` (-1.0), below every real answer.
- **A budget.** `budget` holds `max_generations` (default 50), `plateau_generations` (stop after that many
  children in a row without improvement, default 10), `concurrency` (default 4) and `cascade` (default on).
  `evolve_local.py` refuses to go past `max_generations`.
- **Warnings.** `validate` also lists `warnings`, for example more than five metrics (3–5 is the usual
  limit: with more, each weight is too small for the search to tell which one to improve).
- `scaffold_evolve.py --spec` writes the guards into the new `evaluator.py` (seeds, time limit, code-size
  cap, `BLIND_MODE`, failure score, forbidden imports, cascade) and the budget into `config.yaml`. The
  metric code itself is still written for your data, by you or the agent.

Recognised English phrases include metrics (`accuracy`, `directional accuracy`, `Spearman`, `Pearson`,
`F1`, `precision`, `recall`, `AUC`, `RMSE`, `MAE`, `error rate`), weights (`accuracy 0.6`, `60:40`,
`weights 0.6, 0.4`), `held-out 20%`, `timeout 30s`, `max 4000 chars`, `seed 42`, `group by group_id`,
`pure python`, `no sklearn/torch`, `no memorisation`, `no future leakage`, `IRB`/`GDPR` (keeps
`BLIND_MODE` on), `slice keys: region` (slice insights), `30 generations`, `concurrency 2`,
`patience 5`, and `cascade off`. Speed phrases (`faster`, `runtime`) keep `runtime_ms` as a
MAP-Elites feature instead of adding it to the score, because timings are noisy. (Korean equivalents
are also supported; see [README.ko.md](README.ko.md).)

## Layout
```
skills/alphaevolve/SKILL.md                     skill description and workflow
skills/alphaevolve/scripts/task_spec.py         plain-language request -> task_spec.json, and validation
skills/alphaevolve/scripts/scaffold_evolve.py   creates a workspace (never overwrites existing files)
skills/alphaevolve/scripts/templates/           initial_program.py, evaluator.py, config.yaml, evolve_local.py
tests/test_task_spec.py                         python -m unittest discover -s tests
```

## Local evolve code at a glance

In Mode A, three scripts share the work: `scaffold_evolve.py` creates the workspace once,
`evaluator.py` scores one program, and `evolve_local.py` keeps the history of every attempt and
decides which one is best. The agent writes new programs; these scripts only judge and record them.

**`task_spec.py`**
- `parse_prompt(prompt)`: turns a plain-language request into a zero-null spec, with
  `auto_filled_defaults`, `evidence` and `review_notes`.
- `validate_spec(spec)`: lists every problem in a spec (nulls, wrong types, weights not summing to 1,
  a failure score that is not below 0, a held-out seed equal to the evolution seed, a budget out of range).
- `spec_warnings(spec)`: what a valid spec allows but a person should look at (more than five metrics,
  a metric weighing under 0.05, a plateau limit that can never fire).

**`scaffold_evolve.py`**
- `scaffold(target_dir, task_name, spec)`: copies the four template files into a new workspace and creates
  `candidates/`. Skips files that already exist, so your edits are never overwritten. With `--spec`, it
  also copies `task_spec.json` and writes the spec's guards into the new `evaluator.py` and `config.yaml`.

**`evaluator.py`**
- `make_instances(seed, n)`: builds the test set, n seeded random problems plus fixed edge cases.
  The same seed means every candidate is tested on the same problems.
- `reference_solve(items, capacity)`: the trusted slow solver (exact DP) that gives the true optimum.
- `evaluate(program_path, held_out=False)`: rejects oversized programs (`MAX_CODE_CHARS`, to prevent
  lookup-table memorisation), runs the candidate in a separate process with a time limit, then runs the
  three stages below and returns metrics: `combined_score`, `valid`, `split`, `optimality_ratio`,
  `optimal_fraction`, `runtime_ms`, `complexity`, the per-slice `slice_*` scores and `insights`.
  Pass `held_out=True` (or `--held-out` on the CLI) to test on `HELD_OUT_SEED`, which is never touched
  during evolution. A rejected candidate gets `stage`: `static`, `run`, `validation`, `determinism` or
  `verification`.
- `evaluate_stage1(program_path)` / `evaluate_stage2(program_path)`: the cascade. Stage 1 scores a small
  subset (`CASCADE_QUICK_N` seeded problems plus the edge cases) and reports `cascade_stage: "quick"`;
  stage 2 is the full `evaluate`. OpenEvolve calls them when `cascade_evaluation` is true.
- `validate(cases, out)`: stage 1. Is the output well-formed? One answer per case, each a list of int
  indices, no NaN or inf. Answers are not cast, so `1.7` or `True` is reported instead of becoming `1`.
- `verify(cases, answers)`: stage 2. Does every answer obey the rules (indices in range and unique,
  capacity not exceeded)?
- `score(cases, answers)`: stage 3. Quality of each answer as value / optimum.
- `case_slices(items, capacity)` and `slice_report(...)`: label each case (here: size, how tight the
  capacity is) and report the mean quality per label. `insights` is a list of `{"label", "text"}`
  objects naming the weakest slices, for example
  `{"label": "weakest slice", "text": "size=small: quality 0.9729 vs 0.9868 overall, 10/13 optimal"}`.
  Other labels: `verification`, `optimality gap`, `privacy`, `cascade`, `balanced`, `<stage> failure`.
  Replace the labels for your problem. In `BLIND_MODE` slices smaller than `SLICE_MIN_COUNT` are hidden.
- `verify` in partial mode (`VERIFY_MODE = "partial"`, the default): a broken answer scores 0 on its
  instance and the rest still count, reported as `verification_pass_fraction` and an insight line.
  `"strict"` rejects the candidate on the first broken answer.
- Reward-hacking guards (each a knob, all on by default):
  - `_harness_violation(code)`: code outside the EVOLVE-BLOCK must match `initial_program.py`
    (`CHECK_OUTSIDE_BLOCK`; line endings and blank lines are ignored).
  - `_static_violation(code)`: reads the syntax tree and rejects `FORBIDDEN_IMPORTS`, dynamic imports
    (`__import__`, `importlib`, `exec`, `eval`) and, with `BLOCK_INTROSPECTION`, modules and names that
    can reach the evaluator or the file system (`sys._getframe`, `os`, `open`, `getattr`, `__dict__`...).
  - `CHECK_DETERMINISM`: repeats inside one run must agree, and a second run in a fresh process with
    another hash seed must give the same answers (`_run` does each run).
  - Optional AST parsimony / MDL guards (all off by default so the knapsack baseline is unchanged):
    `_ast_complexity(code)` counts `math_ops` and `branch_count` inside the EVOLVE-BLOCK, can cap them
    (`MAX_MATH_OPS`, `MAX_BRANCH_COUNT`), block literal lookup tables (`BLOCK_LITERAL_TABLES`), or apply
    a linear MDL penalty above `FREE_MATH_OPS` (`PARSIMONY_GAMMA`) with a `parsimony` insight line.
- `_fail(error, stage)`: the metrics for a rejected candidate (`FAILURE_SCORE`, `valid` 0, the stage
  that rejected it, and the reason).

**`evolve_local.py`** (commands)
- Optional `--track <name>` isolates `archive_<name>.json`, `best_program_<name>.py`, and
  `candidates_<name>/` in the same workspace for parallel experiments or ablations.
- `init` (`cmd_init`): scores `initial_program.py` as `gen_000` and starts a new `archive.json`.
- `sample` (`cmd_sample`): suggests parents to mutate next: the top scorers (exploit) plus up to two
  programs of different sizes (explore), so the search does not get stuck on one idea. Each comes with
  a `directive` drawn from `DIRECTIVES` (the same list as `config.yaml`) for its child to follow.
- `evaluate` (`cmd_evaluate`): copies a new candidate into `candidates/`, scores it, records it with
  its parent and rationale, and reports `delta_vs_parent` (positive means the change helped). A valid
  child more than 10x faster than the baseline gets `flags` (`_flags`, `FAST_FLAG_RATIO`): check it
  for cached answers before trusting the score. With cascade on, a child is scored on the stage-1 subset
  first and fully evaluated only if it reaches `CASCADE_RATIO` (0.9) x the best score
  (`_score_candidate`); a child stopped at stage 1 never becomes the best. Every result has `progress`
  against the spec's budget, with `stop_suggested` when the budget is used up or the score has plateaued.
- `status` (`cmd_status`): shows the best generation and a one-line history of all generations
  (`stage1_only` marks cascade stops), plus `directive_stats`: how often each directive was tried and
  beat its parent. Pass `--held-out` at the end of a run to include `held_out_metrics` for `best_program.py`.

**`evolve_watch.py`** (Mode B in the background)
- `start`: writes `openevolve_output/run_config.yaml` (`config.yaml` plus the evolution trace and any
  helper) and launches OpenEvolve in the background. `--resume` continues from the latest checkpoint;
  `--helper agent` sends `--helper-share` of the calls to the agent through OpenEvolve's manual mode,
  `--helper claude` to the Claude API.
- `watch`: waits and exits with one JSON report: `progress`, `leap` (code saved in `leaps/`), `plateau`,
  `question` (a call waiting for the agent) or `done`, each with what to do `next`.
- `answer --task ID --file reply.txt`, `status`, `stop`.

**`evolve_local.py`** (helpers)
- `load_evaluator(workspace)`: imports the workspace's own `evaluator.py`.
- `load_archive` / `save_archive`: read and write `archive.json`.
- `_update_best(workspace, archive)`: finds the highest-scoring valid, fully evaluated generation and copies it to
  `best_program.py`. Ties go to the earlier, usually simpler, program.

See [CHANGELOG.md](CHANGELOG.md) for release notes.

## Architecture Diagram
[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/bakeyeon/alphaevolve-plugin?utm_source=readme&utm_medium=badge)

```mermaid
%% Generated by https://gitdiagram.com/bakeyeon/alphaevolve-plugin
flowchart TD

subgraph group_intake_scaffolding["Intake and scaffolding"]
  node_skill["AlphaEvolve skill<br/>[SKILL.md]"]
  node_task_spec["Task spec parser<br/>[task_spec.py]"]
  node_scaffold["Workspace scaffolder<br/>[scaffold_evolve.py]"]
  node_config_yaml["OpenEvolve config<br/>[config.yaml]"]
end

subgraph group_mode_a_loop["Mode A agent loop"]
  node_evolve_local["Local evolution CLI<br/>[evolve_local.py]"]
  node_archive[("Archive and best<br/>[evolve_local.py]")]
  node_initial_program["Baseline candidate<br/>[initial_program.py]"]
end

subgraph group_mode_b_background["Mode B background run"]
  node_evolve_watch["Background watch runner<br/>[evolve_watch.py]"]
  node_mutation_prompts["Diversified mutation prompts"]
end

subgraph group_evaluation_core["Evaluation and guards"]
  node_evaluator["Candidate evaluator<br/>[evaluator.py]"]
  node_blind_guard["Blind-mode leak guard<br/>[evaluator.py]"]
end

node_user(("Problem owner"))
node_coding_agent(("Coding agent"))
node_openevolve_ext["OpenEvolve engine"]
node_ollama_local["Ollama local model"]
node_claude_api["Claude API helper"]

node_user -->|"describes problem"| node_coding_agent
node_coding_agent -.->|"invokes skill"| node_skill
node_coding_agent -->|"runs commands"| node_evolve_local
node_user -->|"parses prompt"| node_task_spec
node_scaffold -->|"reads spec"| node_task_spec
node_scaffold -->|"writes knobs"| node_evaluator
node_scaffold -->|"writes budget"| node_config_yaml
node_scaffold -->|"creates template"| node_evolve_local
node_scaffold -->|"creates template"| node_evolve_watch
node_scaffold -->|"creates baseline"| node_initial_program
node_scaffold -->|"creates prompts"| node_mutation_prompts
node_evolve_local -->|"calls evaluate"| node_evaluator
node_evolve_local -->|"updates archive"| node_archive
node_evolve_local -->|"returns parents"| node_coding_agent
node_evolve_watch -->|"starts background"| node_openevolve_ext
node_evolve_watch -->|"reads config"| node_config_yaml
node_evolve_watch -->|"reports events"| node_coding_agent
node_evolve_watch -.->|"configures helper"| node_claude_api
node_openevolve_ext -->|"calls evaluate"| node_evaluator
node_openevolve_ext -.->|"uses prompts"| node_mutation_prompts
node_openevolve_ext -.->|"calls local model"| node_ollama_local
node_openevolve_ext -.->|"calls Claude model"| node_claude_api
node_evaluator -->|"runs candidate"| node_initial_program
node_evaluator -->|"applies blind mode"| node_blind_guard

click node_skill "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/SKILL.md"
click node_task_spec "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/task_spec.py"
click node_scaffold "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/scaffold_evolve.py"
click node_config_yaml "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/config.yaml"
click node_evolve_local "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evolve_local.py"
click node_archive "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evolve_local.py"
click node_initial_program "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/initial_program.py"
click node_evolve_watch "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evolve_watch.py"
click node_mutation_prompts "https://github.com/bakeyeon/alphaevolve-plugin/tree/main/skills/alphaevolve/scripts/templates/prompts"
click node_evaluator "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evaluator.py"
click node_blind_guard "https://github.com/bakeyeon/alphaevolve-plugin/blob/main/skills/alphaevolve/scripts/templates/evaluator.py"

classDef toneNeutral fill:#f8fafc,stroke:#334155,stroke-width:1.5px,color:#0f172a
classDef toneBlue fill:#dbeafe,stroke:#2563eb,stroke-width:1.5px,color:#172554
classDef toneAmber fill:#fef3c7,stroke:#d97706,stroke-width:1.5px,color:#78350f
classDef toneMint fill:#dcfce7,stroke:#16a34a,stroke-width:1.5px,color:#14532d
classDef toneRose fill:#ffe4e6,stroke:#e11d48,stroke-width:1.5px,color:#881337
classDef toneIndigo fill:#e0e7ff,stroke:#4f46e5,stroke-width:1.5px,color:#312e81
classDef toneTeal fill:#ccfbf1,stroke:#0f766e,stroke-width:1.5px,color:#134e4a
class node_skill,node_task_spec,node_scaffold,node_config_yaml toneBlue
class node_evolve_local,node_archive,node_initial_program toneAmber
class node_evolve_watch,node_mutation_prompts,node_claude_api toneMint
class node_evaluator,node_blind_guard toneRose
class node_user,node_coding_agent,node_openevolve_ext,node_ollama_local toneIndigo
```

## Citation

If you use this plugin in academic work, you can cite it as:

```bibtex
@misc{park2026alphaevolveplugin,
  author       = {Park, Kai},
  title        = {{alphaevolve-plugin}: A Lightweight, Local-First {AlphaEvolve}-Style Evolutionary Coding Plugin for Coding Agents},
  year         = {2026},
  howpublished = {\url{https://github.com/bakeyeon/alphaevolve-plugin}},
  note         = {Version 1.8.0}
}
```

Please also cite the original AlphaEvolve paper ([Novikov et al., 2025](https://arxiv.org/abs/2506.13131)) when referencing the underlying evolutionary coding paradigm.

## Acknowledgements

- Inspired by the evolutionary coding agent architecture introduced in **Google DeepMind's AlphaEvolve** paper (*[AlphaEvolve: A coding agent for scientific and algorithmic discovery](https://arxiv.org/abs/2506.13131)*, Novikov et al., 2025; [blog post](https://deepmind.google/blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/), [`alphaevolve_results`](https://github.com/google-deepmind/alphaevolve_results)).
- For Google Cloud's official AlphaEvolve reference implementation and samples, see **[`Google-Cloud-AI/alphaevolve-on-googlecloud`](https://github.com/Google-Cloud-AI/alphaevolve-on-googlecloud)**.
- Workspace templates (`# EVOLVE-BLOCK`, `evaluator.py`, `config.yaml`) are designed to interoperate with **[OpenEvolve](https://github.com/algorithmicsuperintelligence/openevolve)** by Algorithmic SuperIntelligence Labs.
- Built for use with **[Google Antigravity](https://antigravity.google)** and **[Claude Code](https://code.claude.com/docs/en/overview)**.

> *Disclaimer: This is an independent community plugin and is not affiliated with or endorsed by Google DeepMind. Released completely free and open-source under the [MIT License](LICENSE) with no plans for monetization.*
