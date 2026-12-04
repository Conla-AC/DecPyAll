"""Render the pre-1.3 default-argument tuple and SET_FUNC_ARGS convention."""

from pydecall.core.errors import DecompilationError


def render_early_defaults(walker, node, is_lambda, code_node):
    from uncompyle6.scanner import Code
    from uncompyle6.semantics.helper import (
        find_all_globals,
        find_globals_and_nonlocals,
        find_none,
    )

    defaults = node[0][0]
    if defaults != "tuple" or not defaults[-1].kind.startswith("BUILD_TUPLE_"):
        raise DecompilationError("Unknown early default argument tuple")
    values = [walker.traverse(item) for item in defaults[:-1]]
    code = Code(code_node.attr, walker.scanner, walker.currentclass)
    tree = walker.build_ast(
        code._tokens,
        code._customize,
        code,
        is_lambda=is_lambda,
        noneInNames="None" in code.co_names,
    )
    if not tree or tree[0].kind not in {"args", "star_args", "varargs"}:
        raise DecompilationError("Missing early parameter header")
    header = tree[0]
    if len(header) != 3 or header[2] != "args_store":
        raise DecompilationError("Unknown early parameter stores")
    names = [item.pattr for item in header[2]]
    if not all(type(name) is str for name in names):
        raise DecompilationError("Non-name early parameters are not implemented")
    count = node[-1].attr & 0x3FFF
    starred = bool(node[-1].attr & 0x4000)
    if len(names) != count + starred or not 0 < len(values) <= count:
        raise DecompilationError("Inconsistent early default parameter counts")
    for index, value in enumerate(values, count - len(values)):
        names[index] += "=" + value
    if starred:
        names[-1] = "*" + names[-1]
    del tree[0]
    parameters = ", ".join(names)
    if is_lambda:
        walker.write("lambda ", parameters, ": ")
    else:
        walker.println("(", parameters, "):")
        if code.co_consts and isinstance(code.co_consts[0], str):
            walker.println(walker.indent, repr(code.co_consts[0]))
    all_globals = find_all_globals(tree, set())
    globals_, _ = find_globals_and_nonlocals(tree, set(), set(), code, walker.version)
    for name in sorted((all_globals & walker.mod_globs) | globals_):
        walker.println(walker.indent, "global ", name)
    walker.mod_globs -= all_globals
    tree.code = code
    walker.gen_source(
        tree,
        code.co_name,
        code._customize,
        is_lambda=is_lambda,
        returnNone="None" in code.co_names and not find_none(tree),
    )
