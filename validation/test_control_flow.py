"""Compile-only regressions: fixture programs and recovered source never run."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

from pydecall.backends.native import translate
from pydecall.core.errors import DecompilationError
from pydecall.validation.recompile import verified_source, verify
from pydecall.validation.stdlib_corpus import cataloged_sources


class ControlFlowTests(unittest.TestCase):
    def test_terminal_handler_alias_leaf_identity(self):
        import types
        from dataclasses import replace

        from pydecall.backends.exception_graph import _parse_handlers
        from pydecall.backends.native import _render
        from pydecall.frontend.instructions import decode_native

        catalog = (
            Path(__file__).resolve().parents[1] / "data/control-flow-fixtures.json"
        )
        source = json.loads(catalog.read_text())["sources"]["terminal_alias_guard"]
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertIsNotNone(verified_source(code, translate(code)))
        function = next(c for c in code.co_consts if isinstance(c, types.CodeType))
        items = decode_native(function).instructions
        offsets = {item.offset: i for i, item in enumerate(items)}
        first = next(
            i for i, item in enumerate(items) if item.opname == "PUSH_EXC_INFO"
        )
        cleanup = len(items) - 3

        def render(view, start, end, *, expression=False):
            return _render(
                view, offsets, start, end, module=False, expression_only=expression
            )

        with self.assertRaises(ValueError):
            _parse_handlers(items, offsets, first, cleanup, render)
        _parse_handlers(items, offsets, first, cleanup, render, terminal_returns=True)
        deletes = [i for i, item in enumerate(items) if item.opname == "DELETE_FAST"]
        self.assertGreaterEqual(len(deletes), 4)
        for i in deletes:
            damaged = list(items)
            damaged[i] = replace(items[i], argval="other")
            with self.subTest(alias_exit=i), self.assertRaises(ValueError):
                _parse_handlers(
                    damaged, offsets, first, cleanup, render, terminal_returns=True
                )

    def test_call_argument_lines_require_matching_bounded_suffix(self):
        import types
        from dataclasses import replace

        from pydecall.backends.sequence_regions import call_load_breaks
        from pydecall.frontend.instructions import decode_native

        if sys.version_info[:2] < (3, 13):
            # Older decoders do not supply source line identities.
            self.assertEqual(call_load_breaks((), 0, ("a",)), frozenset())
            return
        source = (
            "def f(a, b, c):\n"
            "    return invoke(a,\n"
            "                  option=b, unused=None, loop=c.loop)\n"
        )
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        function = next(c for c in code.co_consts if isinstance(c, types.CodeType))
        items = list(decode_native(function).instructions)
        stop = next(i for i, item in enumerate(items) if item.opname == "CALL_KW") - 1
        args = ("a", "b", "None", "(c).loop")
        self.assertEqual(call_load_breaks(items, stop, args), frozenset({1}))
        self.assertEqual(
            call_load_breaks(items, stop, ("wrong",) + args[1:]), frozenset()
        )
        missing = [replace(item, source_line=None) for item in items]
        self.assertEqual(call_load_breaks(missing, stop, args), frozenset())
        unknown = list(items)
        local = next(i for i, item in enumerate(items) if item.argval == "b")
        unknown[local] = replace(unknown[local], opname="CALL")
        self.assertEqual(call_load_breaks(unknown, stop, args), frozenset())
        constant = next(
            item
            for item in items
            if item.opname in {"LOAD_CONST", "LOAD_COMMON_CONSTANT"}
            and item.argval is None
        )
        oversized = [constant] * 257
        self.assertEqual(
            call_load_breaks(oversized, len(oversized), ("None",) * 257), frozenset()
        )
        self.assertTrue(verify(code, translate(code)))

    def test_candidate_ast_reuse_preserves_outputs_and_tree(self):
        import ast

        from pydecall.validation import source_candidates as candidates

        path = Path(__file__).resolve().parents[1] / "data/control-flow-fixtures.json"
        catalog = json.loads(path.read_text())["sources"]
        examples = {
            name: catalog[name]
            for name in (
                "terminal_loop_handler_else",
                "multiline_nested_comprehension",
                "keyword_load_lines_and_implicit_return",
            )
        }
        examples["copy_mutation_paths"] = (
            "def f():\n    try:\n        work()\n    except LookupError:\n        pass\n"
            "    else:\n        return second()\n    return False\n"
            "def g(flag):\n    if flag:\n        return first()\n    else:\n        return second()\n"
            "def h():\n    try:\n        work()\n    except LookupError:\n        return None\n    after()\n"
        )
        for name, source in examples.items():
            tree = ast.parse(source)
            before = ast.dump(tree, include_attributes=True)
            scopes = {
                n.name
                for n in ast.walk(tree)
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            for helper in (
                candidates.implicit_return_candidate,
                candidates.implicit_empty_star_candidate,
                candidates.joined_with_candidate,
                candidates.constant_loop_break_candidate,
                candidates.loop_literal_return_candidate,
            ):
                with self.subTest(name=name, helper=helper.__name__):
                    self.assertEqual(
                        helper(source, scopes), helper(source, scopes, _tree=tree)
                    )
                    self.assertEqual(before, ast.dump(tree, include_attributes=True))
            for helper in (
                candidates.hoisted_return_candidates,
                candidates.exception_return_candidates,
                candidates.terminal_handler_else_candidates,
            ):
                self.assertEqual(
                    list(helper(source, scopes)),
                    list(helper(source, scopes, _tree=tree)),
                )
                self.assertEqual(before, ast.dump(tree, include_attributes=True))
            self.assertEqual(
                candidates.terminal_continue_candidate(source),
                candidates.terminal_continue_candidate(source, _tree=tree),
            )
            code = compile(source, "fixture.py", "exec", dont_inherit=True)
            self.assertEqual(
                list(candidates.folded_power_candidates(code, source)),
                list(candidates.folded_power_candidates(code, source, _tree=tree)),
            )
            self.assertEqual(before, ast.dump(tree, include_attributes=True))

    def test_class_alignment_only_compacts_blank_separators(self):
        from pydecall.backends.class_regions import align_class_lines

        source = "class A:\n    pass\n\nclass B:\n    pass\n"
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        padded = source.replace("\nclass B:", "\n\nclass B:")
        repaired = align_class_lines(padded, code)
        self.assertTrue(verify(code, repaired))
        if sys.version_info[:2] >= (3, 13):
            self.assertEqual(repaired.splitlines().index("class B:"), 3)
            with self.assertRaises(DecompilationError):
                align_class_lines(
                    "class A:\n    x = 1\n    y = 2\n    z = 3\nclass B:\n    pass\n",
                    code,
                )

    def test_constant_loop_candidate_respects_boundaries(self):
        from pydecall.validation.source_candidates import constant_loop_break_candidate

        for source in (
            "def f():\n    while True:\n        with guard():\n            return None\n",
            "def f():\n    while True:\n        try:\n            return None\n        finally:\n            finish()\n",
            "def f():\n    while True:\n        while active():\n            return None\n",
            "def f():\n    while True:\n        try:\n            return None\n        except* ValueError:\n            pass\n        finally:\n            finish()\n",
        ):
            with self.subTest(source=source):
                self.assertIsNone(constant_loop_break_candidate(source, {"f"}))

    def test_extended_await_cleanup_target_is_checked(self):
        import types
        from dataclasses import replace

        from pydecall.backends.coroutine_regions import prepare_coroutine
        from pydecall.frontend.instructions import decode_native

        path = Path(__file__).resolve().parents[1] / "data/control-flow-fixtures.json"
        source = json.loads(path.read_text())["sources"]["extended_await_cleanup"]
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        function = next(c for c in code.co_consts if isinstance(c, types.CodeType))
        decoded = decode_native(function)
        items = list(decoded.instructions)
        cleanup = next(
            i for i, item in enumerate(items) if item.opname == "CLEANUP_THROW"
        )
        cursor = cleanup + 1
        self.assertEqual(items[cursor].opname, "EXTENDED_ARG")
        while items[cursor].opname == "EXTENDED_ARG":
            cursor += 1
        self.assertTrue(verify(code, translate(code)))
        items[cursor] = replace(items[cursor], jump_target=items[cursor].offset)
        with self.assertRaises(DecompilationError):
            prepare_coroutine(tuple(items), decoded.exception_entries)

    def test_disjoint_finalizer_rejects_foreign_owners(self):
        import types

        from pydecall.backends.finally_leaves import project_disjoint_finalizer
        from pydecall.frontend.instructions import decode_native

        catalog = (
            Path(__file__).resolve().parents[1] / "data/control-flow-fixtures.json"
        )
        source = json.loads(catalog.read_text())["sources"][
            "disjoint_finalizer_handler"
        ]
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
        function = next(c for c in original.co_consts if isinstance(c, types.CodeType))
        decoded = decode_native(function)
        first, other = sorted(
            (edge for edge in decoded.exception_entries if not edge.lasti),
            key=lambda edge: edge.start,
        )

        def reject_render(*args, **kwargs):
            self.fail("Projected a finalizer overlapping another exception owner")

        for changed_edge in [
            other._replace(start=first.start),
            other._replace(target=first.start),
        ]:
            with self.subTest(edge=changed_edge):
                changed = tuple(
                    changed_edge if edge == other else edge
                    for edge in decoded.exception_entries
                )
                self.assertIsNone(
                    project_disjoint_finalizer(
                        decoded.instructions, changed, reject_render
                    )
                )

    def test_nested_return_unwind_identity(self):
        import types

        from pydecall.backends.nested_returns import render_nested_return_handlers
        from pydecall.frontend.instructions import decode_native

        catalog = (
            Path(__file__).resolve().parents[1] / "data/control-flow-fixtures.json"
        )
        source = json.loads(catalog.read_text())["sources"][
            "nested_typed_attribute_returns"
        ]
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(verify(original, translate(original)))
        function = next(c for c in original.co_consts if isinstance(c, types.CodeType))
        decoded = decode_native(function)

        def reject_render(*args, **kwargs):
            self.fail("Rendered a nested return before proving its unwind edges")

        for index, edge in enumerate(decoded.exception_entries):
            if not edge.lasti:
                continue
            with self.subTest(edge=index):
                changed = list(decoded.exception_entries)
                changed[index] = edge._replace(depth=edge.depth + 1)
                self.assertIsNone(
                    render_nested_return_handlers(
                        decoded.instructions, tuple(changed), reject_render
                    )
                )

    def test_pyio_method_control_flow(self):
        catalog = (
            Path(__file__).resolve().parents[1] / "data/pyio-control-flow-fixtures.json"
        )
        for name, source in json.loads(catalog.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(original, translate(original)))

    def test_protected_handler_and_guarded_finally_components(self):
        path = (
            Path(__file__).resolve().parents[1] / "data/protected-handler-fixtures.json"
        )
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))
                self.assertFalse(
                    verify(
                        code,
                        source.replace("close()", "other_close()")
                        .replace("ready()", "other_ready()")
                        .replace("flush()", "other_flush()"),
                    )
                )

    def test_missing_child_unwind_owner_is_rejected(self):
        import types

        from pydecall.backends.native import _render
        from pydecall.backends.protected_handlers import project_protected_handler
        from pydecall.frontend.instructions import decode_native

        path = (
            Path(__file__).resolve().parents[1] / "data/protected-handler-fixtures.json"
        )
        source = json.loads(path.read_text(encoding="utf-8"))["sources"][
            "resource_open_body"
        ]
        module = compile(source, "fixture.py", "exec", dont_inherit=True)
        code = next(x for x in module.co_consts if isinstance(x, types.CodeType))
        decoded = decode_native(code)
        items, entries = decoded.instructions, decoded.exception_entries
        targets = sorted({e.target for e in entries if not e.lasti})
        cleanup = max(
            e.target for e in entries if e.lasti and targets[0] <= e.start < targets[1]
        )
        erased = tuple(
            e
            for e in entries
            if not (e.target == targets[1] and e.start <= cleanup < e.end)
        )
        self.assertLess(len(erased), len(entries))
        offsets = {i.offset: n for n, i in enumerate(items)}

        def render(view, begin, end, *, expression=False):
            return _render(
                view, offsets, begin, end, module=False, expression_only=expression
            )

        self.assertIsNotNone(project_protected_handler(items, entries, render))
        self.assertIsNone(project_protected_handler(items, erased, render))

    def test_loop_return_and_else_break_layouts(self):
        path = Path(__file__).resolve().parents[1] / "data/loop-return-fixtures.json"
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))
                self.assertFalse(verify(code, source.replace("return ", "return not ")))

    def test_terminal_suffix_is_not_terminal_arm(self):
        path = (
            Path(__file__).resolve().parents[1] / "data/terminal-branch-fixtures.json"
        )
        source = json.loads(path.read_text(encoding="utf-8"))["sources"][
            "_parse_doctype_subset"
        ]
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertIsNotNone(verified_source(code, translate(code)))
        self.assertFalse(verify(code, source.replace("return -1", "return -2")))

    def test_iterator_return_ownership(self):
        path = (
            Path(__file__).resolve().parents[1] / "data/iterator-return-fixtures.json"
        )
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))
                self.assertFalse(
                    verify(code, source.replace("return True", "return False"))
                )

    def test_guarded_generator_contexts(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "data/nonthrowing-context-fixtures.json"
        )
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))

    def test_removed_generator_protection_is_rejected(self):
        import types

        from pydecall.backends.coroutine_regions import prepare_coroutine
        from pydecall.frontend.instructions import decode_native

        source = "def f(xs):\n    with guard():\n        for x in xs:\n            y = read(x)\n            if y is not None:\n                yield y\n"
        module = compile(source, "fixture.py", "exec", dont_inherit=True)
        code = next(x for x in module.co_consts if isinstance(x, types.CodeType))
        decoded = decode_native(code)
        wrapper = tuple(
            e
            for e in decoded.exception_entries
            if e.depth == 0 and e.lasti and e.target == decoded.instructions[-2].offset
        )
        self.assertLess(len(wrapper), len(decoded.exception_entries))
        with self.assertRaises(DecompilationError):
            prepare_coroutine(decoded.instructions, wrapper, frame_kind="generator")

    def test_joined_manager_layout_preserves_gate(self):
        from pydecall.validation.source_candidates import joined_with_candidate

        source = "def f(b):\n    with memoryview(b) as view, view.cast('B') as byte_view:\n        data = read(len(byte_view))\n        byte_view[:len(data)] = data\n    return len(data)\n"
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        candidate = translate(code)
        repaired = joined_with_candidate(candidate, {"f"})
        self.assertIsNotNone(repaired)
        self.assertTrue(verify(code, repaired))
        self.assertFalse(verify(code, repaired.replace("read(", "other(")))
        self.assertIsNone(joined_with_candidate(candidate, {"different"}))

    def test_empty_star_repair_preserves_binding_gate(self):
        from pydecall.validation.source_candidates import implicit_empty_star_candidate

        source = "def f(kw):\n    x = call(**kw)\n    if x:\n        raise ValueError('later constant')\n    return x\n"
        code = compile(source, "fixture.py", "exec", dont_inherit=True)
        candidate = translate(code)
        repaired = implicit_empty_star_candidate(candidate, {"f"})
        self.assertIsNotNone(repaired)
        self.assertTrue(verify(code, repaired))
        self.assertFalse(verify(code, repaired.replace("call(", "other(")))
        self.assertIsNone(implicit_empty_star_candidate(candidate, {"different"}))

    def test_nested_loop_condition_boundaries(self):
        path = Path(__file__).resolve().parents[1] / "data/nested-loop-fixtures.json"
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))

    def test_class_annotation_namespaces_and_builtin_guards(self):
        path = (
            Path(__file__).resolve().parents[1] / "data/annotation-scope-fixtures.json"
        )
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))

    def test_loop_join_roundtrips(self):
        path = Path(__file__).resolve().parents[1] / "data/loop-join-fixtures.json"
        for name, source in json.loads(path.read_text(encoding="utf-8"))[
            "sources"
        ].items():
            with self.subTest(name=name):
                code = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(code, translate(code)))

    def test_delegation_and_exception_continuations(self):
        path = Path(__file__).resolve().parents[1] / "data/delegation-fixtures.json"
        sources = json.loads(path.read_text(encoding="utf-8"))["sources"]
        for name, source in sources.items():
            with self.subTest(name=name):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                self.assertIsNotNone(verified_source(original, translate(original)))

    def test_changed_delegated_operand_is_rejected(self):
        source = "def f(xs,ys):\n    yield from xs\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(
            verify(original, source.replace("yield from xs", "yield from ys"))
        )

    def test_chained_comparison_with_shared_failure(self):
        source = """def choose(a, b, c):
    if a == b == c == 0:
        value = first()
    elif a == 1:
        value = second()
    else:
        value = other()
    return value
"""
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertIsNotNone(verified_source(original, translate(original)))
        self.assertFalse(verify(original, source.replace("c == 0", "c != 0")))

    def test_unpack_with_attribute_target(self):
        source = """def unpack(owner, get):
    local, owner.value = get()
    return local
"""
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertIsNotNone(verified_source(original, translate(original)))
        self.assertFalse(verify(original, source.replace("owner.value", "owner.other")))

    def test_control_flow_roundtrips(self):
        path = Path(__file__).resolve().parents[1] / "data/control-flow-fixtures.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        self.assertLessEqual(tuple(catalog["minimum_version"]), sys.version_info[:2])
        self.assertGreaterEqual(tuple(catalog["maximum_version"]), sys.version_info[:2])
        for name, source in catalog["sources"].items():
            with self.subTest(name=name):
                original = compile(source, "fixture.py", "exec", dont_inherit=True)
                candidate = translate(original)
                self.assertIsNotNone(verified_source(original, candidate))

    def test_changed_control_flow_is_rejected(self):
        source = "def f(a,b):\n    if not a or b:\n        return work()\n    return other()\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertFalse(verify(original, source.replace("not a or b", "not a and b")))

    def test_raw_exception_table_is_checked(self):
        source = "try:\n    work()\nexcept LookupError:\n    recover()\n"
        original = compile(source, "fixture.py", "exec", dont_inherit=True)
        self.assertTrue(original.co_exceptiontable)
        self.assertFalse(verify(original.replace(co_exceptiontable=b""), source))

    def test_missing_corpus_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                cataloged_sources(directory)

    def test_changed_corpus_is_rejected_before_compilation(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "__future__.py").write_text("changed = True\n")
            with self.assertRaisesRegex(DecompilationError, "source hash differs"):
                cataloged_sources(directory)


if __name__ == "__main__":
    unittest.main()
