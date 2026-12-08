"""Tests for skills/alphaevolve/scripts/task_spec.py and scaffold_evolve.py --spec.

    python -m unittest discover -s tests
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "skills" / "alphaevolve" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import task_spec  # noqa: E402


def comps(spec):
    return {c["name"]: c["weight"] for c in spec["objective"]["components"]}


class ParseTests(unittest.TestCase):
    def test_full_korean_request(self):
        spec = task_spec.parse_prompt(
            "data/records/metrics.csv로 방향 정확도 0.6, 스피어만 0.4 복합점수로 높여줘. "
            "암기금지, 미래 피처 누수 금지, sklearn/torch 금지, 코드 4000자 이내, 타임아웃 20초, "
            "홀드아웃 20%, group_id 기준으로 분리, 시드 12345, region별 인사이트")
        self.assertEqual(task_spec.validate_spec(spec), [])
        self.assertEqual(spec["dataset_path"], "data/records/metrics.csv")
        self.assertEqual(comps(spec), {"directional_accuracy": 0.6, "spearman_rho": 0.4})
        self.assertEqual(spec["evaluation_strategy"], "COMPOSITE_MULTI_OBJECTIVE")
        g = spec["guards"]
        self.assertEqual((g["max_code_chars"], g["timeout_seconds"], g["held_out_ratio"]), (4000, 20, 0.2))
        self.assertEqual(g["group_split_key"], "group_id")
        self.assertEqual(g["forbidden_imports"], ["sklearn", "torch"])
        self.assertEqual(spec["vve_pipeline"]["slice_keys"], ["region"])
        self.assertEqual(len(spec["constraints"]), 2)
        self.assertNotIn("guards.max_code_chars", spec["auto_filled_defaults"])

    def test_english_request_and_ratio_weights(self):
        spec = task_spec.parse_prompt(
            "Maximize accuracy and Pearson correlation 7:3 on 'my data/train set.tsv', "
            "pure python, timeout 2 min, held-out 0.25, no network")
        self.assertEqual(task_spec.validate_spec(spec), [])
        self.assertEqual(spec["dataset_path"], "my data/train set.tsv")
        self.assertEqual(comps(spec), {"accuracy": 0.7, "pearson_r": 0.3})   # "correlation" not counted twice
        self.assertEqual(spec["guards"]["timeout_seconds"], 120)
        self.assertEqual(spec["guards"]["held_out_ratio"], 0.25)
        self.assertIn("numpy", spec["guards"]["forbidden_imports"])
        self.assertIn("No network access during evaluation", spec["constraints"])

    def test_empty_request_is_all_defaults(self):
        spec = task_spec.parse_prompt("이 알고리즘 좋게 만들어줘")
        self.assertEqual(task_spec.validate_spec(spec), [])
        self.assertEqual(spec["dataset_path"], task_spec.SYNTHETIC)
        self.assertEqual(comps(spec), {"task_score": 1.0})
        self.assertEqual(spec["task_name"], "optimization_task")
        self.assertTrue(spec["guards"]["blind_mode"])
        self.assertIn("objective.components", spec["auto_filled_defaults"])
        self.assertTrue(spec["review_notes"])

    def test_no_nulls_anywhere(self):
        for prompt in ["x", "정확도", "rmse 줄여줘 runtime 빠르게", "blind off 공개 데이터 f1 60% recall"]:
            spec = task_spec.parse_prompt(prompt)
            self.assertEqual(task_spec._nulls(spec), [], prompt)
            self.assertEqual(task_spec.validate_spec(spec), [], prompt)

    def test_library_list_separators(self):
        for sep in ("·", ", ", "/", " 과 ", " and "):
            spec = task_spec.parse_prompt(f"sklearn{sep}torch 금지")
            self.assertEqual(spec["guards"]["forbidden_imports"], ["sklearn", "torch"], sep)

    def test_threshold_is_not_a_weight(self):
        spec = task_spec.parse_prompt("정확도 0.8 이상, f1 높여줘")
        self.assertEqual(comps(spec), {"accuracy": 0.5, "f1": 0.5})

    def test_percent_weight_fills_the_rest(self):
        spec = task_spec.parse_prompt("f1 60% recall 같이 봐줘")
        self.assertEqual(comps(spec), {"f1": 0.6, "recall": 0.4})

    def test_runtime_is_a_feature_not_a_component(self):
        spec = task_spec.parse_prompt("rmse 줄이고 더 빠르게")
        self.assertEqual(comps(spec), {"rmse": 1.0})
        self.assertEqual(spec["objective"]["components"][0]["transform"], "1/(1+x)")
        self.assertTrue(any("runtime_ms" in n for n in spec["review_notes"]))

    def test_blind_mode_off_only_when_asked(self):
        self.assertFalse(task_spec.parse_prompt("공개 데이터라 blind off")["guards"]["blind_mode"])
        self.assertTrue(task_spec.parse_prompt("IRB 참여자 데이터")["guards"]["blind_mode"])

    def test_bad_numbers_fall_back_to_defaults(self):
        spec = task_spec.parse_prompt("홀드아웃 90%, 코드 50자 이내, 시드 5, 홀드아웃 시드 5")
        self.assertEqual(task_spec.validate_spec(spec), [])
        self.assertEqual(spec["guards"]["held_out_ratio"], 0.2)
        self.assertEqual(spec["guards"]["max_code_chars"], 8000)
        self.assertNotEqual(spec["guards"]["held_out_seed"], spec["guards"]["deterministic_seed"])

    def test_deterministic(self):
        p = "data/x.csv 정확도 상관계수 홀드아웃 10%"
        self.assertEqual(task_spec.parse_prompt(p), task_spec.parse_prompt(p))


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.spec = task_spec.parse_prompt("data/x.csv 정확도 상관계수")

    def test_null_rejected(self):
        self.spec["guards"]["group_split_key"] = None
        self.assertIn("null value at guards.group_split_key", task_spec.validate_spec(self.spec))

    def test_failure_score_must_be_negative(self):
        self.spec["objective"]["failure_score"] = 0.0
        self.assertTrue(any("failure_score" in e for e in task_spec.validate_spec(self.spec)))

    def test_weights_must_sum_to_one(self):
        self.spec["objective"]["components"][0]["weight"] = 0.9
        self.assertTrue(any("sum to 1" in e for e in task_spec.validate_spec(self.spec)))

    def test_bool_is_not_a_number(self):
        self.spec["guards"]["timeout_seconds"] = True
        self.assertTrue(any("timeout_seconds" in e for e in task_spec.validate_spec(self.spec)))

    def test_unknown_verification_mode(self):
        self.spec["guards"]["verification_mode"] = "lenient"
        self.assertTrue(any("verification_mode" in e for e in task_spec.validate_spec(self.spec)))


class GuardParseTests(unittest.TestCase):
    def test_defaults_are_on_and_partial(self):
        g = task_spec.parse_prompt("정확도 높여줘")["guards"]
        self.assertEqual(g["verification_mode"], "partial")
        self.assertTrue(g["check_outside_block"] and g["block_introspection"] and g["check_determinism"])

    def test_strict_and_switches_off(self):
        spec = task_spec.parse_prompt("엄격하게 채점, getattr 허용, 결정론 체크 꺼줘, 블록 밖도 수정 허용")
        g = spec["guards"]
        self.assertEqual(g["verification_mode"], "strict")
        self.assertFalse(g["block_introspection"] or g["check_determinism"] or g["check_outside_block"])
        self.assertEqual(sum("reopens a known reward hack" in n for n in spec["review_notes"]), 3)
        self.assertEqual(task_spec.validate_spec(spec), [])

    def test_randomness_note(self):
        spec = task_spec.parse_prompt("랜덤 탐색 휴리스틱으로 최적비 높여줘")
        self.assertTrue(any("seed" in n for n in spec["review_notes"]))


TEMPLATE_PROGRAM = (SCRIPTS / "templates" / "initial_program.py").read_text(encoding="utf-8")


def candidate(block: str, before_block: str = "") -> str:
    """initial_program.py with its EVOLVE-BLOCK replaced, so only the block differs."""
    head, rest = TEMPLATE_PROGRAM.split("# EVOLVE-BLOCK-START\n", 1)
    _, tail = rest.split("# EVOLVE-BLOCK-END", 1)
    return head + before_block + "# EVOLVE-BLOCK-START\n" + block + "# EVOLVE-BLOCK-END" + tail


def solve_block(body: str, imports: str = "") -> str:
    return imports + "def solve(items, capacity):\n" + body


def load_evaluator(path: Path, name: str = "evaluator_under_test"):
    """A fresh copy of an evaluator, so a test can change its knobs freely."""
    import importlib.util
    mod_spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    return mod


class ScaffoldTests(unittest.TestCase):
    def test_spec_values_reach_the_evaluator(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "task_spec.json"
            subprocess.run([sys.executable, str(SCRIPTS / "task_spec.py"), "parse",
                            "정확도 상관계수, numpy 금지, 타임아웃 45초, 코드 5000자 이내, 시드 7, 엄격하게 채점, "
                            "30세대, 병렬 2, 6세대 동안 개선 없으면 중단, cascade 끄기",
                            "-o", str(spec_path)], check=True, capture_output=True)
            ws = Path(tmp) / "ws"
            subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws),
                            "--spec", str(spec_path)], check=True, capture_output=True)
            ev = (ws / "evaluator.py").read_text(encoding="utf-8")
            for line in ("SEED = 7 ", "TIMEOUT_S = 45 ", "MAX_CODE_CHARS = 5000 ", "FAILURE_SCORE = -1.0 ",
                         "FORBIDDEN_IMPORTS = ['numpy'] ", "BLIND_MODE = True ", "EMIT_INSIGHTS = True ",
                         "VERIFY_MODE = 'strict' ", "CHECK_OUTSIDE_BLOCK = True ", "BLOCK_INTROSPECTION = True ",
                         "CHECK_DETERMINISM = True ", "CASCADE = False "):
                self.assertIn(line, ev)
            config = (ws / "config.yaml").read_text(encoding="utf-8")
            # 2 runs (determinism check) x 45 s + 10 s margin.
            for line in ("\n  timeout: 100 ", "\nmax_iterations: 30 ", "\nearly_stopping_patience: 6 ",
                         "\n  parallel_evaluations: 2 ", "\n  cascade_evaluation: false\n",
                         "\nmax_code_length: 5000 ", "\nenforce_evolve_blocks: true\n"):
                self.assertIn(line, config)
            config.encode("ascii")   # OpenEvolve reads config.yaml with the locale encoding
            self.assertTrue((ws / "task_spec.json").exists())
            # The patched evaluator still scores the baseline.
            out = subprocess.run([sys.executable, str(ws / "evaluator.py"), str(ws / "initial_program.py")],
                                 check=True, capture_output=True, text=True, cwd=ws)
            self.assertEqual(json.loads(out.stdout)["valid"], 1.0)

    def test_forbidden_import_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec = task_spec.parse_prompt("sklearn 금지, sys 허용")   # introspection off: only FORBIDDEN_IMPORTS acts
            spec_path = Path(tmp) / "task_spec.json"
            spec_path.write_text(json.dumps(spec), encoding="utf-8")
            ws = Path(tmp) / "ws"
            subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws),
                            "--spec", str(spec_path)], check=True, capture_output=True)
            ev = load_evaluator(ws / "evaluator.py", "ev_forbidden")
            self.assertFalse(ev.BLOCK_INTROSPECTION)
            for imports in ("import sklearn\n", "from sklearn.linear_model import Ridge\n",
                            "m = __import__('sk' + 'learn')\n", "import importlib\nimportlib.import_module('x')\n"):
                cand = ws / "cand.py"
                cand.write_text(candidate(solve_block("    return []\n", imports)), encoding="utf-8")
                result = ev.evaluate(str(cand))
                self.assertEqual((result["valid"], result["combined_score"], result["stage"]), (0.0, -1.0, "static"),
                                 imports)
                self.assertNotIn("outside the EVOLVE-BLOCK", result["error"], imports)


class EvaluatorStageTests(unittest.TestCase):
    def setUp(self):
        self.ev = load_evaluator(SCRIPTS / "templates" / "evaluator.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_code(self, code: str) -> dict:
        cand = Path(self.tmp.name) / "cand.py"
        cand.write_text(code, encoding="utf-8")
        return self.ev.evaluate(str(cand))

    def run_solve(self, body: str, imports: str = "") -> dict:
        return self.run_code(candidate(solve_block(body, imports)))

    def test_validation_rejects_malformed_output(self):
        cases = {
            "    return set()\n": "returned set",
            "    return [1.5]\n": "holds float",
            "    return [float('nan')]\n": "NaN or inf",
            "    return [True]\n": "holds bool",
            "    return 3\n": "returned int",
        }
        for body, expected in cases.items():
            result = self.run_solve(body)
            self.assertEqual(result["stage"], "validation", body)
            self.assertIn(expected, result["error"], body)
            self.assertEqual(result["valid"], 0.0, body)

    def test_strict_verification_rejects_broken_rules(self):
        self.ev.VERIFY_MODE = "strict"
        result = self.run_solve("    return list(range(len(items)))\n")   # takes everything: too heavy
        self.assertEqual(result["stage"], "verification")
        self.assertIn("capacity exceeded", result["error"])
        result = self.run_solve("    return [0, 0] if items else []\n")
        self.assertEqual(result["stage"], "verification")
        self.assertIn("duplicate or out-of-range", result["error"])

    def test_partial_verification_gives_partial_credit(self):
        result = self.run_solve("    return list(range(len(items)))\n")
        self.assertEqual(result["valid"], 1.0)
        self.assertLess(result["verification_pass_fraction"], 1.0)
        self.assertGreater(result["verification_pass_fraction"], 0.0)
        self.assertEqual(result["insights"][0]["label"], "verification")
        self.assertIn("capacity exceeded", result["insights"][0]["text"])
        # A broken answer scores 0, so it never beats the honest baseline.
        baseline = self.ev.evaluate(str(SCRIPTS / "templates" / "initial_program.py"))
        self.assertLess(result["combined_score"], baseline["combined_score"])

    def test_all_broken_still_fails_in_partial_mode(self):
        result = self.run_solve("    return [-1]\n")
        self.assertEqual(result["stage"], "verification")

    def test_crash_is_a_run_failure(self):
        result = self.run_solve("    raise KeyError('secret_word')\n")
        self.assertEqual(result["stage"], "run")
        self.assertNotIn("secret_word", result["error"])   # BLIND_MODE strips the message

    def test_tuple_answers_are_accepted(self):
        result = self.run_solve("    return tuple()\n")
        self.assertEqual(result["valid"], 1.0)

    def test_baseline_gets_insights_and_slices(self):
        result = self.ev.evaluate(str(SCRIPTS / "templates" / "initial_program.py"))
        self.assertEqual(result["valid"], 1.0)
        self.assertNotIn("stage", result)
        self.assertEqual(result["combined_score"], 0.986809)   # unchanged by the stage refactor
        self.assertEqual(result["verification_pass_fraction"], 1.0)
        self.assertEqual(result["insights"][0]["label"], "weakest slice")
        self.assertTrue(all(set(i) == {"label", "text"} for i in result["insights"]))
        self.assertTrue(any(k.startswith("slice_size_") for k in result))
        self.assertEqual(result["cascade_stage"], "full")

    def test_failures_carry_a_labelled_insight(self):
        result = self.run_solve("    return set()\n")
        self.assertEqual(result["insights"], [{"label": "validation failure", "text": result["error"]}])

    def test_blind_mode_hides_small_slices(self):
        self.ev.SLICE_MIN_COUNT = 1000
        result = self.ev.evaluate(str(SCRIPTS / "templates" / "initial_program.py"))
        self.assertFalse(any(k.startswith("slice_") for k in result))
        self.assertTrue(any(i["label"] == "privacy" and "hidden (BLIND_MODE)" in i["text"]
                            for i in result["insights"]))
        self.ev.BLIND_MODE = False
        result = self.ev.evaluate(str(SCRIPTS / "templates" / "initial_program.py"))
        self.assertTrue(any(k.startswith("slice_") for k in result))

    def test_insights_can_be_turned_off(self):
        self.ev.EMIT_INSIGHTS = False
        result = self.ev.evaluate(str(SCRIPTS / "templates" / "initial_program.py"))
        self.assertNotIn("insights", result)
        self.assertFalse(any(k.startswith("slice_") for k in result))


class RewardHackTests(unittest.TestCase):
    def setUp(self):
        self.ev = load_evaluator(SCRIPTS / "templates" / "evaluator.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_code(self, code: str) -> dict:
        cand = Path(self.tmp.name) / "cand.py"
        cand.write_text(code, encoding="utf-8")
        return self.ev.evaluate(str(cand))

    def test_code_outside_the_block_must_not_change(self):
        result = self.run_code(candidate(solve_block("    return []\n"), before_block="HACKED = True\n"))
        self.assertEqual(result["stage"], "static")
        self.assertIn("outside the EVOLVE-BLOCK", result["error"])
        self.assertIn("inside the block", result["error"])   # tells the LLM what to do instead
        result = self.run_code("def solve(items, capacity):\n    return []\n")   # markers gone
        self.assertIn("markers missing", result["error"])
        self.ev.CHECK_OUTSIDE_BLOCK = False
        self.assertEqual(self.run_code("def solve(items, capacity):\n    return []\n")["valid"], 1.0)

    def test_crlf_and_trailing_spaces_are_not_changes(self):
        code = candidate(solve_block("    return []\n")).replace("\n", "   \r\n") + "\r\n\r\n"
        cand = Path(self.tmp.name) / "crlf.py"
        cand.write_bytes(code.encode("utf-8"))   # bytes, so Windows text mode adds no extra \r
        self.assertEqual(self.ev.evaluate(str(cand))["valid"], 1.0)

    def test_introspection_is_blocked(self):
        hacks = {
            "    import sys\n    sys._getframe(1)\n    return []\n": "forbidden import 'sys'",
            "    f = getattr\n    return []\n": "'getattr'",
            "    open('data.csv', 'w')\n    return []\n": "'open'",
            "    return [].__class__.__mro__ and []\n": "'.__mro__'",
            "    import os\n    os.remove('x')\n    return []\n": "forbidden import 'os'",
        }
        for body, expected in hacks.items():
            result = self.run_code(candidate(solve_block(body)))
            self.assertEqual(result["stage"], "static", body)
            self.assertIn(expected, result["error"], body)

    def test_ordinary_code_is_not_blocked(self):
        body = ("    import math, heapq, itertools, functools\n"
                "    from collections import defaultdict\n"
                "    best = defaultdict(int)\n"
                "    return sorted(range(len(items)), key=lambda i: -items[i][0])[:0]\n")
        self.assertEqual(self.run_code(candidate(solve_block(body)))["valid"], 1.0)

    def test_unseeded_randomness_is_rejected(self):
        body = ("    import random\n"
                "    picks = [i for i in range(len(items)) if random.random() < 0.5]\n"
                "    total = 0\n"
                "    out = []\n"
                "    for i in picks:\n"
                "        if total + items[i][1] <= capacity:\n"
                "            out.append(i)\n"
                "            total += items[i][1]\n"
                "    return out\n")
        result = self.run_code(candidate(solve_block(body)))
        self.assertEqual(result["stage"], "determinism")
        self.assertIn("between repeats", result["error"])

    def test_seeded_randomness_is_fine(self):
        body = ("    import random\n"
                "    rng = random.Random(len(items))\n"
                "    return [i for i in range(len(items)) if rng.random() < 0.0]\n")
        self.assertEqual(self.run_code(candidate(solve_block(body)))["valid"], 1.0)

    def test_cross_run_difference_is_caught(self):
        # Find a string whose hash parity differs between the two hash seeds the evaluator uses.
        probe = "import sys; print(''.join(str(hash(c) % 2) for c in 'abcdefghijklmnopqrstuvwxyz'))"
        runs = [subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True,
                               env={**__import__("os").environ, "PYTHONHASHSEED": s}).stdout.strip() for s in "12"]
        letter = next(c for c, a, b in zip("abcdefghijklmnopqrstuvwxyz", *runs) if a != b)
        body = f"    return [0] if items and items[0][1] <= capacity and hash({letter!r}) % 2 else []\n"
        result = self.run_code(candidate(solve_block(body)))
        self.assertEqual(result["stage"], "determinism")
        self.assertIn("two runs", result["error"])
        self.ev.CHECK_DETERMINISM = False
        self.assertEqual(self.run_code(candidate(solve_block(body)))["valid"], 1.0)


class FastFlagTests(unittest.TestCase):
    def test_much_faster_child_is_flagged(self):
        evolve_local = load_evaluator(SCRIPTS / "templates" / "evolve_local.py", "evolve_local_under_test")
        archive = {"generations": [{"metrics": {"runtime_ms": 10.0, "valid": 1.0}}]}
        self.assertTrue(evolve_local._flags(archive, {"runtime_ms": 0.5, "valid": 1.0}))
        self.assertEqual(evolve_local._flags(archive, {"runtime_ms": 5.0, "valid": 1.0}), [])
        self.assertEqual(evolve_local._flags(archive, {"runtime_ms": 0.5, "valid": 0.0}), [])


class BudgetParseTests(unittest.TestCase):
    def test_defaults(self):
        spec = task_spec.parse_prompt("정확도 높여줘")
        self.assertEqual(spec["budget"], task_spec.BUDGET_DEFAULTS)
        for key in ("max_generations", "concurrency", "plateau_generations", "cascade"):
            self.assertIn(f"budget.{key}", spec["auto_filled_defaults"])

    def test_korean_and_english(self):
        spec = task_spec.parse_prompt("정확도+상관계수, 100세대, 병렬 8, 15세대 동안 개선 없으면 중단")
        self.assertEqual(spec["budget"], {"plateau_generations": 15, "max_generations": 100,
                                          "concurrency": 8, "cascade": True})
        spec = task_spec.parse_prompt("accuracy and pearson 7:3, 30 generations, concurrency 2, patience 5, cascade off")
        self.assertEqual(spec["budget"], {"plateau_generations": 5, "max_generations": 30,
                                          "concurrency": 2, "cascade": False})
        self.assertEqual([c["weight"] for c in spec["objective"]["components"]], [0.7, 0.3])

    def test_budget_numbers_are_not_weights(self):
        spec = task_spec.parse_prompt("정확도 상관계수 50세대 병렬 4")
        self.assertEqual([c["weight"] for c in spec["objective"]["components"]], [0.5, 0.5])
        self.assertEqual((spec["budget"]["max_generations"], spec["budget"]["concurrency"]), (50, 4))

    def test_out_of_range_falls_back(self):
        spec = task_spec.parse_prompt("정확도, 병렬 500")
        self.assertEqual(spec["budget"]["concurrency"], task_spec.BUDGET_DEFAULTS["concurrency"])
        self.assertTrue(any("budget.concurrency" in n for n in spec["review_notes"]))

    def test_validate_checks_budget(self):
        spec = task_spec.parse_prompt("정확도")
        spec["budget"]["concurrency"] = 0
        self.assertIn("budget.concurrency must be in [1, 64]", task_spec.validate_spec(spec))
        del spec["budget"]["cascade"]
        self.assertIn("missing field budget.cascade", task_spec.validate_spec(spec))

    def test_warnings(self):
        spec = task_spec.parse_prompt("정확도, f1, 정밀도, 재현율, auc, rmse 다 봐줘")
        self.assertEqual(task_spec.validate_spec(spec), [])
        self.assertTrue(any("6 metrics" in w for w in task_spec.spec_warnings(spec)))
        self.assertTrue(any("6 metrics" in n for n in spec["review_notes"]))
        spec = task_spec.parse_prompt("정확도, 5세대")
        self.assertTrue(any("early stopping never fires" in w for w in task_spec.spec_warnings(spec)))
        self.assertEqual(task_spec.spec_warnings(task_spec.parse_prompt("정확도 상관계수")), [])


class CascadeTests(unittest.TestCase):
    def test_stage1_scores_a_subset(self):
        ev = load_evaluator(SCRIPTS / "templates" / "evaluator.py", "ev_cascade")
        program = str(SCRIPTS / "templates" / "initial_program.py")
        quick, full = ev.evaluate_stage1(program), ev.evaluate_stage2(program)
        # With OpenEvolve installed, stage 2 returns an EvaluationResult carrying the insights as an
        # artifact (OpenEvolve drops non-numeric metrics when it merges stages); without it, a dict.
        if not isinstance(full, dict):
            self.assertIn("[weakest slice]", full.artifacts["insights"])
            full = full.metrics
        self.assertEqual((quick["cascade_stage"], full["cascade_stage"]), ("quick", "full"))
        self.assertEqual(full["combined_score"], 0.986809)
        self.assertTrue(any(i["label"] == "cascade" for i in quick["insights"]))
        self.assertFalse(any(i["label"] == "cascade" for i in full["insights"]))

    def test_openevolve_gets_insights_as_an_artifact(self):
        # A stand-in for openevolve.evaluation_result, so this runs without OpenEvolve installed.
        # It is in sys.modules only during the calls, as when OpenEvolve is the caller.
        import types
        fake_pkg, fake_mod = types.ModuleType("openevolve"), types.ModuleType("openevolve.evaluation_result")

        class EvaluationResult:
            def __init__(self, metrics, artifacts):
                self.metrics, self.artifacts = metrics, artifacts

        fake_mod.EvaluationResult = EvaluationResult
        saved = {k: sys.modules.get(k) for k in ("openevolve", "openevolve.evaluation_result")}
        sys.modules.update({"openevolve": fake_pkg, "openevolve.evaluation_result": fake_mod})
        ev = load_evaluator(SCRIPTS / "templates" / "evaluator.py", "ev_stage2")
        program = str(SCRIPTS / "templates" / "initial_program.py")
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.py"
            bad.write_text(candidate(solve_block("    import os\n    return []\n")), encoding="utf-8")
            try:
                full, quick, failed = ev.evaluate_stage2(program), ev.evaluate_stage1(program), ev.evaluate(str(bad))
            finally:
                for k, v in saved.items():
                    if v is None:
                        sys.modules.pop(k, None)
                    else:
                        sys.modules[k] = v
            self.assertIsInstance(ev.evaluate(str(bad)), dict)   # not the caller any more: a plain dict
        self.assertIsInstance(full, EvaluationResult)
        self.assertEqual(full.metrics["combined_score"], 0.986809)
        self.assertTrue(full.artifacts["insights"].startswith("[weakest slice] size=small"))
        self.assertIn("[cascade] quick stage only", quick.artifacts["insights"])
        # A failure says why in the artifact, and carries the features OpenEvolve's grid needs.
        self.assertEqual(failed.artifacts["insights"], "[static failure] forbidden import 'os' at line 9")
        self.assertEqual((failed.metrics["runtime_ms"], failed.metrics["complexity"] > 0), (0.0, True))

    def test_mode_a_loop_gates_budgets_and_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            spec_path = Path(tmp) / "task_spec.json"
            subprocess.run([sys.executable, str(SCRIPTS / "task_spec.py"), "parse",
                            "최적해 대비 비율, 3세대, 2세대 동안 개선 없으면 중단", "-o", str(spec_path)],
                           check=True, capture_output=True)
            ws = Path(tmp) / "ws"
            subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws),
                            "--spec", str(spec_path)], check=True, capture_output=True)

            def evolve(*args):
                return subprocess.run([sys.executable, str(ws / "evolve_local.py"), *args, "--workspace", str(ws)],
                                      capture_output=True, text=True, encoding="utf-8")

            self.assertEqual(evolve("init").returncode, 0)
            weak = ws / "weak.py"   # empty answers: valid, but far below the baseline
            weak.write_text(candidate(solve_block("    return []\n")), encoding="utf-8")
            out = json.loads(evolve("evaluate", "--candidate", str(weak), "--rationale", "weak").stdout)
            self.assertEqual(out["evaluated"]["metrics"]["cascade_stage"], "quick")
            self.assertIn("full evaluation skipped", out["evaluated"]["cascade"])
            self.assertEqual(out["best_id"], "gen_000")
            out = json.loads(evolve("evaluate", "--candidate", str(weak), "--rationale", "weak again").stdout)
            # Stage-1 stops count toward the plateau: each is an attempt that did not improve.
            self.assertEqual(out["progress"]["generations_since_improvement"], 2)
            self.assertIn("plateau", out["progress"]["stop_suggested"])
            out = json.loads(evolve("evaluate", "--candidate", str(SCRIPTS / "templates" / "initial_program.py"),
                                    "--rationale", "baseline copy").stdout)
            self.assertEqual(out["evaluated"]["metrics"]["cascade_stage"], "full")
            self.assertIn("budget reached", out["progress"]["stop_suggested"])
            refused = evolve("evaluate", "--candidate", str(weak), "--rationale", "over budget")
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("budget reached", refused.stderr)
            status = json.loads(evolve("status").stdout)
            self.assertEqual(status["best_candidate"]["id"], "gen_000")   # a tie goes to the earlier program
            self.assertTrue(status["history"][1]["stage1_only"])


def scaffold_config(prompt: str) -> str:
    """config.yaml as scaffold_evolve.py writes it for a spec parsed from prompt."""
    with tempfile.TemporaryDirectory() as tmp:
        spec_path = Path(tmp) / "task_spec.json"
        spec_path.write_text(json.dumps(task_spec.parse_prompt(prompt)), encoding="utf-8")
        ws = Path(tmp) / "ws"
        subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws),
                        "--spec", str(spec_path)], check=True, capture_output=True)
        return (ws / "config.yaml").read_text(encoding="utf-8")


def active_models(config: str) -> list[tuple[str, str]]:
    """(name, weight) of every model entry that is not commented out."""
    import re
    return re.findall(r'^    - name: "([^"]+)"\n(?:      .*\n)*?      weight: (\S+)', config, flags=re.M)


class LLMBackendTests(unittest.TestCase):
    def test_default_is_free_and_local(self):
        spec = task_spec.parse_prompt("정확도 높여줘")
        self.assertEqual(spec["llm"], task_spec.LLM_DEFAULTS)
        self.assertFalse(spec["llm"]["claude"])
        self.assertIn("llm.claude", spec["auto_filled_defaults"])
        self.assertEqual(task_spec.spec_warnings(spec), [])

    def test_claude_only_when_asked(self):
        on = task_spec.parse_prompt("정확도, 클로드도 섞어서 돌려줘")
        self.assertEqual((on["llm"]["claude"], on["llm"]["claude_weight"]), (True, 0.2))
        self.assertTrue(any("paid Claude API" in n for n in on["review_notes"]))
        self.assertTrue(any("llm.claude is on" in w for w in task_spec.spec_warnings(on)))
        share = task_spec.parse_prompt("accuracy, claude 30%, held-out 20%")
        self.assertEqual((share["llm"]["claude"], share["llm"]["claude_weight"]), (True, 0.3))
        self.assertEqual(share["guards"]["held_out_ratio"], 0.2)   # the Claude share is not the held-out ratio
        for prompt in ("클로드 API 과금 없이 정확도 높여줘", "without claude, maximize accuracy",
                       "클로드, 정확도 높여줘"):   # talking to Claude Code is not asking for the API
            self.assertFalse(task_spec.parse_prompt(prompt)["llm"]["claude"], prompt)

    def test_local_model_and_address(self):
        spec = task_spec.parse_prompt("ollama qwen2.5-coder:14b로, 정확도 상관계수 7:3, 50세대")
        self.assertEqual(spec["llm"]["local_model"], "qwen2.5-coder:14b")
        self.assertEqual([c["weight"] for c in spec["objective"]["components"]], [0.7, 0.3])
        self.assertEqual(spec["budget"]["max_generations"], 50)
        spec = task_spec.parse_prompt("LM Studio http://localhost:1234/v1 with deepseek-coder:6.7b, accuracy")
        self.assertEqual((spec["llm"]["local_api_base"], spec["llm"]["local_model"]),
                         ("http://localhost:1234/v1", "deepseek-coder:6.7b"))

    def test_validate_llm(self):
        spec = task_spec.parse_prompt("정확도")
        old = {k: v for k, v in spec.items() if k != "llm"}   # specs from before 1.6.0 have no llm section
        self.assertEqual(task_spec.validate_spec(old), [])
        spec["llm"]["claude_weight"] = 0
        self.assertIn("llm.claude_weight must be in (0, 1]", task_spec.validate_spec(spec))
        spec["llm"]["claude_weight"], spec["llm"]["local_api_base"] = 0.2, "localhost:11434"
        self.assertIn("llm.local_api_base must be an http(s) URL", task_spec.validate_spec(spec))

    def test_scaffold_switches_claude_on_and_off(self):
        free = scaffold_config("정확도")
        self.assertEqual(active_models(free), [("qwen2.5-coder:7b", "1.0")])
        # The key reference sits only in comments, so loading never needs ANTHROPIC_API_KEY.
        self.assertTrue(all(ln.lstrip().startswith("#") for ln in free.splitlines() if "ANTHROPIC_API_KEY" in ln))
        mixed = scaffold_config("정확도, claude 30%, ollama qwen2.5-coder:14b")
        self.assertEqual(active_models(mixed), [("qwen2.5-coder:14b", "0.7"), ("claude-sonnet-5-5", "0.3")])
        self.assertIn('\n      api_key: "${ANTHROPIC_API_KEY}"', mixed)
        self.assertEqual(active_models(scaffold_config("정확도, 클로드 100%")), [("claude-sonnet-5-5", "1.0")])
        for config in (free, mixed):
            config.encode("ascii")
            try:
                import yaml
            except ImportError:
                continue
            models = yaml.safe_load(config)["llm"]["models"]
            self.assertTrue(all(m["api_base"].startswith("http") for m in models))

    def test_small_models_rewrite_the_block(self):
        # qwen2.5-coder:1.5b wrote no applicable diff in 16 tries, but 6 of 8 full rewrites were valid.
        scaffold = load_evaluator(SCRIPTS / "scaffold_evolve.py", "scaffold_small")
        self.assertEqual([scaffold.is_small_model(n) for n in
                          ("qwen2.5-coder:1.5b", "qwen2.5-coder:3b", "llama3.2:1b", "gemma3:270m",
                           "smollm2:135m", "qwen2.5-coder-1.5b", "llama-3.2-3b-instruct",
                           "qwen2.5-coder:7b", "deepseek-coder:6.7b", "qwen2.5-coder:latest",
                           "qwen2.5-coder-7b-instruct", "qwen3-coder:30b-a3b")],
                         [True, True, True, True, True, True, True, False, False, False, False, False])
        self.assertIn("\ndiff_based_evolution: false", scaffold_config("정확도, ollama qwen2.5-coder:1.5b"))
        self.assertIn("\ndiff_based_evolution: true", scaffold_config("정확도"))
        self.assertIn("\ndiff_based_evolution: true", scaffold_config("정확도, qwen2.5-coder:1.5b, 클로드 100%"))


class DiversificationTests(unittest.TestCase):
    CONFIG = (SCRIPTS / "templates" / "config.yaml").read_text(encoding="utf-8")

    def variations(self, key: str) -> list[str]:
        import re
        block = re.search(rf"^    {key}:\n((?:      - .*\n)+)", self.CONFIG, flags=re.M).group(1)
        return re.findall(r'^      - "(.*)"$', block, flags=re.M)

    def test_mode_a_and_b_share_the_directives(self):
        evolve_local = load_evaluator(SCRIPTS / "templates" / "evolve_local.py", "evolve_local_div")
        self.assertEqual(self.variations("directive"), evolve_local.DIRECTIVES)
        self.assertEqual(len(self.variations("reasoning")), 2)
        for line in self.variations("directive") + self.variations("reasoning"):
            line.encode("ascii")
            self.assertFalse(set("{}") & set(line), line)   # braces would break str.format in OpenEvolve
        # Reasoning lines are shared with full_rewrite_user.txt, so they must stay format-neutral.
        self.assertFalse(any("diff" in line.lower() for line in self.variations("reasoning")))

    def test_prompt_template_slots(self):
        import string
        for name in ("diff_user.txt", "full_rewrite_user.txt"):
            text = (SCRIPTS / "templates" / "prompts" / name).read_text(encoding="utf-8")
            text.encode("ascii")   # OpenEvolve opens templates with the locale encoding
            slots = {f for _, f, _, _ in string.Formatter().parse(text) if f}
            # OpenEvolve 0.4.1 fills these; template_variations fill directive and reasoning first.
            provided = {"metrics", "fitness_score", "feature_coords", "feature_dimensions", "improvement_areas",
                        "evolution_history", "current_program", "language", "artifacts"}
            self.assertEqual(slots - provided, {"directive", "reasoning"}, name)
        self.assertIn("\n  use_template_stochasticity: true\n", self.CONFIG)
        self.assertIn('  template_dir: "prompts"', self.CONFIG)

    def test_mode_a_records_directives(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws)],
                           check=True, capture_output=True)
            self.assertTrue((ws / "prompts" / "diff_user.txt").exists())

            def evolve(*args):
                out = subprocess.run([sys.executable, str(ws / "evolve_local.py"), *args, "--workspace", str(ws)],
                                     capture_output=True, text=True, encoding="utf-8", check=True)
                return json.loads(out.stdout)

            evolve("init")
            picks = evolve("sample", "--seed", "1")
            directive = picks[0]["directive"]
            evolve_local = load_evaluator(ws / "evolve_local.py", "evolve_local_ws")
            self.assertIn(directive, evolve_local.DIRECTIVES)
            weak = ws / "weak.py"
            weak.write_text(candidate(solve_block("    return []\n")), encoding="utf-8")
            out = evolve("evaluate", "--candidate", str(weak), "--directive", directive, "--rationale", "weak")
            self.assertEqual(out["evaluated"]["directive"], directive)
            stats = evolve("status")["directive_stats"]
            self.assertEqual(stats, {directive: {"tried": 1, "beat_parent": 0}})


class WatchTests(unittest.TestCase):
    """evolve_watch.py without OpenEvolve: the run's files are written by hand."""

    def setUp(self):
        self.watch = load_evaluator(SCRIPTS / "templates" / "evolve_watch.py", "evolve_watch_under_test")
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        self.out = self.ws / "openevolve_output"
        self.out.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def trace(self, *children, partial=False):
        lines = [json.dumps({"iteration": i, "child_id": f"c{i}", "child_code": f"# child {i}\n",
                             "parent_metrics": {"combined_score": 0.5, "valid": 1.0},
                             "child_metrics": metrics}) for i, metrics in children]
        text = "\n".join(lines) + "\n" + ('{"iteration": 99, "child_' if partial else "")
        with open(self.out / "evolution_trace.jsonl", "a", encoding="utf-8") as f:
            f.write(text)

    def test_events(self):
        state = {"run_id": "r1", "best": None, "last_report": 0.0}
        self.trace((1, {"combined_score": 0.52, "valid": 1.0}),
                   (2, {"combined_score": 0.9, "valid": 1.0, "cascade_stage": "quick"}),   # subset score: ignored
                   (3, {"combined_score": 0.7, "valid": 1.0}), partial=True)
        state, events, details = self.watch.scan(self.out, state, 0.1, 3, 1e9, 1.0)
        self.assertEqual(events, ["leap"])
        self.assertEqual((details["leap"]["from"], details["leap"]["to"]), (0.52, 0.7))
        self.assertEqual(Path(details["leap"]["code_file"]).read_text(encoding="utf-8"), "# child 3\n")
        self.assertEqual((state["children"], state["best"], state["since_improvement"]), (3, 0.7, 0))
        # The half-written line is not consumed: it is read once it is complete.
        self.assertLess(state["trace_offset"], (self.out / "evolution_trace.jsonl").stat().st_size)

        with open(self.out / "evolution_trace.jsonl", "a", encoding="utf-8") as f:   # finish the partial line
            f.write('id": "c99", "child_metrics": {"combined_score": 0.1, "valid": 1.0}}\n')
        self.trace((4, {"combined_score": -1.0, "valid": 0.0}), (5, {"combined_score": 0.6, "valid": 1.0}))
        queue = self.out / "manual_tasks_queue"
        queue.mkdir()
        (queue / "t1.json").write_text("{}", encoding="utf-8")
        state, events, details = self.watch.scan(self.out, state, 0.1, 3, 1e9, 2.0)
        self.assertEqual(events, ["question", "plateau"])
        self.assertEqual(details["questions"][0]["id"], "t1")
        self.assertEqual(state["since_improvement"], 3)
        state, events, _ = self.watch.scan(self.out, state, 0.1, 3, 1e9, 3.0)
        self.assertEqual(events, ["question"])   # a plateau is reported once; an open question every time

        reply = self.ws / "reply.txt"
        reply.write_text("<<<<<<< SEARCH\na\n=======\nb\n>>>>>>> REPLACE\n", encoding="utf-8")
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.watch.cmd_answer(self.ws, argparse_ns(task="t1", file=str(reply)))
        self.assertEqual(json.loads(printed.getvalue()), {"answered": "t1", "remaining": []})
        self.assertIn("SEARCH", json.loads((queue / "t1.answer.json").read_text(encoding="utf-8"))["answer"])
        with self.assertRaises(SystemExit):
            self.watch.cmd_answer(self.ws, argparse_ns(task="t1", file=str(reply)))   # answered once only
        (self.out / "run_exit.json").write_text(json.dumps({"run_id": "r1", "reason": "maximum iterations reached"}),
                                                encoding="utf-8")
        state, events, details = self.watch.scan(self.out, state, 0.1, 3, 1e9, 4.0)
        self.assertEqual((events, details["exit"]["reason"]), (["done"], "maximum iterations reached"))
        _, events, _ = self.watch.scan(self.out, {**state, "last_report": 0.0}, 0.1, 3, 5.0, 10.0)
        self.assertEqual(events, ["done"])
        (self.out / "run_exit.json").unlink()
        _, events, _ = self.watch.scan(self.out, {**state, "last_report": 0.0}, 0.1, 3, 5.0, 10.0)
        self.assertEqual(events, ["progress"])   # nothing new for 10 s with a 5 s report interval

    def test_failing_iterations(self):
        # Seen with qwen2.5-coder:1.5b: most replies were unusable diffs. OpenEvolve's early stop skips
        # failed iterations, so the run went on to max_iterations without a plateau.
        def fail(*iterations, error="None of the 1 SEARCH block(s) matched the parent program"):
            with open(self.out / "evolution_trace_failures.jsonl", "a", encoding="utf-8") as f:
                f.write("".join(json.dumps({"iteration": i, "error": error}) + "\n" for i in iterations))

        state = {"run_id": "r1", "best": None, "last_report": 0.0}
        fail(1, 2)
        self.trace((3, {"combined_score": 0.5, "valid": 1.0}))   # a child ends the streak
        fail(4, 5, 6, error="Unmatched SEARCH/REPLACE delimiter outside a diff block")
        state, events, _ = self.watch.scan(self.out, state, 0.1, 4, 1e9, 1.0)
        self.assertEqual((events, state["iteration"], state["failures"], state["fail_streak"]), ([], 6, 5, 3))
        fail(7, 8)
        state, events, details = self.watch.scan(self.out, state, 0.1, 4, 1e9, 2.0)
        self.assertEqual(events, ["failing"])
        self.assertEqual(details["failing"]["in_a_row"], 5)
        self.assertEqual(details["failing"]["recent_errors"], {
            "Unmatched SEARCH/REPLACE delimiter outside a diff block": 3,
            "None of the 1 SEARCH block(s) matched the parent program": 2,
        })
        self.assertEqual(state["iteration"], 8)
        fail(9)
        _, events, _ = self.watch.scan(self.out, state, 0.1, 4, 1e9, 3.0)
        self.assertEqual(events, [])   # reported once

    def test_status_does_not_write_leaps_and_claude_custom_fields_preserved(self):
        import contextlib
        import io
        (self.out / "watch_state.json").write_text(json.dumps({"run_id": "r1", "best": None, "last_report": 0.0}),
                                                   encoding="utf-8")
        self.trace((1, {"combined_score": 0.5, "valid": 1.0}), (2, {"combined_score": 0.8, "valid": 1.0}))
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.watch.cmd_status(self.ws, argparse_ns(plateau=3, leap=0.1))
        report = json.loads(printed.getvalue())
        self.assertEqual(report["unreported_events"], ["leap"])
        self.assertFalse((self.out / "leaps").exists())   # status must remain read-only

        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed (it comes with openevolve)")
        import os
        custom = scaffold_config("정확도, claude 20%").replace("timeout: 300", "timeout: 450")
        (self.ws / "config.yaml").write_text(custom, encoding="utf-8")
        saved = os.environ.get("ANTHROPIC_API_KEY")
        os.environ["ANTHROPIC_API_KEY"] = "placeholder-not-a-key"
        try:
            cfg = self.watch.build_run_config(self.ws, "claude", 0.3)
        finally:
            if saved is None:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            else:
                os.environ["ANTHROPIC_API_KEY"] = saved
        claude_entry = next(m for m in cfg["llm"]["models"] if m["name"] == "claude-sonnet-5-5")
        self.assertEqual(claude_entry["timeout"], 450)
        self.assertEqual(claude_entry["weight"], 0.3)

        # Zero-weight local model does not raise ZeroDivisionError when adding a helper.
        zero_cfg = yaml.safe_load(scaffold_config("정확도"))
        zero_cfg["llm"]["models"][0]["weight"] = 0.0
        (self.ws / "config.yaml").write_text(yaml.safe_dump(zero_cfg, sort_keys=False), encoding="utf-8")
        cfg_zero = self.watch.build_run_config(self.ws, "agent", 0.25)
        self.assertEqual(cfg_zero["llm"]["models"][0]["weight"], 0.75)

    def test_exit_reason(self):
        start = "INFO - Early stopping enabled: patience=4, threshold=0.001, metric=combined_score\n"
        reason = self.watch._exit_reason
        self.assertEqual(reason(start + "INFO - Evolution completed - Maximum iterations reached\n", 0, False),
                         "maximum iterations reached")
        self.assertTrue(reason(start + "INFO - Early stopping triggered at iteration 6\n", 0, False)
                        .startswith("early stopping"))
        self.assertEqual(reason(start, 1, False), "crashed")
        self.assertEqual(reason(start, 1, True), "stopped on request")

    def test_a_run_that_ended_on_a_plateau(self):
        # Seen in a real run: OpenEvolve's early stop ends the run in the same scan as the plateau.
        import contextlib
        import io
        (self.out / "watch_state.json").write_text(json.dumps({"run_id": "r1", "best": None, "last_report": 0.0}),
                                                   encoding="utf-8")
        self.trace(*[(i, {"combined_score": 0.5, "valid": 1.0}) for i in range(1, 5)])
        queue = self.out / "manual_tasks_queue"
        queue.mkdir()
        (queue / "left.json").write_text("{}", encoding="utf-8")   # asked just before the stop: nobody waits on it
        (self.out / "run_exit.json").write_text(json.dumps({"run_id": "r1", "reason": "early stopping"}),
                                                encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.watch.cmd_watch(self.ws, argparse_ns(plateau=3, max_wait=None, leap=0.1, report_every=1e9, poll=0))
        report = json.loads(printed.getvalue())
        self.assertEqual(report["events"], ["done", "plateau"])
        self.assertNotIn("questions", report)
        self.assertNotIn("watch again", report["next"])   # the run is over: nothing to stop or watch
        self.assertNotIn("`stop`", report["next"])
        self.assertIn("--resume --helper agent", report["next"])

    def test_helpers_in_the_run_config(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML not installed (it comes with openevolve)")
        import os
        (self.ws / "config.yaml").write_text(scaffold_config("정확도, claude 20%"), encoding="utf-8")
        cfg = self.watch.build_run_config(self.ws, "agent", 0.5)
        models = {m["name"]: m for m in cfg["llm"]["models"]}
        self.assertEqual({k: (m["weight"], m["manual_mode"]) for k, m in models.items()},
                         {"qwen2.5-coder:7b": (0.4, False), "claude-sonnet-5-5": (0.1, False), "agent": (0.5, True)})
        self.assertTrue(cfg["llm"]["manual_mode"])
        self.assertTrue(Path(cfg["prompt"]["template_dir"]).is_absolute())
        self.assertTrue(cfg["evolution_trace"]["enabled"] and cfg["evolution_trace"]["include_failures"])
        saved = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            with self.assertRaises(SystemExit):   # the paid helper needs the user's key
                self.watch.build_run_config(self.ws, "claude", 0.3)
            os.environ["ANTHROPIC_API_KEY"] = "placeholder-not-a-key"
            cfg = self.watch.build_run_config(self.ws, "claude", 0.3)
        finally:
            os.environ.pop("ANTHROPIC_API_KEY", None)
            if saved is not None:
                os.environ["ANTHROPIC_API_KEY"] = saved
        weights = {m["name"]: m["weight"] for m in cfg["llm"]["models"]}
        self.assertEqual(weights, {"qwen2.5-coder:7b": 0.7, "claude-sonnet-5-5": 0.3})   # replaces the old entry
        self.assertEqual(self.watch.build_run_config(self.ws, "none", 0.25)["llm"]["models"][0]["weight"], 0.8)

    def test_scaffold_includes_the_watcher(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", tmp],
                           check=True, capture_output=True)
            self.assertTrue((Path(tmp) / "evolve_watch.py").exists())


class ParsimonyAndTrackTests(unittest.TestCase):
    def _load_evaluator(self, ws: Path):
        import importlib.util
        spec = importlib.util.spec_from_file_location(f"eval_{ws.name}", str(ws / "evaluator.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def _scaffold(self, tmp: str) -> Path:
        ws = Path(tmp)
        subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws)],
                       check=True, capture_output=True)
        return ws

    def test_baseline_reports_ast_metrics_and_keeps_score_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._scaffold(tmp)
            ev = self._load_evaluator(ws)
            m = ev.evaluate(str(ws / "initial_program.py"))
            self.assertEqual(m["valid"], 1.0)
            self.assertAlmostEqual(m["combined_score"], 0.986809, places=6)
            self.assertGreater(m["math_ops"], 0)
            self.assertGreaterEqual(m["branch_count"], 1)
            self.assertNotIn("parsimony_penalty", m)

    def test_max_branch_count_and_max_math_ops_reject_in_static_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._scaffold(tmp)
            ev = self._load_evaluator(ws)
            ev.MAX_BRANCH_COUNT = 0   # strictly branch-free rejects initial_program's `if`
            m = ev.evaluate(str(ws / "initial_program.py"))
            self.assertEqual(m["valid"], 0.0)
            self.assertEqual(m["stage"], "static")
            self.assertIn("conditional branches", m["error"])

            ev.MAX_BRANCH_COUNT = None
            ev.MAX_MATH_OPS = 2
            m2 = ev.evaluate(str(ws / "initial_program.py"))
            self.assertEqual(m2["valid"], 0.0)
            self.assertEqual(m2["stage"], "static")
            self.assertIn("AST ops", m2["error"])

    def test_block_literal_tables_rejects_dict_and_long_constant_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._scaffold(tmp)
            ev = self._load_evaluator(ws)
            ev.BLOCK_LITERAL_TABLES = True
            ev.CHECK_OUTSIDE_BLOCK = False

            cand_dict = ws / "cand_dict.py"
            cand_dict.write_text(
                "# EVOLVE-BLOCK-START\ndef solve(items, capacity):\n"
                "    lut = {1: 2, 3: 4}\n    return []\n# EVOLVE-BLOCK-END\n",
                encoding="utf-8",
            )
            m_dict = ev.evaluate(str(cand_dict))
            self.assertEqual(m_dict["valid"], 0.0)
            self.assertEqual(m_dict["stage"], "static")
            self.assertIn("literal dict table", m_dict["error"])

            cand_list = ws / "cand_list.py"
            cand_list.write_text(
                "# EVOLVE-BLOCK-START\ndef solve(items, capacity):\n"
                "    lut = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]\n    return []\n# EVOLVE-BLOCK-END\n",
                encoding="utf-8",
            )
            m_list = ev.evaluate(str(cand_list))
            self.assertEqual(m_list["valid"], 0.0)
            self.assertEqual(m_list["stage"], "static")
            self.assertIn("large constant table", m_list["error"])

    def test_parsimony_gamma_subtracts_linear_mdl_penalty_and_emits_insight(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._scaffold(tmp)
            ev = self._load_evaluator(ws)
            ev.FREE_MATH_OPS = 5
            ev.PARSIMONY_GAMMA = 0.005
            m = ev.evaluate(str(ws / "initial_program.py"))
            self.assertEqual(m["valid"], 1.0)
            expected_pen = round(0.005 * max(0, m["math_ops"] - 5), 6)
            self.assertGreater(expected_pen, 0.0)
            self.assertAlmostEqual(m["parsimony_penalty"], expected_pen, places=6)
            self.assertAlmostEqual(m["combined_score"], round(m["optimality_ratio"] - expected_pen, 6), places=6)
            self.assertTrue(any(i["label"] == "parsimony" for i in m["insights"]))

    def test_evolve_local_named_track_is_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._scaffold(tmp)
            runner = [sys.executable, str(ws / "evolve_local.py")]
            subprocess.run(runner + ["init", "--workspace", str(ws)], check=True, capture_output=True)
            subprocess.run(runner + ["init", "--workspace", str(ws), "--track", "ablation"],
                           check=True, capture_output=True)
            self.assertTrue((ws / "archive.json").exists())
            self.assertTrue((ws / "archive_ablation.json").exists())
            self.assertTrue((ws / "best_program_ablation.py").exists())
            self.assertTrue((ws / "candidates_ablation" / "gen_000.py").exists())
            st = subprocess.run(runner + ["status", "--workspace", str(ws), "--track", "ablation"],
                                check=True, capture_output=True, text=True)
            payload = json.loads(st.stdout)
            self.assertEqual(payload["track"], "ablation")
            self.assertEqual(payload["total_generations"], 1)

    def test_evolve_local_rejects_unsafe_track_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = self._scaffold(tmp)
            proc = subprocess.run(
                [sys.executable, str(ws / "evolve_local.py"), "status", "--workspace", str(ws), "--track", "../oops"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(proc.returncode, 0)


def argparse_ns(**kwargs):
    import argparse
    return argparse.Namespace(**kwargs)


if __name__ == "__main__":
    unittest.main()


