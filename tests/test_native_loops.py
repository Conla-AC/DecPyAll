"""Loop and in-place semantics recovery requires exact recompilation."""

import unittest

from pydecall.backends.native import translate
from pydecall.validation.recompile import verify


class NativeLoopTests(unittest.TestCase):
    def test_for_loops(self):
        sources = [
            (
                "def total(xs):\n    result = 0\n    for x in xs:\n        resul"
                "t += x\n    return result\n"
            ),
            (
                "def total(n):\n    result = 0\n    for x in range(n):\n        "
                "result = result + x\n    return result\n"
            ),
            "for x in xs:\n    y = x\n",
            "def f(xs):\n    for x in xs:\n        print(x)\n    return None\n",
            (
                "def f(xs, ys):\n    total = 0\n    for x in xs:\n        for y "
                "in ys:\n            total += x * y\n    return total\n"
            ),
            (
                "def f(xs):\n    total = 0\n    for x in xs:\n        if x > 0:\n"
                "            total += x\n        else:\n            total -= x\n"
                "    return total\n"
            ),
        ]
        self.check_roundtrips(sources)

    def test_while_loops(self):
        sources = [
            "def f(n):\n    while n:\n        n = n - 1\n    return n\n",
            "def f(n):\n    while n > 0:\n        n -= 1\n    return n\n",
            "def f(n):\n    while not n:\n        n = n + 1\n    return n\n",
            "def f(n):\n    while n is not None:\n        n = None\n    return n\n",
            "while n:\n    n -= 1\n",
            (
                "def f(n):\n    total = 0\n    while n > 0:\n        if n > 2:\n "
                "           total += n\n        n -= 1\n    return total\n"
            ),
            (
                "def f(n):\n    while n:\n        m = n\n        while m:\n      "
                "      m -= 1\n        n -= 1\n    return n\n"
            ),
        ]
        self.check_roundtrips(sources)

    def check_roundtrips(self, sources):
        for source in sources:
            with self.subTest(source=source):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                recovered = translate(original)
                self.assertTrue(verify(original, recovered), recovered)

    def test_break_retains_its_exit(self):
        source = (
            "def f(xs):\n    for x in xs:\n        if x:\n            break\n"
            "    return 1\n"
        )
        self.check_roundtrips([source])

    def test_break_and_else(self):
        self.check_roundtrips(
            [
                (
                    "def f(xs):\n    total = 0\n    for x in xs:\n        if x < 0:\n"
                    "            break\n        total += x\n    return total\n"
                ),
                (
                    "def f(xs):\n    total = 0\n    for x in xs:\n        if x < 0:\n"
                    "            break\n        total += x\n    else:\n        total"
                    " += 10\n    return total\n"
                ),
                (
                    "def f(xs):\n    total = 0\n    for x in xs:\n        if x < 0:\n"
                    "            break\n        total += x\n    else:\n        total"
                    " += 10\n    print(total)\n    return total\n"
                ),
                (
                    "def f(xs, ys):\n    total = 0\n    for x in xs:\n        for y "
                    "in ys:\n            if y < 0:\n                break\n         "
                    "   total += y\n        total += x\n    return total\n"
                ),
            ]
        )

    def test_continue_retains_exact_control_flow(self):
        source = (
            "def f(xs):\n    for x in xs:\n        if x:\n            contin"
            "ue\n        y = x\n    return 1\n"
        )
        self.check_roundtrips([source])

    def test_while_break_and_else(self):
        self.check_roundtrips(
            [
                (
                    "def f(n):\n    while n:\n        if n == 3:\n            break\n"
                    "        n -= 1\n    return n\n"
                ),
                (
                    "def f(n):\n    while n:\n        if n == 3:\n            break\n"
                    "        n -= 1\n    else:\n        n = 100\n    return n\n"
                ),
                (
                    "def f(n):\n    while n:\n        if n == 3:\n            break\n"
                    "        n -= 1\n    else:\n        n = 100\n    print(n)\n    re"
                    "turn n\n"
                ),
            ]
        )
