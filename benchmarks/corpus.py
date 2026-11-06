"""benchmarks/corpus.py — ground-truth corpus for the offline heuristic audit.

Each entry pairs a source snippet with the findings that *should* be reported.
The expected list is the ground truth: a missed entry is a false negative, and
anything reported that is not listed is a false positive.

Entries marked ``clean=True`` are the false-positive control group: they contain
no defect the tool claims to detect, so any finding on them is noise.

Scope and honesty: this is a small, hand-written corpus. It measures the
offline heuristics (`lmtrust audit --offline`), not the LLM audit, and it is a
regression baseline — not evidence of real-world precision. See
``benchmarks/README.md``.
"""

from __future__ import annotations

from typing import Any

# Expected titles must match lmtrust.heuristics exactly.
DIV_ZERO = "Division by literal zero"
MUTABLE_DEFAULT = "Mutable default argument is shared between calls"
BARE_EXCEPT = "Bare except swallows every exception"
SWALLOWED = "Exception silently swallowed by 'pass'"
EQ_NONE = "Identity compared with '==' instead of 'is'"
UNREACHABLE = "Unreachable code after a terminating statement"
ASSERT_GUARD = "'assert' used to validate a parameter"
WHILE_TRUE = "'while True' without any exit path"
INCONSISTENT_RETURN = "Function returns a value on some paths and None on others"
EVAL = "Dynamic code execution via 'eval()'"
OS_SYSTEM = "Shell command construction via 'os.system()'"
SHELL_TRUE = "subprocess call with shell=True"
PICKLE = "Unpickling data executes arbitrary code"
YAML_LOAD = "yaml.load() without an explicit safe Loader"
TODO = "Unresolved TODO marker"
PARSE_ERROR = "File does not parse"
TAINT_SINK = "Untrusted input reaches 'eval()'"
TAINT_CROSS = "Untrusted input reaches a sink through 'run_query()'"


CORPUS: list[dict[str, Any]] = [
    # ── Defective snippets ───────────────────────────────────────────────
    {
        "name": "divide_by_zero",
        "clean": False,
        "source": (
            "def average(total, count):\n"
            "    return total / 0\n"
        ),
        "expected": [DIV_ZERO],
    },
    {
        "name": "mutable_default_accumulator",
        "clean": False,
        "source": (
            "def collect(item, bucket=[]):\n"
            "    bucket.append(item)\n"
            "    return bucket\n"
        ),
        "expected": [MUTABLE_DEFAULT],
    },
    {
        "name": "bare_except_swallows_keyboard_interrupt",
        "clean": False,
        "source": (
            "def load(path):\n"
            "    try:\n"
            "        return open(path).read()\n"
            "    except:\n"
            "        return ''\n"
        ),
        "expected": [BARE_EXCEPT],
    },
    {
        "name": "exception_swallowed_silently",
        "clean": False,
        "source": (
            "def purge(entries):\n"
            "    for e in entries:\n"
            "        try:\n"
            "            e.unlink()\n"
            "        except OSError:\n"
            "            pass\n"
        ),
        "expected": [SWALLOWED],
    },
    {
        "name": "equality_against_none",
        "clean": False,
        "source": (
            "def is_missing(value):\n"
            "    return value == None\n"
        ),
        "expected": [EQ_NONE],
    },
    {
        "name": "unreachable_after_return",
        "clean": False,
        "source": (
            "def compute():\n"
            "    return 1\n"
            "    log('done')\n"
        ),
        "expected": [UNREACHABLE],
    },
    {
        "name": "assert_as_validation",
        "clean": False,
        "source": (
            "def withdraw(balance, amount):\n"
            "    assert amount > 0\n"
            "    return balance - amount\n"
        ),
        "expected": [ASSERT_GUARD],
    },
    {
        "name": "infinite_loop_no_exit",
        "clean": False,
        "source": (
            "def serve(handler):\n"
            "    while True:\n"
            "        handler()\n"
        ),
        "expected": [WHILE_TRUE],
    },
    {
        "name": "inconsistent_returns",
        "clean": False,
        "source": (
            "def find(items, wanted):\n"
            "    if wanted in items:\n"
            "        return wanted\n"
            "    return\n"
        ),
        "expected": [INCONSISTENT_RETURN],
    },
    {
        "name": "eval_of_input",
        "clean": False,
        "source": (
            "def parse(expression):\n"
            "    return eval(expression)\n"
        ),
        "expected": [EVAL],
    },
    {
        "name": "shell_injection_os_system",
        "clean": False,
        "source": (
            "import os\n"
            "def tail(name):\n"
            "    return os.system('tail -n 10 ' + name)\n"
        ),
        "expected": [OS_SYSTEM],
    },
    {
        "name": "subprocess_shell_true",
        "clean": False,
        "source": (
            "import subprocess\n"
            "def branches(repo):\n"
            "    return subprocess.run('git branch ' + repo, shell=True)\n"
        ),
        "expected": [SHELL_TRUE],
    },
    {
        "name": "untrusted_pickle",
        "clean": False,
        "source": (
            "import pickle\n"
            "def restore(blob):\n"
            "    return pickle.loads(blob)\n"
        ),
        "expected": [PICKLE],
    },
    {
        "name": "yaml_without_safe_loader",
        "clean": False,
        "source": (
            "import yaml\n"
            "def read_config(text):\n"
            "    return yaml.load(text)\n"
        ),
        "expected": [YAML_LOAD],
    },
    {
        "name": "leftover_marker",
        "clean": False,
        # Markers are opt-in: they are not defects and dominated the noise on
        # real code (115 findings across 219k lines of third-party code).
        "include_markers": True,
        "source": (
            "def price(net):\n"
            "    # TODO: apply tax rules\n"
            "    return net\n"
        ),
        "expected": [TODO],
    },
    {
        "name": "syntax_error",
        "clean": False,
        "source": "def broken(:\n    return 1\n",
        "expected": [PARSE_ERROR],
    },
    {
        # Two defects in one file: recall must not collapse to one-per-file.
        "name": "two_defects_in_one_file",
        "clean": False,
        "source": (
            "def ratio(a, b=1):\n"
            "    if b == None:\n"
            "        return 0\n"
            "    return a / 0\n"
        ),
        "expected": [EQ_NONE, DIV_ZERO],
    },
    # ── False-positive controls (nothing should be reported) ─────────────
    {
        "name": "clean_arithmetic",
        "clean": True,
        "source": (
            "def add(a: int, b: int) -> int:\n"
            "    return a + b\n"
        ),
        "expected": [],
    },
    {
        "name": "clean_guarded_division",
        "clean": True,
        "source": (
            "def safe_divide(a, b):\n"
            "    if b == 0:\n"
            "        raise ValueError('division by zero')\n"
            "    return a / b\n"
        ),
        "expected": [],
    },
    {
        "name": "clean_exception_with_logging",
        "clean": True,
        "source": (
            "import logging\n"
            "def fetch(client, key):\n"
            "    try:\n"
            "        return client.get(key)\n"
            "    except TimeoutError as exc:\n"
            "        logging.warning('timed out: %s', exc)\n"
            "        return None\n"
        ),
        "expected": [],
    },
    {
        "name": "clean_immutable_defaults",
        "clean": True,
        "source": (
            "def retry(times=3, delay=0.5, label=None):\n"
            "    return (times, delay, label)\n"
        ),
        "expected": [],
    },
    {
        "name": "clean_class_with_state",
        "clean": True,
        "source": (
            "class Counter:\n"
            "    def __init__(self):\n"
            "        self._value = 0\n"
            "\n"
            "    def increment(self):\n"
            "        self._value += 1\n"
            "        return self._value\n"
        ),
        "expected": [],
    },
    {
        "name": "clean_subprocess_no_shell",
        "clean": True,
        "source": (
            "import subprocess\n"
            "def status():\n"
            "    return subprocess.run(['git', 'status'], capture_output=True, check=False)\n"
        ),
        "expected": [],
    },
    # ── Taint analysis: the value travelling to the sink ─────────────────
    {
        # Both passes fire and answer different questions: "eval is present"
        # (pattern) and "attacker data reaches it" (taint).
        "name": "taint_direct_into_sink",
        "clean": False,
        "source": (
            "def handler():\n"
            "    return eval(input())\n"
        ),
        "expected": [EVAL, TAINT_SINK],
    },
    {
        # The flow crosses a function boundary — a same-line scan cannot see it.
        "name": "taint_across_a_function_boundary",
        "clean": False,
        "source": (
            "def run_query(sql):\n"
            "    return cursor.execute(sql)\n"
            "\n"
            "def handler():\n"
            "    user = input('query: ')\n"
            "    return run_query(user)\n"
        ),
        "expected": [TAINT_CROSS],
    },
    {
        "name": "clean_literal_sink_argument",
        "clean": True,
        "source": (
            "import os\n"
            "def run():\n"
            "    return os.system('ls -la')\n"
        ),
        "expected": [],
    },
    {
        # Sanitised input must not be reported as a flow to a query sink.
        "name": "clean_sanitized_input",
        "clean": True,
        "source": (
            "import shlex\n"
            "def run(cursor):\n"
            "    name = shlex.quote(input())\n"
            "    return cursor.execute('SELECT * FROM t WHERE n=' + name)\n"
        ),
        "expected": [],
    },
    {
        "name": "clean_tainted_value_only_logged",
        "clean": True,
        "source": (
            "import logging\n"
            "def run():\n"
            "    value = input()\n"
            "    logging.info('got %s', value)\n"
            "    return 1\n"
        ),
        "expected": [],
    },
    {
        # Rules are allowed to depend on context: `assert` is a defect in
        # library code but the primary idiom in a pytest file. Dogfooding showed
        # the rule firing 3119 times on this project's own test suite before
        # this distinction existed.
        "name": "clean_pytest_style_test_file",
        "filename": "tests/test_calculator.py",
        "clean": True,
        "source": (
            "def test_add():\n"
            "    assert add(1, 2) == 3\n"
            "\n"
            "def test_divide_by_zero():\n"
            "    try:\n"
            "        divide(1, 0)\n"
            "    except ZeroDivisionError:\n"
            "        assert True\n"
        ),
        "expected": [],
    },
    {
        # Same construct outside a test file must still be reported.
        "name": "assert_in_library_code_is_still_flagged",
        "filename": "src/calculator.py",
        "clean": False,
        "source": (
            "def withdraw(balance, amount):\n"
            "    assert amount > 0\n"
            "    return balance - amount\n"
        ),
        "expected": [ASSERT_GUARD],
    },
    {
        "name": "clean_loop_with_break",
        "clean": True,
        "source": (
            "def first_negative(values):\n"
            "    for value in values:\n"
            "        if value < 0:\n"
            "            return value\n"
            "    return None\n"
        ),
        "expected": [],
    },
]
