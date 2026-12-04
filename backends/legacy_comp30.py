"""Render Python 3.0 list clauses with their actual temporary-list layout."""

from pydecall.core.errors import DecompilationError


def render_list30(walker, node):
    code_index = next(
        (
            index
            for index, item in enumerate(node)
            if hasattr(getattr(item, "attr", None), "co_code")
        ),
        None,
    )
    if code_index is None:
        raise DecompilationError("Missing Python 3.0 comprehension code")
    previous = walker.prec
    tree = walker.get_comprehension_function(node, code_index)
    current = next((item for item in tree if item.kind == "list_iter"), None)
    clauses = []
    loops = 0
    while current is not None:
        if current == "list_iter":
            current = current[0]
        elif current == "list_for":
            if len(current) == 7 and current[0] == "DUP_TOP":
                store, continuation = current[4], current[5]
                collection = current[2]
            elif len(current) == 5:
                collection, store, continuation = current[0], current[2], current[3]
            else:
                raise DecompilationError("Unknown Python 3.0 list iterator")
            if not loops:
                collection = node[-3]
            if collection == "expr_or_arg":
                collection = collection[0]
            if collection == "expr" and collection[0] == "get_iter":
                collection = collection[0][0]
            clauses.append(("for", store, collection))
            loops += 1
            current = continuation
        elif current.kind in {"list_if", "list_if_not"}:
            clauses.append((current.kind, current[0], None))
            current = current[2]
        elif current == "lc_body":
            value = current[1] if len(current) == 3 else current[0]
            if value != "expr" or not loops:
                raise DecompilationError("Unknown Python 3.0 list result")
            walker.prec = 100
            walker.write("[")
            walker.preorder(value)
            for kind, first, second in clauses:
                if kind == "for":
                    walker.write(" for ")
                    walker.preorder(first)
                    walker.write(" in ")
                    walker.preorder(second)
                else:
                    walker.write(" if not " if kind == "list_if_not" else " if ")
                    walker.preorder(first)
            walker.write("]")
            walker.prec = previous
            return
        else:
            raise DecompilationError("Unknown Python 3.0 list clause")
    raise DecompilationError("Missing Python 3.0 list body")


def render_dict30(walker, node):
    code_index = next(
        (
            index
            for index, item in enumerate(node)
            if hasattr(getattr(item, "attr", None), "co_code")
        ),
        None,
    )
    if code_index is None:
        raise DecompilationError("Missing Python 3.0 dictionary code")
    previous = walker.prec
    tree = walker.get_comprehension_function(node, code_index)
    store = next((item for item in tree if item.kind == "store"), None)
    current = next((item for item in tree if item.kind == "dict_comp_iter"), None)
    filters = []
    while current is not None and len(current) == 6:
        if current[0] != "expr" or current[1].kind not in {"jmp_false", "jmp_true"}:
            raise DecompilationError("Unknown Python 3.0 dictionary filter")
        filters.append((current[0], current[1] == "jmp_true"))
        current = current[2]
    if (
        store is None
        or current is None
        or len(current) != 5
        or current[-1] != "STORE_SUBSCR"
    ):
        raise DecompilationError("Unknown Python 3.0 dictionary result")
    walker.prec = 100
    walker.write("{")
    walker.preorder(current[3])
    walker.write(": ")
    walker.preorder(current[1])
    walker.write(" for ")
    walker.preorder(store)
    walker.write(" in ")
    walker.preorder(node[-3])
    for condition, negative in filters:
        walker.write(" if not " if negative else " if ")
        walker.preorder(condition)
    walker.write("}")
    walker.prec = previous
