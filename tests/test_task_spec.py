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
            "data/audited/gold_benchmark.csv로 방향 정확도 0.65, 스피어만 0.35 복합점수로 높여줘. "
            "암기금지, 미래 피처 누수 금지, sklearn/torch 금지, 코드 6500자 이내, 타임아웃 20초, "
            "홀드아웃 20%, cognate_group 기준으로 분리, 시드 12345, language별 인사이트")
        self.assertEqual(task_spec.validate_spec(spec), [])
        self.assertEqual(spec["dataset_path"], "data/audited/gold_benchmark.csv")
        self.assertEqual(comps(spec), {"directional_accuracy": 0.65, "spearman_rho": 0.35})
        self.assertEqual(spec["evaluation_strategy"], "COMPOSITE_MULTI_OBJECTIVE")
        g = spec["guards"]
        self.assertEqual((g["max_code_chars"], g["timeout_seconds"], g["held_out_ratio"]), (6500, 20, 0.2))
        self.assertEqual(g["group_split_key"], "cognate_group")
        self.assertEqual(g["forbidden_imports"], ["sklearn", "torch"])
        self.assertEqual(spec["vve_pipeline"]["slice_keys"], ["language"])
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
                            "정확도 상관계수, numpy 금지, 타임아웃 45초, 코드 5000자 이내, 시드 7, 엄격하게 채점",
                            "-o", str(spec_path)], check=True, capture_output=True)
            ws = Path(tmp) / "ws"
            subprocess.run([sys.executable, str(SCRIPTS / "scaffold_evolve.py"), "--target-dir", str(ws),
                            "--spec", str(spec_path)], check=True, capture_output=True)
            ev = (ws / "evaluator.py").read_text(encoding="utf-8")
            for line in ("SEED = 7 ", "TIMEOUT_S = 45 ", "MAX_CODE_CHARS = 5000 ", "FAILURE_SCORE = -1.0 ",
                         "FORBIDDEN_IMPORTS = ['numpy'] ", "BLIND_MODE = True ", "EMIT_INSIGHTS = True ",
                         "VERIFY_MODE = 'strict' ", "CHECK_OUTSIDE_BLOCK = True ", "BLOCK_INTROSPECTION = True ",
                         "CHECK_DETERMINISM = True "):
                self.assertIn(line, ev)
            self.assertIn("  timeout: 55 ", (ws / "config.yaml").read_text(encoding="utf-8"))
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
        self.assertTrue(result["insights"][0].startswith("verification:"))
        self.assertIn("capacity exceeded", result["insights"][0])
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
        self.assertIn("(weakest)", result["insights"][0])
        self.assertTrue(any(k.startswith("slice_size_") for k in result))

    def test_blind_mode_hides_small_slices(self):
        self.ev.SLICE_MIN_COUNT = 1000
        result = self.ev.evaluate(str(SCRIPTS / "templates" / "initial_program.py"))
        self.assertFalse(any(k.startswith("slice_") for k in result))
        self.assertTrue(any("hidden (BLIND_MODE)" in line for line in result["insights"]))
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


if __name__ == "__main__":
    unittest.main()


