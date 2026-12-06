#!/usr/bin/env python3
"""Turns a plain-language task request into task_spec.json, and checks a spec.

    python task_spec.py parse "data/gold.csv로 정확도+상관계수 높여줘, 암기금지, 홀드아웃 20%" -o task_spec.json
    python task_spec.py parse --prompt-file request.txt -o task_spec.json
    python task_spec.py validate task_spec.json

The parser is deterministic keyword matching (Korean and English): no LLM call, no
network, and the same prompt always gives the same JSON.

Zero-null: every field always holds a value. A value the prompt did not state is filled
with a default and its path is listed in `auto_filled_defaults`; `evidence` shows which
words of the prompt set each stated value, and `review_notes` lists what a person should
check. A default is a guess, not something the user said, so review those three lists
before scaffolding.

combined_score is always "higher is better" and stays in [0, 1]: every component is mapped
into [0, 1] by its `transform` before the weighted sum. That is why the default
failure_score of -1.0 is already strictly below any valid score: a crash can never tie with,
or beat, a real answer.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SPEC_VERSION = "1.0"
SYNTHETIC = "SYNTHETIC_SEEDED"   # dataset_path when no file is named: seeded random instances
NO_GROUP = "none"                # group_split_key when rows need no grouping

# Defaults match the knobs in templates/evaluator.py, so an unparsed prompt changes nothing.
DEFAULTS: dict[str, Any] = {
    "max_code_chars": 8000,
    "timeout_seconds": 20,
    "held_out_ratio": 0.2,
    "deterministic_seed": 12345,
    "held_out_seed": 67890,
    "failure_score": -1.0,
}
# Run budget. Match config.yaml (max_iterations 50, parallel_evaluations 4, cascade on);
# the template leaves early stopping off, a scaffolded workspace stops after 10 flat generations.
BUDGET_DEFAULTS: dict[str, Any] = {
    "max_generations": 50,
    "concurrency": 4,
    "plateau_generations": 10,
    "cascade": True,
}
# Mode B's LLMs. Free by default: a local model only. Claude is mixed in only when the prompt asks
# for it, because every Claude call is billed. Match the model lines in config.yaml.
LLM_DEFAULTS: dict[str, Any] = {
    "local_model": "qwen2.5-coder:7b",
    "local_api_base": "http://localhost:11434/v1",
    "claude": False,
    "claude_model": "claude-sonnet-5-5",
    "claude_weight": 0.2,
}
MAX_RECOMMENDED_METRICS = 5   # more components blur what the search is optimising
DEFAULT_FEATURES = ["complexity", "runtime_ms"]   # same as feature_dimensions in config.yaml

# How a raw metric value is mapped into [0, 1] before weighting.
TRANSFORMS = {
    "identity": "x, already in [0, 1]",
    "(x+1)/2": "correlation in [-1, 1] mapped to [0, 1]",
    "1-x": "rate in [0, 1] where lower is better",
    "1/(1+x)": "unbounded error >= 0 where lower is better",
}

# (name, pattern, direction, transform). Order matters: specific names come first, and a
# matched span is masked, so a broad pattern ("상관계수") cannot reuse the words of a
# specific one ("피어슨 상관계수"). Patterns avoid bare "상관", which also means "regardless".
METRICS: list[tuple[str, str, str, str]] = [
    ("directional_accuracy", r"방향\s*(?:성\s*)?정확도|directional[\s_-]*acc(?:uracy)?", "maximize", "identity"),
    ("balanced_accuracy", r"균형\s*정확도|balanced[\s_-]*acc(?:uracy)?", "maximize", "identity"),
    ("accuracy", r"정확도|정답률|\baccuracy\b|\bacc\b", "maximize", "identity"),
    ("pearson_r", r"피어슨(?:\s*상관(?:\s*계수)?)?|\bpearson(?:'s)?(?:\s*(?:r\b|correlation(?:\s*coefficient)?))?",
     "maximize", "(x+1)/2"),
    ("kendall_tau", r"켄달(?:\s*타우)?(?:\s*상관(?:\s*계수)?)?|\bkendall(?:'s)?(?:\s*(?:tau|correlation))?",
     "maximize", "(x+1)/2"),
    ("spearman_rho",
     r"스피어만(?:\s*(?:순위\s*)?상관(?:\s*계수)?)?|\bspearman(?:'s)?(?:\s*(?:rho|rank\s*correlation|correlation))?"
     r"|순위\s*상관(?:\s*계수)?|상관\s*(?:계수|관계)|상관도|\brho\b|ρ|\b(?:rank\s*)?correlation\b",
     "maximize", "(x+1)/2"),
    ("f1", r"\bf1(?:[\s_-]*score)?\b|f1\s*점수", "maximize", "identity"),
    ("precision", r"정밀도|\bprecision\b", "maximize", "identity"),
    ("recall", r"재현율|\brecall\b", "maximize", "identity"),
    ("auc", r"\broc[\s_-]*auc\b|\bauc\b", "maximize", "identity"),
    ("optimality_ratio",
     r"최적\s*(?:해\s*)?(?:대비|비율?)|\boptimality(?:[\s_-]*ratio)?|approximation\s*ratio|근사\s*비율?",
     "maximize", "identity"),
    ("error_rate", r"오류율|에러율|오답률|\berror[\s_-]*rate\b", "minimize", "1-x"),
    ("rmse", r"\brmse\b|평균\s*제곱근\s*오차", "minimize", "1/(1+x)"),
    ("mae", r"\bmae\b|평균\s*절대\s*오차", "minimize", "1/(1+x)"),
]
RUNTIME = r"속도|빠르게|빠른|런타임|실행\s*시간|지연\s*시간|\bruntime\b|\blatency\b|\bspeed\b|\bfaster\b"

# Libraries the "pure Python" keywords forbid, and names a prompt may forbid one by one.
HEAVY_LIBS = ["numpy", "pandas", "scipy", "sklearn", "torch", "tensorflow", "jax",
              "xgboost", "lightgbm", "catboost", "statsmodels"]
LIB_ALIASES = {"scikit-learn": "sklearn", "scikit_learn": "sklearn", "sk-learn": "sklearn",
               "pytorch": "torch", "tf": "tensorflow", "np": "numpy", "pd": "pandas",
               "lgbm": "lightgbm", "xgb": "xgboost"}
KNOWN_LIBS = set(HEAVY_LIBS) | set(LIB_ALIASES) | {"requests", "numba", "cython", "polars", "networkx", "sympy"}

# (constraint text, pattern) for rules that a prompt states in words.
CONSTRAINTS: list[tuple[str, str]] = [
    ("No per-item memorisation: no hard-coded dataset items or lookup tables "
     "(guards.max_code_chars plus a literal-item check in the evaluator)",
     r"암기|외우|외워|하드\s*코딩|룩업|memori[sz]|hard[\s-]*cod|lookup[\s-]*table"),
    ("Use only information available at prediction time (no future-feature leakage)",
     r"누수|유출|미래\s*(?:정보|피처|특징|데이터)|\bleak|look[\s-]*ahead|future\s*(?:info|feature|data)|\bT0\b"),
    ("No network access during evaluation",
     r"(?:네트워크|인터넷|network|internet)\s*(?:은|는|도)?\s*(?:금지|사용\s*금지|차단|없이|off|access\s*denied)"
     r"|(?:no|without)\s+(?:network|internet)"),
]

FILE_EXT = r"csv|tsv|jsonl|json|parquet|txt|xlsx|xls|feather|arrow|pkl|npy|npz"
NUM = r"\d+(?:\.\d+)?"
# What after a number makes it a threshold, a count or the start of a ratio, not a weight
# ("정확도 0.8 이상", "correlation 7:3").
THRESHOLD_AFTER = re.compile(r"\s*(?:이상|이하|초과|미만|넘|까지|자|초|분|개|번|회|배|위|등|at\s+least|or\s+more|\+"
                             r"|(?::|/|대)\s*\d)", re.I)


class _Text:
    """The prompt plus a masked copy. Matched spans are blanked in the copy, so one piece of
    the prompt sets at most one field (for example "홀드아웃 20%" is not read as a weight)."""

    def __init__(self, text: str):
        self.text = text
        self.masked = text

    def find(self, pattern: str, mask: bool = True) -> re.Match | None:
        m = re.search(pattern, self.masked, re.I)
        if m and mask:
            self.mask(m.start(), m.end())
        return m

    def find_all(self, pattern: str, mask: bool = True) -> list[re.Match]:
        found = list(re.finditer(pattern, self.masked, re.I))
        if mask:
            for m in found:
                self.mask(m.start(), m.end())
        return found

    def mask(self, start: int, end: int) -> None:
        self.masked = self.masked[:start] + " " * (end - start) + self.masked[end:]

    def said(self, m: re.Match) -> str:
        """The original words behind a match (the masked copy has the same offsets)."""
        return self.text[m.start():m.end()].strip()


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return s[:60] or "optimization_task"


def _number(raw: str) -> float:
    return float(raw.replace(",", ""))


def parse_prompt(prompt: str, task_name: str | None = None) -> dict[str, Any]:
    """Builds a zero-null spec from a plain-language request. Never raises on odd input:
    anything it cannot read stays at its default and is reported in review_notes."""
    t = _Text(prompt)
    auto: list[str] = []
    evidence: dict[str, str] = {}
    notes: list[str] = []

    # 1. Dataset path. Found first, so the "/" inside a path is never read as a weight ratio.
    m = t.find(rf"[\"'`]([^\"'`\n]+\.(?:{FILE_EXT}))[\"'`]") or \
        t.find(rf"(?<![A-Za-z0-9_./\\~:-])([A-Za-z0-9_./\\~:-]*[A-Za-z0-9_]\.(?:{FILE_EXT}))(?![A-Za-z0-9])")
    if m:
        dataset_path = m.group(1)
        evidence["dataset_path"] = t.said(m)
        dataset_format = dataset_path.rsplit(".", 1)[1].lower()
    else:
        dataset_path, dataset_format = SYNTHETIC, "synthetic"
        auto += ["dataset_path", "dataset_format"]
        notes.append("No data file named: the evaluator will use seeded random instances, like the "
                     "knapsack template. Set dataset_path if the task scores against a real file.")

    # 1b. Mode B's LLMs. Read early and masked, so "qwen2.5-coder:14b" or "Claude 20%" is never
    # taken as a weight, a budget or a ratio.
    llm = dict(LLM_DEFAULTS)
    # Model names are ASCII ("qwen2.5-coder:14b"); explicit classes, because \w also matches the
    # Korean particle in "qwen2.5-coder:14b로".
    name = r"[A-Za-z0-9_.\-]"
    # The address goes first, so "localhost:1234" is never read as a model name.
    base_m = t.find(r"(https?://[^\s\"'`]*(?:localhost|127\.0\.0\.1|:\d{2,5})[^\s\"'`]*)")
    if base_m:
        llm["local_api_base"] = base_m.group(1).rstrip(".,;)")
        evidence["llm.local_api_base"] = t.said(base_m)
    local_m = t.find(rf"(?:ollama|올라마|lm\s*studio|로컬\s*(?:llm|모델)?|\blocal\s*(?:llm|model)?\b)\s*(?:모델|model)?\s*"
                     rf"(?:은|는|로|으로|을|를)?\s*[:=]?\s*[\"'`]?([A-Za-z0-9]{name}*(?:/{name}+)?:{name}+)") or \
        t.find(rf"(?<![A-Za-z0-9_.\-/])([A-Za-z]{name}*:(?:\d+(?:\.\d+)?b|latest|{name}*\d+(?:\.\d+)?b{name}*))"
               rf"(?![A-Za-z0-9_.\-])")
    if local_m:
        llm["local_model"] = local_m.group(1)
        evidence["llm.local_model"] = t.said(local_m)
    claude_w = t.find(r"(?:claude|클로드)\s*(?:api|모델|model)?\s*(?:비율|비중|share|weight|가중치)?\s*"
                      r"(?:은|는|을|를|로|으로|도)?\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(?:%|퍼센트|프로)")
    claude_off = t.find(r"(?:claude|클로드)\s*(?:api|모델|model)?\s*(?:는|은|도|를|을)?\s*(?:api\s*)?(?:과금\s*)?"
                        r"(?:없이|빼고|말고|제외|안\s*(?:써|쓰|씀)|사용\s*안|off\b|끄|꺼)|(?:no|without)\s+claude")
    claude_on = t.find(r"(?:claude|클로드)\s*(?:api|모델|model)?\s*(?:도|를|을|랑|와|과)?\s*"
                       r"(?:섞|같이|함께|추가|켜|사용|써|쓰|mix|on\b|enable)"
                       r"|(?:mix(?:\s+in)?|use|enable|add)\s+(?:the\s+)?claude")
    if claude_w and not claude_off:
        weight = round(_number(claude_w.group(1)) / 100, 4)
        if 0 < weight <= 1:
            llm["claude"], llm["claude_weight"] = True, weight
            evidence["llm.claude_weight"] = evidence["llm.claude"] = t.said(claude_w)
        else:
            notes.append(f"Claude share {claude_w.group(1)}% is outside (0, 100]; "
                         f"kept {LLM_DEFAULTS['claude_weight']:.0%}.")
            claude_on = claude_w
    if claude_off:
        evidence["llm.claude"] = t.said(claude_off)
    elif claude_on and not llm["claude"]:
        llm["claude"] = True
        evidence["llm.claude"] = t.said(claude_on)
    if llm["claude"]:
        share = "every call" if llm["claude_weight"] >= 1 else f"about {llm['claude_weight']:.0%} of the calls"
        notes.append(f"Claude is mixed into Mode B: {share} go to the paid Claude API ({llm['claude_model']}). "
                     f"Set ANTHROPIC_API_KEY before the run. Mode A is not affected.")
    for key, value in LLM_DEFAULTS.items():
        if f"llm.{key}" not in evidence and llm[key] == value:
            auto.append(f"llm.{key}")

    # 2. Explicit task name.
    name_m = t.find(r"(?:task[\s_-]*name|태스크\s*(?:이름|명)|작업\s*(?:이름|명))\s*[:=]?\s*([A-Za-z0-9_-]+)")
    if name_m:
        evidence["task_name"] = t.said(name_m)

    # 3. Numbers with a clear label. The held-out seed goes before the plain seed.
    guards: dict[str, Any] = {}

    def labelled(key: str, pattern: str, convert, default) -> None:
        mm = t.find(pattern)
        if mm:
            guards[key] = convert(mm)
            evidence[f"guards.{key}"] = t.said(mm)
        else:
            guards[key] = default
            auto.append(f"guards.{key}")

    labelled("held_out_seed", rf"(?:held[\s_-]*out|홀드\s*아웃|검증)\s*(?:용\s*)?(?:시드|seed)\s*[:=]?\s*(\d+)",
             lambda mm: int(mm.group(1)), DEFAULTS["held_out_seed"])
    labelled("deterministic_seed", r"(?:시드|seed)\s*(?:값|value)?\s*[:=]?\s*(\d+)",
             lambda mm: int(mm.group(1)), DEFAULTS["deterministic_seed"])

    def seconds(mm: re.Match) -> float | int:
        value = _number(mm.group("v") or mm.group("v2"))
        unit = (mm.group("u") or mm.group("u2") or "s").lower()
        value *= 60 if unit.startswith(("분", "m")) else 1
        return int(value) if value == int(value) else value

    labelled("timeout_seconds",
             rf"(?:타임\s*아웃|시간\s*제한|제한\s*시간|time[\s_-]*out|time\s*limit)\s*[:=]?\s*(?P<v>{NUM})\s*"
             rf"(?P<u>초|분|sec(?:onds?)?|s\b|min(?:utes?)?)?"
             rf"|(?P<v2>{NUM})\s*(?P<u2>초|분)\s*(?:제한|타임\s*아웃|안에|이내)",
             seconds, DEFAULTS["timeout_seconds"])
    # A bare "코드"/"code" label needs a unit ("코드 6500자"), so "코드 3개" is not read as a cap.
    labelled("max_code_chars",
             r"(?:max[\s_-]*code[\s_-]*chars)\s*[:=]?\s*(\d[\d,]*)"
             r"|(?:코드\s*(?:길이|크기)?\s*(?:상한|제한)?|code\s*(?:length|size)?\s*(?:limit|cap)?)\s*[:=]?\s*"
             r"(\d[\d,]*)\s*(?:자|글자|chars?|characters?)"
             r"|(\d[\d,]*)\s*(?:자|글자|chars?|characters?)\s*(?:이내|이하|제한|까지|limit|max)",
             lambda mm: int(_number(mm.group(1) or mm.group(2) or mm.group(3))), DEFAULTS["max_code_chars"])
    if guards["max_code_chars"] < 200:
        notes.append(f"max_code_chars {guards['max_code_chars']} is too small for a real program; reset to "
                     f"{DEFAULTS['max_code_chars']}.")
        guards["max_code_chars"] = DEFAULTS["max_code_chars"]
        evidence.pop("guards.max_code_chars", None)
        auto.append("guards.max_code_chars")
    if guards["held_out_seed"] == guards["deterministic_seed"]:
        guards["held_out_seed"] = guards["deterministic_seed"] + 1
        notes.append("The held-out seed equalled the evolution seed, so held-out data would not be unseen; "
                     f"held_out_seed set to {guards['held_out_seed']}.")
        evidence.pop("guards.held_out_seed", None)
        auto.append("guards.held_out_seed")

    def ratio(mm: re.Match) -> float:
        value = _number(mm.group("v") or mm.group("v2"))
        return value / 100 if value > 1 or (mm.group("pct") or mm.group("pct2")) else value

    labelled("held_out_ratio",
             rf"(?:held[\s_-]*out|홀드\s*아웃|검증\s*(?:셋|세트|데이터|용)?|테스트\s*(?:셋|세트)?|test[\s_-]*split|validation)"
             rf"\s*(?:비율|ratio|split)?\s*[:=]?\s*(?P<v>{NUM})\s*(?P<pct>%|퍼센트|프로)?"
             rf"|(?P<v2>{NUM})\s*(?P<pct2>%|퍼센트|프로)\s*(?:를|을|는|은)?\s*"
             rf"(?:held[\s_-]*out|홀드\s*아웃|검증|테스트|test)",
             ratio, DEFAULTS["held_out_ratio"])
    if not 0 < guards["held_out_ratio"] <= 0.5:
        notes.append(f"held_out_ratio {guards['held_out_ratio']} is outside (0, 0.5]; reset to "
                     f"{DEFAULTS['held_out_ratio']}. Keep most rows for evolution.")
        guards["held_out_ratio"] = DEFAULTS["held_out_ratio"]
        evidence.pop("guards.held_out_ratio", None)
        auto.append("guards.held_out_ratio")

    # 3b. Run budget. Read before the metrics, so "50세대" or "병렬 4" is never taken as a weight.
    # Patience goes first: "10세대 동안 개선 없으면" must not be read as the generation budget.
    budget: dict[str, Any] = {}

    def budget_number(key: str, pattern: str, low: int, high: int) -> None:
        mm = t.find(pattern)
        if mm:
            value = int(next(v for v in mm.groups() if v))
            if low <= value <= high:
                budget[key] = value
                evidence[f"budget.{key}"] = t.said(mm)
                return
            notes.append(f"budget.{key} {value} is outside [{low}, {high}]; reset to {BUDGET_DEFAULTS[key]}.")
        budget[key] = BUDGET_DEFAULTS[key]
        auto.append(f"budget.{key}")

    budget_number("plateau_generations",
                  r"(\d+)\s*(?:세대|번|회|generations?|iterations?|rounds?)\s*(?:동안|연속(?:으로)?)?\s*"
                  r"(?:개선|향상|진전|나아지지)\s*(?:이|가)?\s*(?:없으면|없을\s*때|안\s*되면|않으면)"
                  r"|(?:patience|plateau|조기\s*종료|early[\s_-]*stop(?:ping)?(?:[\s_-]*patience)?)\s*[:=]?\s*(\d+)"
                  r"|no\s+improvement\s+(?:for|in|after)\s+(\d+)",
                  1, 10000)
    budget_number("max_generations",
                  r"(\d+)\s*(?:세대|generations?|iterations?|rounds?|라운드|번\s*반복|회\s*반복)"
                  r"|(?:max[\s_-]*(?:generations|iterations)|세대\s*수|반복\s*횟수|generations?|iterations?)"
                  r"\s*(?:는|은)?\s*[:=]?\s*(\d+)",
                  1, 10000)
    budget_number("concurrency",
                  r"(?:병렬|동시\s*(?:실행|평가)?|concurrency|parallel(?:[\s_-]*evaluations?)?|workers?)\s*"
                  r"(?:은|는|로|으로)?\s*[:=]?\s*(\d+)"
                  r"|(\d+)\s*개?\s*(?:씩\s*)?(?:병렬|동시(?:에)?)|(\d+)\s*(?:parallel|concurrent)",
                  1, 64)
    if budget["plateau_generations"] >= budget["max_generations"]:
        notes.append(f"budget.plateau_generations ({budget['plateau_generations']}) is not below "
                     f"max_generations ({budget['max_generations']}), so early stopping never fires.")
    cascade_off = t.find(r"(?:cascade|캐스케이드|단계(?:별)?\s*평가|사전\s*평가)\s*(?:평가)?\s*(?:는|은)?\s*"
                         r"(?:끄|꺼|off|없이|안\s*해|false)|no\s+cascade")
    budget["cascade"] = not cascade_off
    if cascade_off:
        evidence["budget.cascade"] = t.said(cascade_off)
        notes.append("Cascade is off: every candidate gets the full evaluation, which costs more per generation.")
    else:
        auto.append("budget.cascade")

    fail_m = t.find(r"(?:failure[\s_-]*score|실패\s*점수)\s*[:=]?\s*(-?\d+(?:\.\d+)?(?:e[+-]?\d+)?)")

    # 4. Metrics, in the order the prompt names them, with any weight written right after.
    found: list[tuple[int, dict[str, Any], float | None]] = []
    for name, pattern, direction, transform in METRICS:
        for mm in t.find_all(pattern):
            if any(c["name"] == name for _, c, _ in found):
                continue
            weight = None
            w = re.match(rf"\s{{0,2}}(?:[:=(]\s*|가중치\s*)?({NUM})\s*(?:%|퍼센트|프로)?", t.masked[mm.end():])
            if w and not THRESHOLD_AFTER.match(t.masked[mm.end() + w.end():]):
                weight = _number(w.group(1))
                t.mask(mm.end(), mm.end() + w.end())
            found.append((mm.start(), {"name": name, "weight": 0.0, "direction": direction,
                                       "transform": transform}, weight))
            evidence[f"objective.components.{name}"] = t.said(mm)
    found.sort(key=lambda x: x[0])
    components = [c for _, c, _ in found]
    given = [w for _, _, w in found]

    if not components:
        components = [{"name": "task_score", "weight": 1.0, "direction": "maximize", "transform": "identity"}]
        given = [1.0]
        auto.append("objective.components")
        notes.append("No metric found in the prompt. Define how evaluator.py scores one answer in [0, 1] "
                     "and rename task_score to that metric.")

    # Weights not written next to each metric: try a list ("가중치 0.65, 0.35") or a ratio ("65:35", "7대3").
    if len(components) > 1 and all(w is None for w in given):
        lst = t.find(rf"(?:가중치|weights?)\s*(?:[:=]|는|은)?\s*[\[(]?\s*({NUM}(?:\s*,\s*{NUM})+)")
        rat = None if lst else t.find(rf"(?<![\d.])({NUM}(?:\s*(?::|/|대)\s*{NUM})+)(?![\d.])")
        src = lst or rat
        if src:
            parts = [_number(p) for p in re.split(r"\s*(?:,|:|/|대)\s*", src.group(1))]
            if len(parts) == len(components):
                given = parts
                evidence["objective.weights"] = t.said(src)
            else:
                notes.append(f"Found weights {parts} but {len(components)} metrics; using equal weights instead.")
    if any(w is None for w in given):
        known = [w for w in given if w is not None]
        scale = 100.0 if any(w > 1 for w in known) else 1.0   # "정확도 65%" -> percents
        rest = scale - sum(known)
        missing = sum(1 for w in given if w is None)
        if rest <= 0:   # stated weights already use up the whole score: fall back to equal weights
            notes.append(f"Stated weights {known} leave nothing for the other metrics; using equal weights.")
            given = [1.0] * len(given)
        else:
            given = [w if w is not None else rest / missing for w in given]
        if len(components) > 1:
            auto.append("objective.components[].weight")
            if missing == len(components):
                notes.append("No weights stated: all metrics weigh the same. Confirm with the user.")
    if any(w <= 0 for w in given):
        notes.append(f"Weights {given} include zero or less; using equal weights.")
        given = [1.0] * len(given)
    total = sum(given) or 1.0
    weights = [round(w / total, 4) for w in given]
    weights[-1] = round(1.0 - sum(weights[:-1]), 4)    # exact sum of 1 after rounding
    for c, w in zip(components, weights):
        c["weight"] = w

    if len(components) > MAX_RECOMMENDED_METRICS:
        notes.append(f"{len(components)} metrics found; 3 to 5 is the usual limit. With more, each weight is "
                     "small and the search cannot tell which one to improve. Drop or merge some.")

    strategy = "COMPOSITE_MULTI_OBJECTIVE" if len(components) > 1 else "SINGLE_OBJECTIVE"
    if len(components) == 1 and re.search(r"복합|composite|가중\s*합|weighted\s*sum", prompt, re.I):
        notes.append("A composite score was asked for, but only one metric was found. Add the other metrics.")

    if fail_m:
        failure_score = float(fail_m.group(1))
        evidence["objective.failure_score"] = t.said(fail_m)
    else:
        failure_score = DEFAULTS["failure_score"]
        auto.append("objective.failure_score")

    # 5. Runtime is a MAP-Elites feature, never part of the score (SKILL.md: keep the score deterministic).
    rt = t.find(RUNTIME)
    if rt:
        evidence["features.runtime_ms"] = t.said(rt)
        notes.append("Speed was asked for. runtime_ms stays a MAP-Elites feature, not part of combined_score, "
                     "because timings are noisy. To optimise speed itself, score a deterministic proxy such "
                     "as an operation count.")
    else:
        auto.append("features")

    # 6. Group split key: rows sharing this column stay on the same side of the held-out split.
    g = t.find(r"(?:group[\s_-]*split[\s_-]*key|group[\s_-]*key|group\s*by|그룹\s*키|그룹)\s*[:=]?\s*[`'\"]?"
               r"([A-Za-z_][A-Za-z0-9_]*)") \
        or t.find(r"(?<![A-Za-z0-9_])[`'\"]?([A-Za-z_][A-Za-z0-9_]*)[`'\"]?\s*(?:기준|단위|별)\s*(?:으로|로)?\s*"
                  r"(?:분리|나눠|나누|스플릿|split|그룹)")
    if g:
        guards["group_split_key"] = g.group(1)
        evidence["guards.group_split_key"] = t.said(g)
    else:
        guards["group_split_key"] = NO_GROUP
        auto.append("guards.group_split_key")

    # 7. Forbidden imports.
    forbidden: list[str] = []
    pure = t.find(r"순수\s*(?:한\s*)?파이썬|pure[\s-]*python|표준\s*라이브러리\s*만|stdlib[\s-]*only"
                  r"|standard\s*library\s*only|외부\s*라이브러리\s*(?:금지|없이|쓰지|사용\s*금지)")
    if pure:
        forbidden += HEAVY_LIBS
        evidence["guards.forbidden_imports"] = t.said(pure)
    lib = "(?:" + "|".join(sorted((re.escape(n) for n in KNOWN_LIBS), key=len, reverse=True)) + r")\b"
    libs = rf"({lib}(?:\s*(?:,\s*and|,|/|·|・|&|\+|와|과|및|and|or|랑|이랑)\s*{lib})*)"   # "sklearn, torch", "sklearn·torch"
    for mm in t.find_all(rf"\b{libs}\s*(?:은|는|도|이나|나)?\s*(?:금지|사용\s*금지|쓰지\s*마|쓰지\s*말|없이|빼고)"
                         rf"|\b(?:no|without|forbid|ban|block)\s+{libs}"):
        for raw in re.findall(lib, mm.group(1) or mm.group(2), re.I):
            forbidden.append(LIB_ALIASES.get(raw.lower(), raw.lower()))
        evidence["guards.forbidden_imports"] = (evidence.get("guards.forbidden_imports", "") + " | " + t.said(mm)).strip(" |")
    listed = t.find(r"(?:forbidden[\s_-]*imports?|금지\s*(?:라이브러리|모듈|import))\s*[:=]\s*\[?([\w\s,.-]+)\]?")
    if listed:
        forbidden += [LIB_ALIASES.get(x.lower(), x.lower()) for x in re.split(r"[\s,]+", listed.group(1)) if x]
        evidence["guards.forbidden_imports"] = (evidence.get("guards.forbidden_imports", "") + " | " + t.said(listed)).strip(" |")
    guards["forbidden_imports"] = sorted(set(forbidden))
    if not forbidden:
        auto.append("guards.forbidden_imports")

    # 8. BLIND_MODE: on unless the prompt clearly turns it off (the template default is on).
    off = t.find(r"blind[\s_-]*(?:mode)?\s*(?:[:=]\s*)?(?:off|false|끄|꺼|해제)|블라인드\s*(?:모드)?\s*(?:를\s*)?(?:끄|꺼|해제|off)"
                 r"|공개\s*데이터|public\s*(?:data|dataset)")
    on = None if off else t.find(r"개인\s*정보|민감|비공개|gdpr|dsgvo|\birb\b|참여자|participant|\bpii\b|blind|블라인드")
    guards["blind_mode"] = not off
    if off or on:
        evidence["guards.blind_mode"] = t.said(off or on)
    else:
        auto.append("guards.blind_mode")
    if off:
        notes.append("BLIND_MODE is off: error messages may show raw data values. Only do this with public data.")

    # 8b. Verification mode and reward-hacking guards. All default to the evaluator template's values.
    strict = t.find(r"엄격(?:하게|한)?\s*(?:검증|채점|모드)?|\bstrict\b|하나라도\s*틀리면|all[\s-]*or[\s-]*nothing")
    partial = None if strict else t.find(r"부분\s*(?:점수|정답|credit)|partial(?:\s*credit)?")
    guards["verification_mode"] = "strict" if strict else "partial"
    if strict or partial:
        evidence["guards.verification_mode"] = t.said(strict or partial)
    else:
        auto.append("guards.verification_mode")

    def switch(key: str, off_pattern: str) -> None:
        mm = t.find(off_pattern)
        guards[key] = not mm
        if mm:
            evidence[f"guards.{key}"] = t.said(mm)
            notes.append(f"guards.{key} is off at the user's request; that reopens a known reward hack.")
        else:
            auto.append(f"guards.{key}")

    switch("check_outside_block", r"(?:evolve[\s_-]*block|블록)\s*(?:밖|바깥|외부|outside)\s*(?:도|은|는)?\s*(?:수정|변경|바꿔도|허용|allow)")
    switch("block_introspection", r"(?:introspection|인트로스펙션|getattr|\bsys\b|\bos\b|파일\s*(?:접근|읽기))\s*(?:모듈\s*)?"
                                  r"(?:은|는|도)?\s*(?:허용|써도|사용\s*가능|allow(?:ed)?)")
    switch("check_determinism", r"(?:결정론|재현성|determinism)\s*(?:체크|검사|check)?\s*(?:은|는)?\s*(?:끄|꺼|off|없이|안\s*해)")
    if guards["check_determinism"] and re.search(r"무작위|랜덤|random|확률적|stochastic|몬테\s*카를로|monte\s*carlo",
                                                  prompt, re.I):
        notes.append("Randomness was mentioned: candidates must seed it (random.Random(seed)), because "
                     "CHECK_DETERMINISM rejects a program whose answers change between runs.")

    # 9. Validation / verification / evaluation switches and slice insights.
    vve: dict[str, Any] = {"validate_output_type": True, "reject_nan_inf": True}
    auto += ["vve_pipeline.validate_output_type", "vve_pipeline.reject_nan_inf"]
    ins_off = t.find(r"(?:인사이트|insights?|슬라이스|진단)\s*(?:는|은)?\s*(?:끄|꺼|없이|off|빼)")
    ins_on = None if ins_off else t.find(r"인사이트|insights?|슬라이스|slices?|진단|diagnos", mask=False)
    vve["emit_slice_insights"] = not ins_off
    if ins_off or ins_on:
        evidence["vve_pipeline.emit_slice_insights"] = t.said(ins_off or ins_on)
    else:
        auto.append("vve_pipeline.emit_slice_insights")
    # Columns to break the score down by: "slice keys: language, axis" or "language별".
    sl = t.find(r"(?:slice[\s_-]*keys?|slices?\s*by|슬라이스\s*(?:키)?)\s*[:=]?\s*"
                r"([A-Za-z_][A-Za-z0-9_]*(?:\s*[,/]\s*[A-Za-z_][A-Za-z0-9_]*)*)")
    keys = re.split(r"\s*[,/]\s*", sl.group(1)) if sl else []
    keys += [mm.group(1) for mm in t.find_all(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)\s*별")]
    vve["slice_keys"] = list(dict.fromkeys(keys))
    if vve["slice_keys"]:
        evidence["vve_pipeline.slice_keys"] = ", ".join(vve["slice_keys"])
    else:
        auto.append("vve_pipeline.slice_keys")

    # 10. Constraints stated in words.
    constraints = []
    for text, pattern in CONSTRAINTS:
        mm = re.search(pattern, prompt, re.I)
        if mm:
            constraints.append(text)
            evidence[f"constraints.{len(constraints) - 1}"] = mm.group(0).strip()

    # 11. Task name: --task-name, then "task name: x", then data file + first metric.
    if task_name:
        name = _slug(task_name)
    elif name_m:
        name = _slug(name_m.group(1))
    else:
        stem = Path(dataset_path.replace("\\", "/")).stem if dataset_path != SYNTHETIC else ""
        name = _slug(f"{stem}_{components[0]['name']}" if stem else components[0]["name"]) \
            if components[0]["name"] != "task_score" else "optimization_task"
        auto.append("task_name")

    return {
        "spec_version": SPEC_VERSION,
        "task_name": name,
        "source_prompt": prompt.strip(),
        "dataset_path": dataset_path,
        "dataset_format": dataset_format,
        "evaluation_strategy": strategy,
        "objective": {
            "primary_metric": "combined_score",
            "direction": "maximize",
            "combined_score_range": [0.0, 1.0],
            "components": components,
            "failure_score": failure_score,
        },
        "features": DEFAULT_FEATURES,
        "guards": {
            "max_code_chars": guards["max_code_chars"],
            "timeout_seconds": guards["timeout_seconds"],
            "held_out_ratio": round(guards["held_out_ratio"], 4),
            "held_out_seed": guards["held_out_seed"],
            "group_split_key": guards["group_split_key"],
            "forbidden_imports": guards["forbidden_imports"],
            "blind_mode": guards["blind_mode"],
            "deterministic_seed": guards["deterministic_seed"],
            "verification_mode": guards["verification_mode"],
            "check_outside_block": guards["check_outside_block"],
            "block_introspection": guards["block_introspection"],
            "check_determinism": guards["check_determinism"],
        },
        "vve_pipeline": vve,
        "budget": budget,
        "llm": llm,
        "constraints": constraints,
        "auto_filled_defaults": sorted(set(auto)),
        "evidence": evidence,
        "review_notes": notes,
    }


# ---------------------------------------------------------------- validation

_TOP = {"spec_version": str, "task_name": str, "source_prompt": str, "dataset_path": str,
        "dataset_format": str, "evaluation_strategy": str, "objective": dict, "features": list,
        "guards": dict, "vve_pipeline": dict, "budget": dict, "constraints": list,
        "auto_filled_defaults": list, "evidence": dict, "review_notes": list}
_BUDGET = {"max_generations": int, "concurrency": int, "plateau_generations": int, "cascade": bool}
# Optional, so specs written before 1.6.0 stay valid; scaffold_evolve.py then uses LLM_DEFAULTS.
_LLM = {"local_model": str, "local_api_base": str, "claude": bool, "claude_model": str,
        "claude_weight": (int, float)}
_GUARDS = {"max_code_chars": int, "timeout_seconds": (int, float), "held_out_ratio": (int, float),
           "held_out_seed": int, "group_split_key": str, "forbidden_imports": list,
           "blind_mode": bool, "deterministic_seed": int, "verification_mode": str,
           "check_outside_block": bool, "block_introspection": bool, "check_determinism": bool}
_VVE = {"validate_output_type": bool, "reject_nan_inf": bool, "emit_slice_insights": bool, "slice_keys": list}


def _nulls(value: Any, path: str = "") -> list[str]:
    """Paths of every null in the spec. Zero-null means this list must be empty."""
    if value is None:
        return [path or "<root>"]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _nulls(v, f"{path}.{k}" if path else k)]
    if isinstance(value, list):
        return [p for i, v in enumerate(value) for p in _nulls(v, f"{path}[{i}]")]
    return []


def _typed(section: dict, schema: dict, prefix: str, errors: list[str]) -> None:
    for key, kind in schema.items():
        if key not in section:
            errors.append(f"missing field {prefix}{key}")
        # bool is a subclass of int, so reject it explicitly where a number is expected.
        elif not isinstance(section[key], kind) or (kind is not bool and isinstance(section[key], bool)):
            errors.append(f"{prefix}{key} has the wrong type ({type(section[key]).__name__})")
    for key in section:
        if key not in schema:
            errors.append(f"unknown field {prefix}{key}")


def validate_spec(spec: Any) -> list[str]:
    """Returns every problem found; an empty list means the spec is usable."""
    if not isinstance(spec, dict):
        return ["spec must be a JSON object"]
    errors = [f"null value at {p}" for p in _nulls(spec)]
    if errors:
        return errors
    _typed({k: v for k, v in spec.items() if k != "llm"}, _TOP, "", errors)
    if errors:
        return errors
    if "llm" in spec:
        if not isinstance(spec["llm"], dict):
            return ["llm must be an object"]
        _typed(spec["llm"], _LLM, "llm.", errors)
        if errors:
            return errors
        llm = spec["llm"]
        if not 0 < llm["claude_weight"] <= 1:
            errors.append("llm.claude_weight must be in (0, 1]")
        if not re.fullmatch(r"https?://[!#-~]+", llm["local_api_base"]):   # printable ASCII, no quote
            errors.append("llm.local_api_base must be an http(s) URL")
        for key in ("local_model", "claude_model"):
            if not llm[key].strip() or not llm[key].isascii() or '"' in llm[key]:
                errors.append(f"llm.{key} must be a non-empty ASCII model name without quotes")

    if not re.fullmatch(r"[a-z0-9_]+", spec["task_name"]):
        errors.append("task_name must be lowercase letters, digits and underscores")
    if spec["evaluation_strategy"] not in ("SINGLE_OBJECTIVE", "COMPOSITE_MULTI_OBJECTIVE"):
        errors.append("evaluation_strategy must be SINGLE_OBJECTIVE or COMPOSITE_MULTI_OBJECTIVE")
    for key in ("dataset_path", "dataset_format", "task_name"):
        if not spec[key].strip():
            errors.append(f"{key} is empty; use a real value or the documented default")

    obj = spec["objective"]
    _typed(obj, {"primary_metric": str, "direction": str, "combined_score_range": list,
                 "components": list, "failure_score": (int, float)}, "objective.", errors)
    if errors:
        return errors
    if obj["primary_metric"] != "combined_score" or obj["direction"] != "maximize":
        errors.append("objective must be combined_score, maximize (evolve_local.py keeps the highest score)")
    if obj["combined_score_range"] != [0.0, 1.0]:   # 0 == 0.0 in Python, so [0, 1] passes too
        errors.append("objective.combined_score_range must be [0.0, 1.0]")
    comps = obj["components"]
    if not comps:
        errors.append("objective.components needs at least one metric")
    names = set()
    for i, c in enumerate(comps):
        p = f"objective.components[{i}]."
        if not isinstance(c, dict):
            errors.append(f"{p[:-1]} must be an object")
            continue
        _typed(c, {"name": str, "weight": (int, float), "direction": str, "transform": str}, p, errors)
        if errors:
            continue
        if c["name"] in names:
            errors.append(f"{p}name {c['name']} appears twice")
        names.add(c["name"])
        if not 0 < c["weight"] <= 1:
            errors.append(f"{p}weight must be in (0, 1]")
        if c["direction"] not in ("maximize", "minimize"):
            errors.append(f"{p}direction must be maximize or minimize")
        if c["transform"] not in TRANSFORMS:
            errors.append(f"{p}transform must be one of {sorted(TRANSFORMS)}")
    if comps and not errors and abs(sum(c["weight"] for c in comps) - 1.0) > 1e-3:
        errors.append("objective.components weights must sum to 1")
    expected = "COMPOSITE_MULTI_OBJECTIVE" if len(comps) > 1 else "SINGLE_OBJECTIVE"
    if comps and spec["evaluation_strategy"] != expected:
        errors.append(f"evaluation_strategy should be {expected} for {len(comps)} component(s)")
    if obj["failure_score"] >= 0:
        errors.append("objective.failure_score must be below 0, the lowest valid combined_score; "
                      "otherwise a crash can tie with a real answer")

    _typed(spec["guards"], _GUARDS, "guards.", errors)
    _typed(spec["vve_pipeline"], _VVE, "vve_pipeline.", errors)
    _typed(spec["budget"], _BUDGET, "budget.", errors)
    if errors:
        return errors
    b = spec["budget"]
    if not 1 <= b["max_generations"] <= 10000:
        errors.append("budget.max_generations must be in [1, 10000]")
    if not 1 <= b["concurrency"] <= 64:
        errors.append("budget.concurrency must be in [1, 64]")
    if not 1 <= b["plateau_generations"] <= 10000:
        errors.append("budget.plateau_generations must be in [1, 10000]")
    g = spec["guards"]
    if g["max_code_chars"] < 200:
        errors.append("guards.max_code_chars below 200 leaves no room for a real program")
    if not 0 < g["timeout_seconds"] <= 3600:
        errors.append("guards.timeout_seconds must be in (0, 3600]")
    if not 0 < g["held_out_ratio"] <= 0.5:
        errors.append("guards.held_out_ratio must be in (0, 0.5]")
    if g["verification_mode"] not in ("partial", "strict"):
        errors.append("guards.verification_mode must be partial or strict")
    if g["held_out_seed"] == g["deterministic_seed"]:
        errors.append("guards.held_out_seed must differ from deterministic_seed, or held-out data is not unseen")
    if not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z_][\w.]*", x) for x in g["forbidden_imports"]):
        errors.append("guards.forbidden_imports must be module names")
    if not all(isinstance(x, str) and x for x in spec["vve_pipeline"]["slice_keys"]):
        errors.append("vve_pipeline.slice_keys must be non-empty strings")
    if not all(isinstance(x, str) and x for x in spec["features"]):
        errors.append("features must be metric names")
    for key in ("constraints", "auto_filled_defaults", "review_notes"):
        if not all(isinstance(x, str) for x in spec[key]):
            errors.append(f"{key} must be a list of strings")
    return errors


def spec_warnings(spec: dict) -> list[str]:
    """Things a valid spec allows but a person should look at. Call only on a valid spec."""
    warnings = []
    comps = spec["objective"]["components"]
    if len(comps) > MAX_RECOMMENDED_METRICS:
        warnings.append(f"{len(comps)} metrics in combined_score; 3 to 5 is the usual limit, because with more "
                        "each weight is too small for the search to tell which one to improve")
    for c in comps:
        if len(comps) > 1 and c["weight"] < 0.05:
            warnings.append(f"metric {c['name']} weighs {c['weight']}; it barely moves combined_score")
    b = spec["budget"]
    if b["plateau_generations"] >= b["max_generations"]:
        warnings.append("budget.plateau_generations is not below max_generations, so early stopping never fires")
    llm = spec.get("llm", LLM_DEFAULTS)
    if llm["claude"]:
        warnings.append(f"llm.claude is on: about {min(llm['claude_weight'], 1):.0%} of Mode B's LLM calls go to "
                        f"the paid Claude API; set it to false for a free run with the local model only")
    return warnings


# ---------------------------------------------------------------- command line

def _read_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8")
    if args.prompt and args.prompt != "-":
        return args.prompt
    return sys.stdin.read()


def main() -> None:
    # Windows consoles default to a legacy code page; force UTF-8 so Korean prints.
    for stream in (sys.stdout, sys.stdin):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Plain-language request -> task_spec.json")
    sub = p.add_subparsers(dest="action", required=True)
    pp = sub.add_parser("parse", help="turn a request into a spec")
    pp.add_argument("prompt", nargs="?", help="the request; '-' or nothing reads stdin")
    pp.add_argument("--prompt-file", help="read the request from a UTF-8 text file")
    pp.add_argument("--task-name", help="override the task name")
    pp.add_argument("-o", "--output", help="write the spec here (never overwrites; use --force)")
    pp.add_argument("--force", action="store_true", help="overwrite --output if it exists")
    pv = sub.add_parser("validate", help="check a spec file")
    pv.add_argument("spec", help="path to task_spec.json")
    a = p.parse_args()

    if a.action == "parse":
        prompt = _read_prompt(a)
        if not prompt.strip():
            raise SystemExit("empty request: pass it as an argument, with --prompt-file, or on stdin")
        spec = parse_prompt(prompt, a.task_name)
        errors = validate_spec(spec)
        if errors:   # a bug in the parser, not in the request
            raise SystemExit("parser produced an invalid spec: " + "; ".join(errors))
        text = json.dumps(spec, indent=2, ensure_ascii=False)
        if a.output:
            out = Path(a.output)
            if out.exists() and not a.force:
                raise SystemExit(f"{out} exists; pass --force to overwrite")
            out.write_text(text + "\n", encoding="utf-8", newline="")
        print(text)
    else:
        try:
            spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"valid": False, "errors": [f"cannot read spec: {exc}"]}, indent=2))
            sys.exit(1)
        errors = validate_spec(spec)
        warnings = [] if errors else spec_warnings(spec)
        print(json.dumps({"valid": not errors, "errors": errors, "warnings": warnings}, indent=2, ensure_ascii=False))
        sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
