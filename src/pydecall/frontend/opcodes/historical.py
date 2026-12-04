"""Manually transcribed historical definitions; no runtime execution of sources."""

PYTHON12_SOURCE = (
    "https://raw.githubusercontent.com/python/cpython/v1.2/Include/opcode.h"
)

# Numeric/name facts from the CPython v1.2 header, not an alias of 1.1 or 1.3.
_DEFINITIONS = """
0 STOP_CODE
1 POP_TOP
2 ROT_TWO
3 ROT_THREE
4 DUP_TOP
10 UNARY_POSITIVE
11 UNARY_NEGATIVE
12 UNARY_NOT
13 UNARY_CONVERT
14 UNARY_CALL
15 UNARY_INVERT
20 BINARY_MULTIPLY
21 BINARY_DIVIDE
22 BINARY_MODULO
23 BINARY_ADD
24 BINARY_SUBTRACT
25 BINARY_SUBSCR
26 BINARY_CALL
30 SLICE_0
31 SLICE_1
32 SLICE_2
33 SLICE_3
40 STORE_SLICE_0
41 STORE_SLICE_1
42 STORE_SLICE_2
43 STORE_SLICE_3
50 DELETE_SLICE_0
51 DELETE_SLICE_1
52 DELETE_SLICE_2
53 DELETE_SLICE_3
60 STORE_SUBSCR
61 DELETE_SUBSCR
62 BINARY_LSHIFT
63 BINARY_RSHIFT
64 BINARY_AND
65 BINARY_XOR
66 BINARY_OR
70 PRINT_EXPR
71 PRINT_ITEM
72 PRINT_NEWLINE
80 BREAK_LOOP
81 RAISE_EXCEPTION
82 LOAD_LOCALS
83 RETURN_VALUE
84 LOAD_GLOBALS
85 EXEC_STMT
86 BUILD_FUNCTION
87 POP_BLOCK
88 END_FINALLY
89 BUILD_CLASS
90 STORE_NAME
91 DELETE_NAME
92 UNPACK_TUPLE
93 UNPACK_LIST
94 UNPACK_ARG
95 STORE_ATTR
96 DELETE_ATTR
97 STORE_GLOBAL
98 DELETE_GLOBAL
99 UNPACK_VARARG
100 LOAD_CONST
101 LOAD_NAME
102 BUILD_TUPLE
103 BUILD_LIST
104 BUILD_MAP
105 LOAD_ATTR
106 COMPARE_OP
107 IMPORT_NAME
108 IMPORT_FROM
109 ACCESS_MODE
110 JUMP_FORWARD
111 JUMP_IF_FALSE
112 JUMP_IF_TRUE
113 JUMP_ABSOLUTE
114 FOR_LOOP
115 LOAD_LOCAL
116 LOAD_GLOBAL
117 SET_FUNC_ARGS
120 SETUP_LOOP
121 SETUP_EXCEPT
122 SETUP_FINALLY
123 RESERVE_FAST
124 LOAD_FAST
125 STORE_FAST
126 DELETE_FAST
127 SET_LINENO
"""


def python12_table() -> dict:
    """Return opcode IDs, without pretending unverified jump semantics are known."""
    entries = []
    for line in _DEFINITIONS.strip().splitlines():
        number, name = line.split()
        number = int(number)
        entries.append(
            {
                "number": number,
                "name": name,
                "pseudo": False,
                "has_argument": number >= 90,
                "operand_kinds": [],
            }
        )
    return {
        "python": "1.2",
        "implementation": "CPython",
        "provider": "CPython v1.2 Include/opcode.h (manual transcription)",
        "source_url": PYTHON12_SOURCE,
        "status": "enumerated_unverified",
        "decompilation_verified": False,
        "version_scope": {
            "kind": "minor_baseline",
            "patch_coverage": "unverified",
            "magic_variant_coverage": "unverified",
        },
        "opcodes": entries,
        "wordcode": False,
        "extended_arg_opcode": None,
        "limitations": [
            "Opcode numeric definitions checked against upstream header, not real PYC",
            "SLICE families expanded from header ranges 30-33, 40-43, 50-53",
            (
                "Operand classification, jump behavior and stack effects pend"
                "ing ceval audit"
            ),
            (
                "No source-byte hash available: direct download failed; inspe"
                "cted through web tool"
            ),
        ],
    }
