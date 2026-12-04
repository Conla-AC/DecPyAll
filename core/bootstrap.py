"""Load the package by location, including a repository containing its contents."""

from pathlib import Path


def worker_arguments(executable, entrypoint):
    if entrypoint not in {"main", "serve"}:
        raise ValueError("Unknown worker entrypoint")
    bootstrap = (
        "import importlib.util,pathlib,sys; "
        "root=pathlib.Path(sys.argv[1]); "
        'spec=importlib.util.spec_from_file_location("pydecall",root/"__init__.py",'
        "submodule_search_locations=[str(root)]); "
        "package=importlib.util.module_from_spec(spec); "
        'sys.modules["pydecall"]=package; spec.loader.exec_module(package); '
        f"from pydecall.interfaces.worker import {entrypoint}; "
        f"raise SystemExit({entrypoint}())"
    )
    return [
        str(executable),
        "-I",
        "-S",
        "-c",
        bootstrap,
        str(Path(__file__).resolve().parents[1]),
    ]
