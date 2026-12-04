"""Bounded statement boolean edge reduction, separate from expression stacks."""

from dataclasses import replace

from pydecall.core.errors import DecompilationError


def reduce_boolean_condition(
    instructions, offsets, index, end, instruction, condition, render, *, module
):
    op = instruction.opname
    target = offsets.get(instruction.jump_target)
    scan = index
    budget = max(1, end - index)
    while scan < end:
        budget -= 1
        if budget < 0:
            raise DecompilationError("Boolean region work budget exceeded")
        item = instructions[scan]
        if item.opname.startswith("POP_JUMP"):
            if op == item.opname == "POP_JUMP_IF_FALSE" and target is not None:
                from pydecall.backends.guard_regions import length_guard

                guarded = length_guard(
                    instructions,
                    offsets,
                    index,
                    scan,
                    target,
                    end,
                    lambda begin, finish: render(
                        instructions,
                        offsets,
                        begin,
                        finish,
                        module=module,
                        expression_only=True,
                    )[0],
                )
                if guarded is not None:
                    safe, terminal, skip, final = guarded
                    condition = f"({condition} and {safe})"
                    instruction = instructions[terminal]
                    op = instruction.opname
                    index = terminal + 1 if final else skip
                    target = offsets.get(instruction.jump_target)
                    if final:
                        break
                    scan = index
                    continue
            following = scan + 1
            if following < end and instructions[following].opname == "NOT_TAKEN":
                following += 1
            conjunction = (
                op == "POP_JUMP_IF_FALSE"
                and item.opname
                in {"POP_JUMP_IF_FALSE", "POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"}
                and item.jump_target == instruction.jump_target
            )
            disjunction = (
                op in {"POP_JUMP_IF_TRUE", "POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"}
                and item.opname
                in {"POP_JUMP_IF_FALSE", "POP_JUMP_IF_NONE", "POP_JUMP_IF_NOT_NONE"}
                and target == following
            )
            true_chain = (
                op == "POP_JUMP_IF_TRUE"
                and item.opname == "POP_JUMP_IF_TRUE"
                and item.jump_target == instruction.jump_target
            )
            negated_or = (
                op == "POP_JUMP_IF_FALSE"
                and item.opname == "POP_JUMP_IF_FALSE"
                and target == following
                and following < end
                and instructions[following].opname
                in {"JUMP_BACKWARD", "JUMP_BACKWARD_NO_INTERRUPT"}
                and offsets.get(item.jump_target) == following + 1
            )
            if op == "POP_JUMP_IF_FALSE" and item.opname in {
                "POP_JUMP_IF_NONE",
                "POP_JUMP_IF_NOT_NONE",
            }:
                success = offsets.get(item.jump_target)
                terminal = target - 1 if target is not None else -1
                if (
                    terminal >= following
                    and instructions[terminal].opname == "NOT_TAKEN"
                ):
                    terminal -= 1
                if (
                    following <= terminal < end
                    and instructions[terminal].opname == "POP_JUMP_IF_TRUE"
                    and instructions[terminal].jump_target == item.jump_target
                ):
                    try:
                        guard = render(
                            instructions,
                            offsets,
                            index,
                            scan,
                            module=module,
                            expression_only=True,
                        )[0]
                        predicate = render(
                            instructions,
                            offsets,
                            following,
                            terminal,
                            module=module,
                            expression_only=True,
                        )[0]
                    except (DecompilationError, IndexError):
                        break
                    polarity = (
                        "is None"
                        if item.opname == "POP_JUMP_IF_NONE"
                        else "is not None"
                    )
                    condition = (
                        f"({condition} and (({guard}) {polarity} or {predicate}))"
                    )
                    instruction = instructions[terminal]
                    op = instruction.opname
                    index = terminal + 1
                    target = success
                    break
                last_index = success - 1 if success is not None else -1
                if (
                    last_index >= following
                    and instructions[last_index].opname == "NOT_TAKEN"
                ):
                    last_index -= 1
                if (
                    following <= last_index < end
                    and instructions[last_index].opname == "POP_JUMP_IF_FALSE"
                    and instructions[last_index].jump_target == instruction.jump_target
                ):
                    try:
                        guard = render(
                            instructions,
                            offsets,
                            index,
                            scan,
                            module=module,
                            expression_only=True,
                        )[0]
                        predicate = render(
                            instructions,
                            offsets,
                            following,
                            last_index,
                            module=module,
                            expression_only=True,
                        )[0]
                    except (DecompilationError, IndexError):
                        break
                    polarity = (
                        "is None"
                        if item.opname == "POP_JUMP_IF_NONE"
                        else "is not None"
                    )
                    condition = (
                        f"({condition} and (({guard}) {polarity} or {predicate}))"
                    )
                    instruction = instructions[last_index]
                    index = success
                    target = offsets.get(instruction.jump_target)
                    scan = index
                    continue
            if op == "POP_JUMP_IF_FALSE" and item.opname == "POP_JUMP_IF_TRUE":
                inner_target = offsets.get(item.jump_target)
                last = None
                if inner_target is not None and following < inner_target < end:
                    last_index = inner_target - 1
                    if instructions[last_index].opname == "NOT_TAKEN":
                        last_index -= 1
                    last = instructions[last_index]
                if (
                    last is not None
                    and last.opname == "POP_JUMP_IF_FALSE"
                    and last.jump_target == instruction.jump_target
                ):
                    try:
                        middle = render(
                            instructions,
                            offsets,
                            index,
                            scan,
                            module=module,
                            expression_only=True,
                        )[0]
                        right = render(
                            instructions,
                            offsets,
                            following,
                            last_index,
                            module=module,
                            expression_only=True,
                        )[0]
                    except (DecompilationError, IndexError):
                        break
                    condition = f"({condition} and ({middle} or {right}))"
                    instruction = last
                    index = inner_target
                    target = offsets.get(last.jump_target)
                    scan = index
                    continue
            if conjunction or disjunction or true_chain or negated_or:
                try:
                    right = render(
                        instructions,
                        offsets,
                        index,
                        scan,
                        module=module,
                        expression_only=True,
                    )[0]
                except (DecompilationError, IndexError):
                    break
                operator = "and" if conjunction else "or"
                if conjunction:
                    if op == "POP_JUMP_IF_NONE":
                        condition = f"({condition}) is not None"
                    elif op == "POP_JUMP_IF_NOT_NONE":
                        condition = f"({condition}) is None"
                    if item.opname == "POP_JUMP_IF_NONE":
                        right = f"({right}) is not None"
                    elif item.opname == "POP_JUMP_IF_NOT_NONE":
                        right = f"({right}) is None"
                    item = replace(item, opname="POP_JUMP_IF_FALSE")
                if disjunction and op == "POP_JUMP_IF_NONE":
                    condition = f"({condition}) is None"
                elif disjunction and op == "POP_JUMP_IF_NOT_NONE":
                    condition = f"({condition}) is not None"
                if negated_or:
                    condition = f"not ({condition})"
                if disjunction and item.opname in {
                    "POP_JUMP_IF_NONE",
                    "POP_JUMP_IF_NOT_NONE",
                }:
                    polarity = (
                        "is not None"
                        if item.opname == "POP_JUMP_IF_NONE"
                        else "is None"
                    )
                    right = f"({right}) {polarity}"
                    item = replace(item, opname="POP_JUMP_IF_FALSE")
                condition = f"({condition} {operator} {right})"
                op = item.opname
                instruction = item
                index = following
                target = offsets.get(item.jump_target)
                scan = index
                continue
            break
        if item.jump_target is not None or item.opname.startswith(
            ("STORE_", "RETURN", "RAISE", "POP_TOP")
        ):
            break
        scan += 1
    return condition, instruction, index, target
