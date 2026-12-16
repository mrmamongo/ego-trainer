"""Smoke tests — package imports, CLI runs."""

import importlib


def test_import_ego():
    import ego
    assert ego.__version__


def test_import_submodules():
    for name in ("ego.parser", "ego.runner", "ego.checker", "ego.models", "ego.progress"):
        assert importlib.import_module(name)


def test_cli_version(capsys):
    from ego.cli.main import main
    try:
        main(["--version"])
    except SystemExit as e:
        assert e.code == 0
    captured = capsys.readouterr()
    assert "ego" in captured.out


def test_legacy_and_project_tasks_exist(tasks_dir, task_files):
    legacy = {path for path in task_files if path.parent.parent == tasks_dir}
    assert len(legacy) == 33
    assert {path.relative_to(tasks_dir).parts[0] for path in set(task_files) - legacy} >= {
        "START", "OOP", "XL-A"
    }
    assert not any(path.name.startswith(("stage_", "lesson_")) for path in task_files)
