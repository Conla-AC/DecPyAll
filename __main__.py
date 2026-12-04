if not __package__:
    import importlib.util
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location(
        "pydecall", root / "__init__.py", submodule_search_locations=[str(root)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules["pydecall"] = package
    spec.loader.exec_module(package)

from pydecall.interfaces.cli import main

raise SystemExit(main())
