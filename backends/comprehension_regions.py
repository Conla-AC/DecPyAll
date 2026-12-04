"""Validate an inlined container comprehension and exact saved-local restores."""

import sys
from dataclasses import replace

from pydecall.backends.comprehension_clauses import render_inline_clauses
from pydecall.backends.loop_regions import normal_for_exit
from pydecall.core.errors import DecompilationError


def render_container_comprehension(items, entries, render, *, project=False):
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
        kind = {"BUILD_LIST": "list", "BUILD_SET": "set", "BUILD_MAP": "dict"}.get(
            items[build].opname
        )
        if kind is None or items[build].arg != 0:
            raise ValueError("Protected comprehension does not build a container")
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
        if len({e.depth for e in entries}) != 1 or entries[0].depth < len(saved) + 1:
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
        heads = [i for i in range(head, stop) if items[i].opname == "FOR_ITER"]
        append_op = {"list": "LIST_APPEND", "set": "SET_ADD", "dict": "MAP_ADD"}[kind]
        appends = [i for i in range(head, stop) if items[i].opname == append_op]
        insertion_depth = len(heads) * (2 if sys.version_info[:2] >= (3, 15) else 1) + 1
        if len(appends) != 1 or items[appends[0]].arg != insertion_depth:
            raise ValueError("Comprehension insertion shape differs")
        append = appends[0]
        clauses, element = render_inline_clauses(items, offsets, heads, append, render)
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

        result_name = None
        if (items[destination].opname, items[destination].arg) == (
            "SWAP",
            len(saved) + 1,
        ):
            names, after = stores(destination + 1, len(saved))
            if tuple(names) != saved[::-1]:
                raise ValueError("Operand saved-local restoration differs")
        else:
            names, after = stores(destination, len(saved) + 1)
            # SWAP(N+1) put the last saved local below the others and iterator.
            if tuple(names[1:]) != saved[-2::-1] + saved[-1:]:
                raise ValueError("Normal saved-local restoration differs")
            result_name = names[0]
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
            opname="SOURCE_INLINE_COMPREHENSION",
            argval=(kind, clauses, element),
        )
        if result_name is not None:
            projected[destination] = replace(
                projected[destination], opname="STORE_FAST", argval=result_name
            )
        for i in range(cleanup, finish + 1):
            projected[i] = replace(projected[i], opname="NOP", jump_target=None)
        projected = tuple(projected)
        return projected if project else render(projected, 0, len(projected))
    except (ValueError, KeyError, IndexError) as exc:
        raise DecompilationError(
            f"List comprehension region not implemented: {exc}"
        ) from exc


def project_comprehension_leaf(items, entries, render):
    """Remove one saved-local owner without consuming other comprehensions.

    Functions can contain several comprehensions and user exception handlers.
    Each cleanup target owns its own protection intervals; none of the other
    owners can be passed to the single-comprehension recognizer.
    """
    offsets = {item.offset: index for index, item in enumerate(items)}
    owners = {}
    for edge in entries:
        if not edge.lasti:
            owners.setdefault(edge.target, []).append(edge)
    for group in sorted(owners.values(), key=lambda group: -group[0].depth):
        first = offsets.get(min(e.start for e in group))
        target = offsets.get(group[0].target)
        if (
            first is None
            or target is None
            or items[first].opname not in {"BUILD_LIST", "BUILD_SET", "BUILD_MAP"}
            or items[target].opname != "SWAP"
        ):
            continue
        try:
            projected = render_container_comprehension(
                items, group, render, project=True
            )
        except DecompilationError:
            continue
        remaining = []
        padding = {"NOP", "NOT_TAKEN", "EXTENDED_ARG"}
        for edge in entries:
            if edge in group:
                continue
            if projected[offsets[edge.target]].opname in padding:
                break
            if any(
                item.opname not in padding
                for item in projected
                if edge.start <= item.offset < edge.end
            ):
                remaining.append(edge)
        else:
            groups = {}
            for edge in remaining:
                groups.setdefault((edge.target, edge.depth, edge.lasti), []).append(
                    edge
                )
            merged = []
            for group in groups.values():
                combined = []
                for edge in sorted(group, key=lambda edge: edge.start):
                    if (
                        combined
                        and combined[-1].end <= edge.start
                        and all(
                            item.opname in padding
                            for item in projected
                            if combined[-1].end <= item.offset < edge.start
                        )
                    ):
                        combined[-1] = combined[-1]._replace(end=edge.end)
                    else:
                        combined.append(edge)
                merged.extend(combined)
            return projected, tuple(sorted(merged, key=lambda edge: edge.start))
    return None
