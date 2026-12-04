"""Real target-version fixtures, compiled but never executed."""

import base64
import hashlib
import importlib.util
import io
import json
import marshal
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pydecall.application.pipeline import decompile
from pydecall.interfaces.worker import main


class WorkerProtocolTests(unittest.TestCase):
    def run_worker(self, request):
        stdin = io.TextIOWrapper(io.BytesIO(json.dumps(request).encode()))
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch("sys.stdin", stdin),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
        ):
            status = main()
        return status, stdout.getvalue(), stderr.getvalue()

    def test_rejects_input_hash_mismatch(self):
        status, stdout, stderr = self.run_worker(
            {
                "schema": 1,
                "pyc_base64": base64.b64encode(b"wrong").decode(),
                "input_sha256": "0" * 64,
            }
        )
        self.assertEqual(status, 2)
        self.assertEqual(stdout, "")
        self.assertIn("digest mismatch", stderr)

    def test_rejects_nonmapping_request(self):
        status, stdout, stderr = self.run_worker(["not", "a", "request"])
        self.assertEqual(status, 2)
        self.assertEqual(stdout, "")
        self.assertIn("schema", stderr)

    def test_boolean_schema_rejected_even_with_valid_code(self):
        data = (
            importlib.util.MAGIC_NUMBER
            + bytes(12)
            + marshal.dumps(compile("a = 1", "f.py", "exec"))
        )
        status, stdout, stderr = self.run_worker(
            {
                "schema": True,
                "pyc_base64": base64.b64encode(data).decode(),
                "input_sha256": hashlib.sha256(data).hexdigest(),
            }
        )
        self.assertEqual(status, 2)
        self.assertEqual(stdout, "")
        self.assertIn("schema", stderr)

    def test_exact_payload_and_verification_release(self):
        data = (
            importlib.util.MAGIC_NUMBER
            + bytes(12)
            + marshal.dumps(compile("a = 1", "f.py", "exec"))
        )
        status, stdout, stderr = self.run_worker(
            {
                "schema": 1,
                "pyc_base64": base64.b64encode(data).decode(),
                "input_sha256": hashlib.sha256(data).hexdigest(),
            }
        )
        self.assertEqual(status, 0, stderr)
        result = json.loads(stdout)
        self.assertTrue(result["verified"])
        self.assertEqual(result["verification_interpreter"], list(sys.version_info[:3]))


@unittest.skipUnless(
    os.environ.get("PYDECALL_PYTHON_3_13") and sys.version_info[:2] == (3, 12),
    "Requires explicit Python 3.13 interpreter and Python 3.12 host",
)
class ModernWorkerTests(unittest.TestCase):
    def test_real_313_fixtures_from_312_host(self):
        samples = [
            "def f():\n    owner().value += operand()\n",
            "async def f(x):\n    while ready():\n        await x\n    return x\n",
            "async def f(xs):\n    for x in xs:\n        await x\n",
            (
                "async def f(x):\n    try:\n        y=await x\n"
                "    except ValueError:\n        y=await fallback()\n    return y\n"
            ),
            (
                "async def f(x,y):\n    try:\n        result=await x\n"
                "    finally:\n        await y\n    return result\n"
            ),
            "async def f(x):\n    return sink(await x)\n",
            "async def f(x,y):\n    a=await x\n    b=await y\n    return (a,b)\n",
            "def f(cm,x):\n    with cm:\n        return produce() if x else None\n",
            (
                "def f(v,xs):\n    result=32 if v==(2**31-1) else 64\n"
                "    return (xs[2],result)\n"
            ),
            (
                "def f(x):\n    try:\n        y=one(x)\n    except ValueError:\n"
                "        raise TypeError(x)\n    return y\n"
            ),
            "def f(x):\n    a,b=left(x),right(x)\n    return (a,b)\n",
            "def f(x):\n    result=(t := produce(x))+t\n    return result\n",
            "def f(xs):\n    return [1,*xs,2]\n",
            "def f(xs):\n    return (1,*xs,2)\n",
            "def f():\n    a,b = produce()\n    return (a,b)\n",
            "def f():\n    return sink(result := produce())\n",
            "def f(cm,x):\n    with cm as value:\n        return value+x\n",
            (
                "def f(cm,x):\n    with cm as value:\n        return value+x\n"
                "    return fallback()\n"
            ),
            "def f(cm,x):\n    with cm as value:\n        x=value+x\n    return x\n",
            "def f(xs):\n    return sink(x+1 for x in xs)\n",
            "def f(offset):\n    return sink(x+offset for x in make())\n",
            (
                "def f(a,b):\n    result={'a': a,\n            'b': b}\n"
                "    return result\n"
            ),
            (
                "def f(x):\n    if x:\n        yield x\n"
                "    if not x:\n        raise RuntimeError('empty')\n    return x\n"
            ),
            "a = b = value()\n",
            (
                "def f(obj):\n    try:\n        method = obj.method\n"
                "    except AttributeError:\n        pass\n"
                "    else:\n        return method()\n    return obj.fallback\n"
            ),
            "def f(x):\n    assert not x, message()\n    return x\n",
            "def f(x):\n    y = yield x\n    return y\n",
            (
                "def f(xs,fn):\n    result=[(a,b) for a,b in xs if a!=fn]\n"
                "    return result\n"
            ),
            "def f(xs):\n    for a,b in xs:\n        print(a,b)\n",
            "def f(x):\n    return x[1:3:2]\n",
            "class C:\n    def __method(self):\n        return self.__value\n",
            "@outer()\n@inner\ndef f(x=1):\n    return x\n",
            "def f(a,b):\n    return [a,\n            b]\n",
            (
                "def f(xs,mapping):\n    for x in xs:\n        if x not in mapping:\n"
                "            mapping[x] = 1\n    return mapping\n"
            ),
            "def f(args,keywords):\n    return sink(*args, **keywords)\n",
            (
                "def f(x):\n    if len(x)<7 or x[6] is None:\n        x = one(x)\n"
                "    return x\n"
            ),
            (
                "def f(a,b):\n    if not valid(a) or "
                "(len(b)>4 and b[4] is not None and not valid(b[4])):\n"
                "        raise ValueError(b)\n    return a\n"
            ),
            (
                "def f(a,b):\n"
                "    if not valid(a) or (b is not None and not valid(b)):\n"
                "        raise ValueError(b)\n    return a\n"
            ),
            (
                "def f(x):\n    if x is None or predicate(x):\n        y = 1\n"
                "    else:\n        y = 2\n    return y\n"
            ),
            'def f(x,w):\n    return f"a{x!r:>{w}}b"\n',
            (
                "def f(x):\n    if not 4 <= len(x) <= 7:\n        raise ValueError(x)\n"
                "    return x\n"
            ),
            "def f():\n    container()[key()] = value()\n",
            (
                "def f(xs):\n    for x in xs:\n        if not x or '.' in x:\n"
                "            continue\n        print(x)\n"
            ),
            (
                "def f(x):\n    try:\n        y = one()\n"
                "        if x:\n            return two(y)\n"
                "    except ValueError:\n        pass\n"
            ),
            (
                "def f(xs):\n    for x in xs:\n        try:\n            y = one(x)\n"
                "        except ValueError:\n            pass\n"
                "        else:\n            break\n"
                "    else:\n        y = 0\n    return y\n"
            ),
            (
                "def f(xs):\n    for x in xs:\n        try:\n            print(x)\n"
                "        except ValueError:\n            print(0)\n"
                "    try:\n        y = one()\n    except TypeError:\n        y = 2\n"
                "    return y\n"
            ),
            (
                "def f(xs):\n    for x in xs:\n        try:\n            print(x)\n"
                "        except ValueError:\n            print(0)\n    return 1\n"
            ),
            (
                "def f(x):\n    try:\n        y = one(x)\n"
                "    except ValueError:\n        y = 1\n"
                "    try:\n        y = two(y)\n    except TypeError:\n        y = 2\n"
                "    return y\n"
            ),
            "def f(x):\n    assert x is not None, sink(key=1)\n    return x\n",
            "def f(x):\n    return x.encode(errors='strict')\n",
            "def f():\n    return sink(name='ascii')\n",
            "def f(x):\n    return sink(x[key()], flag=True)\n",
            "import os.path as p\nfrom ..package import item as alias\n",
            (
                "def f(a,b,c):\n    if a and (b or c):\n        x = 1\n"
                "    else:\n        x = 2\n    return x\n"
            ),
            (
                "def f(a,b,c):\n    if (a or b) and c:\n        x = 1\n"
                "    else:\n        x = 2\n    return x\n"
            ),
            (
                "def f(a,b):\n    if a or b:\n        x = 1\n"
                "    else:\n        x = 2\n    return x\n"
            ),
            "def f(a,b,c):\n    return sink(b if a else c)\n",
            "def f(a,b,c):\n    return (a and b) or c\n",
            (
                "def f(x):\n    try:\n        return 1 / x\n"
                "    except ZeroDivisionError as err:\n        y = str(err)\n"
                "    finally:\n        if x:\n            x += 1\n"
                "        else:\n            x -= 1\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        return 1 / x\n"
                "    except ZeroDivisionError as err:\n        return str(err)\n"
                "    finally:\n        if x:\n            x += 1\n"
                "        else:\n            x -= 1\n"
            ),
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    except ZeroDivisionError:\n        y = 0\n"
                "    finally:\n        if x:\n            y += 1\n"
                "        else:\n            y -= 1\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    except ZeroDivisionError as err:\n        return str(err)\n"
                "    else:\n        return y + 1\n"
                "    finally:\n        print(x)\n"
            ),
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    except ZeroDivisionError:\n        y = 0\n"
                "    else:\n        y += 1\n"
                "    finally:\n        print(x)\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        return 1 / x\n"
                "    except ZeroDivisionError as err:\n        y = str(err)\n"
                "    finally:\n        print(x)\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    except ZeroDivisionError as err:\n        return str(err)\n"
                "    except TypeError:\n        y = 2\n"
                "    finally:\n        print(x)\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        x = 1 / x\n        return 1\n"
                "    except ZeroDivisionError as err:\n        return None\n"
                "    finally:\n        print(x)\n"
            ),
            (
                "def f(x):\n    try:\n        return 1 / x\n"
                "    except ZeroDivisionError as err:\n        return str(err)\n"
                "    finally:\n        x += 1\n"
            ),
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    except ZeroDivisionError as err:\n        y = str(err)\n"
                "    finally:\n        print(x)\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        try:\n            return 1 / x\n"
                "        finally:\n            if x:\n                print(1)\n"
                "    finally:\n        print(2)\n"
            ),
            (
                "def f(x):\n    try:\n        try:\n            return 1 / x\n"
                "        finally:\n            print(1)\n"
                "    finally:\n        print(2)\n"
            ),
            (
                "def f(x):\n    try:\n        try:\n            raise ValueError(x)\n"
                "        finally:\n            print(1)\n"
                "    finally:\n        print(2)\n"
            ),
            (
                "def f(x):\n    try:\n        try:\n            y = 1 / x\n"
                "        finally:\n            print(1)\n"
                "    finally:\n        print(2)\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    finally:\n        if x:\n            y += 1\n"
                "        else:\n            y -= 1\n    return y\n"
            ),
            "def f(x):\n    try:\n        return 1 / x\n"
            "    finally:\n        print(x)\n",
            (
                "def f(x):\n    try:\n        y = 1 / x\n"
                "    except ZeroDivisionError as error:\n        y = str(error)\n"
                "    except TypeError as error:\n        y = str(error)\n"
                "    else:\n        y = 3\n    return y\n"
            ),
            (
                "def f(x):\n    try:\n        return 10 / x\n"
                "    except ZeroDivisionError:\n        return -1\n"
            ),
            "class C:\n    x = 1\n    def f(self):\n        return self.x\n",
            "a = 1\nb = a + 2\n",
            "def add(a, b):\n    return a + b\nanswer = add(1, 2)\n",
            "def f(x):\n    if x > 3:\n        return 1\n    return 2\n",
            (
                "def total(xs):\n    result = 0\n    for x in xs:\n        resul"
                "t += x\n    return result\n"
            ),
            (
                "def outer(x):\n    def inner(y=1, *, z=2):\n        return x +"
                " y + z\n    return inner\n"
            ),
        ]
        with tempfile.TemporaryDirectory() as directory:
            source_path = Path(directory) / "fixture.py"
            path = Path(directory) / "fixture.pyc"
            for source in samples:
                with self.subTest(source=source):
                    source_path.write_text(source, encoding="utf-8")
                    compiled = subprocess.run(
                        [
                            os.environ["PYDECALL_PYTHON_3_13"],
                            "-I",
                            "-S",
                            "-c",
                            (
                                "import py_compile,sys; "
                                "py_compile.compile(sys.argv[1], "
                                "cfile=sys.argv[2], doraise=True)"
                            ),
                            str(source_path),
                            str(path),
                        ],
                        capture_output=True,
                        timeout=30,
                        check=False,
                    )
                    self.assertEqual(compiled.returncode, 0, compiled.stderr)
                    result = decompile(path)
                    self.assertEqual(result.backend, "native-worker")
                    self.assertTrue(result.verified)
                    self.assertEqual(result.verification_interpreter[:2], (3, 13))
                    self.assertTrue(result.source.strip())
