"""Validate one inlined list-comprehension assignment and saved local restores."""

from dataclasses import replace

from pydecall.backends.loop_bindings import loop_binding
from pydecall.backends.loop_regions import normal_for_exit
from pydecall.core.errors import DecompilationError


def render_list_comprehension(items, entries, render):
    offsets = {item.offset: i for i, item in enumerate(items)}
    try:
        if (
            not entries
            or any(e.lasti for e in entries)
            or len({e.target for e in entries}) != 1
        ):
            raise ValueError("Requires one saved-local cleanup target")
        cleanup = offsets[entries[0].target]
        build = offsets[min(e.start for e in entries)]
        if (items[build].opname, items[build].arg) != ("BUILD_LIST", 0):
            raise ValueError("Protected comprehension does not build a list")
        clear_end = build - 1
        clear = clear_end
        while clear > 0 and items[clear - 1].opname == "LOAD_FAST_AND_CLEAR":
            clear -= 1
        saved = tuple(item.argval for item in items[clear:clear_end])
        if not saved or (items[clear_end].opname, items[clear_end].arg) != (
            "SWAP",
            len(saved) + 1,
        ):
            raise ValueError("Saved-local prologue differs")
        if any(e.depth != len(saved) + 1 for e in entries):
            raise ValueError("Saved-local protection depth differs")
        head = build + 2
        if items[head].opname == "GET_ITER":
            head += 1
        if (items[build + 1].opname, items[build + 1].arg) != ("SWAP", 2) or items[
            head
        ].opname != "FOR_ITER":
            raise ValueError("Comprehension iterator setup differs")
        stop = offsets[items[head].jump_target]
        if items[stop].opname != "END_FOR":
            raise ValueError("Comprehension iterator end missing")
        view, body, target = loop_binding(items, head + 1, stop)
        appends = [i for i in range(body, stop) if items[i].opname == "LIST_APPEND"]
        if len(appends) != 1 or items[appends[0]].arg not in {2, 3}:
            raise ValueError("List append shape differs")
        append = appends[0]
        if (
            items[append + 1].opname
            not in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
            or items[append + 1].jump_target != items[head].offset
            or append + 2 != stop
        ):
            raise ValueError("Comprehension back edge differs")
        branches = [
            i for i in range(body, append) if items[i].opname.startswith("POP_JUMP")
        ]
        condition = ""
        multiline_filter = False
        element_start = body
        if branches:
            if len(branches) != 1:
                raise ValueError("Multiple comprehension filters not modeled")
            branch = branches[0]
            condition = render(view, body, branch, expression=True)[0]
            if (
                items[branch].opname == "POP_JUMP_IF_FALSE"
                and offsets[items[branch].jump_target] == append + 1
            ):
                multiline_filter = True
                element_start = branch + 1
            elif (
                items[branch].opname == "POP_JUMP_IF_TRUE"
                and offsets[items[branch].jump_target] > branch
            ):
                element_start = offsets[items[branch].jump_target]
                skipped = [
                    i
                    for i in items[branch + 1 : element_start]
                    if i.opname != "NOT_TAKEN"
                ]
                if (
                    len(skipped) != 1
                    or skipped[0].opname != "JUMP_BACKWARD"
                    or skipped[0].jump_target != items[head].offset
                ):
                    raise ValueError("Filter false continuation differs")
            else:
                raise ValueError("Filter branch not modeled")
        element = render(view, element_start, append, expression=True)[0]
        destination = normal_for_exit(items, stop, cleanup)

        def stores(begin, count):
            names = []
            while len(names) < count:
                item = items[begin]
                if item.opname == "STORE_FAST":
                    names.append(item.argval)
                elif item.opname == "STORE_FAST_STORE_FAST":
                    names.extend(item.argval)
                else:
                    raise ValueError("Saved-local store not modeled")
                begin += 1
            if len(names) != count:
                raise ValueError("Fused restore crosses body")
            return names, begin

        names, after = stores(destination, len(saved) + 1)
        if tuple(names[1:]) != saved:
            raise ValueError("Normal saved-local restoration differs")
        if [(i.opname, i.arg) for i in items[cleanup : cleanup + 3]] != [
            ("SWAP", 2),
            ("POP_TOP", None),
            ("SWAP", len(saved) + 1),
        ]:
            raise ValueError("Exceptional restore setup differs")
        restored, finish = stores(cleanup + 3, len(saved))
        if tuple(restored) != saved[::-1] or (
            items[finish].opname,
            items[finish].arg,
        ) != ("RERAISE", 0):
            raise ValueError("Exceptional saved-local restoration differs")
        if max(e.end for e in entries) != items[destination].offset:
            raise ValueError("Comprehension protection boundary differs")
        projected = list(items)
        for i in range(clear, after):
            projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        projected[clear] = replace(
            projected[clear],
            opname="SOURCE_COMPREHENSION",
            argval=(target, element, condition, multiline_filter),
        )
        projected[destination] = replace(
            projected[destination], opname="STORE_FAST", argval=names[0]
        )
        for i in range(cleanup, finish + 1):
            projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        return render(tuple(projected), 0, len(projected))
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"List comprehension region not implemented: {exc}"
        ) from exc
