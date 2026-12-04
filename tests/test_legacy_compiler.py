"""Static early-version contracts and actual 2.7 verification, not a 2.0 claim."""

import ast
import base64
import importlib.util
import os
import subprocess
import unittest
from unittest.mock import patch

from pydecall.core.errors import DecompilationError
from pydecall.validation.legacy_compiler import (
    compile_legacy_source,
    compiler_arguments,
    compiler_environment,
    compiler_script,
)

# This executes only the trusted compiler worker on 2.7 with restricted APIs.
# It does NOT execute original or reconstructed fixture programs.
API20_SHIM = """import __builtin__,base64,sys,types
original_base64=base64
original_compile=__builtin__.compile
def compile3(source,filename,mode):
    return original_compile(source,filename,mode)
__builtin__.compile=compile3
restricted=types.ModuleType('base64')
restricted.encodestring=base64.encodestring
sys.modules['base64']=restricted
exec sys.argv[1]
"""


class LegacyCompilerContractTests(unittest.TestCase):
    def test_20_command_avoids_known_api_cliffs(self):
        command = compiler_script((2, 0))
        tree = ast.parse(command)
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "compile"
        ]
        self.assertEqual([len(node.args) for node in calls], [3])
        self.assertFalse(
            any(
                isinstance(node, ast.Constant) and isinstance(node.value, bytes)
                for node in ast.walk(tree)
            )
        )
        self.assertNotIn("b64encode", command)
        self.assertIn("encodestring", command)
        self.assertEqual(compiler_arguments("TARGET", (2, 0))[1:-1], ["-S", "-c"])
        self.assertNotIn("-E", compiler_arguments("TARGET", (2, 1)))
        self.assertIn("-E", compiler_arguments("TARGET", (2, 2)))
        self.assertIn("-I", compiler_arguments("TARGET", (3, 4)))

    def test_environment_is_scrubbed_without_changing_host(self):
        with patch.dict(os.environ, {"PYTHONPATH": "bad", "PYTHONOPTIMIZE": "2"}):
            environment = compiler_environment()
            self.assertNotIn("PYTHONPATH", environment)
            self.assertNotIn("PYTHONOPTIMIZE", environment)
            self.assertEqual(os.environ["PYTHONPATH"], "bad")

    def test_invalid_payload_is_withheld(self):
        response = subprocess.CompletedProcess([], 0, b"not base64!", b"")
        with patch(
            "pydecall.validation.legacy_compiler.subprocess.run", return_value=response
        ):
            with self.assertRaisesRegex(DecompilationError, "invalid base64"):
                compile_legacy_source("TARGET", (2, 0), "a = 1")

    def test_unsupported_target_is_explicit(self):
        with self.assertRaises(DecompilationError):
            compiler_script((9, 9))


@unittest.skipUnless(
    os.environ.get("PYDECALL_PYTHON_2_7") and importlib.util.find_spec("xdis"),
    "Requires explicit 2.7 interpreter and legacy dependencies",
)
class LegacyCompiler27Tests(unittest.TestCase):
    def test_historical_types_remain_distinct(self):
        import io

        from xdis.load import load_module_from_file_object

        from pydecall.backends.legacy import _signature

        signatures = []
        for source in [
            "value = u'abc'\n",
            "value = 'abc'\n",
            "value = 42L\n",
            "value = 42\n",
        ]:
            payload = compile_legacy_source(
                os.environ["PYDECALL_PYTHON_2_7"],
                (2, 7),
                source,
            )
            signatures.append(
                _signature(load_module_from_file_object(io.BytesIO(payload))[3])
            )
        self.assertNotEqual(signatures[0], signatures[1])
        self.assertNotEqual(signatures[2], signatures[3])

    def test_20_api_simulation_on_actual_27(self):
        import io

        from xdis.load import load_module_from_file_object

        result = subprocess.run(
            [
                os.environ["PYDECALL_PYTHON_2_7"],
                "-E",
                "-S",
                "-c",
                API20_SHIM,
                compiler_script((2, 0)),
            ],
            input=b"answer = 42\n",
            capture_output=True,
            timeout=30,
            check=False,
            env=compiler_environment(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = base64.b64decode(result.stdout, validate=True)
        loaded = load_module_from_file_object(io.BytesIO(payload))
        self.assertEqual(loaded[0][:2], (2, 7))  # Deliberately not a real 2.0 fixture.
        self.assertIn(42, loaded[3].co_consts)

    def test_real_27_compile_payload_round_trip(self):
        import io

        from xdis.load import load_module_from_file_object

        payload = compile_legacy_source(
            os.environ["PYDECALL_PYTHON_2_7"],
            (2, 7),
            "text = u'\\u4e2d\\u6587'\nraw = '\\xff\\x00'\n",
        )
        loaded = load_module_from_file_object(io.BytesIO(payload))
        self.assertEqual(loaded[0][:2], (2, 7))
        self.assertIn("\u4e2d\u6587", loaded[3].co_consts)
