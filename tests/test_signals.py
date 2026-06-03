from ctxslice.signals import GitSignal, ImportSignal


def test_git_signal_parses_changed_line_ranges(tmp_path):
    raw_diff = """diff --git a/app.py b/app.py
--- a/app.py
+++ b/app.py
@@ -1 +2,3 @@
+changed
@@ -10 +15 @@
+other
"""
    signal = GitSignal(tmp_path)
    signal._changed_lines = {}

    signal._parse_diff_lines(raw_diff)

    assert signal._changed_lines == {"app.py": {2, 3, 4, 15}}


def test_git_signal_scores_changed_files_and_line_overlap(tmp_path):
    signal = GitSignal(tmp_path)
    signal._changed_files = {"app.py", "other.py"}
    signal._changed_lines = {"app.py": {3, 4}}

    assert signal.score_chunk("missing.py", 1, 10) == 0.0
    assert signal.score_chunk("other.py", 1, 10) == 0.5
    assert signal.score_chunk("app.py", 8, 10) == 0.2
    assert signal.score_chunk("app.py", 1, 4) == 0.5


def test_import_signal_resolves_typescript_relative_imports(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    active = src / "active.ts"
    active.write_text(
        """
import { helper } from './helper'
const mod = require('./nested')
import('./dynamic')
import { external } from 'pkg'
""",
        encoding="utf-8",
    )
    (src / "helper.ts").write_text("export const helper = 1\n", encoding="utf-8")
    nested = src / "nested"
    nested.mkdir()
    (nested / "index.ts").write_text("export const nested = 1\n", encoding="utf-8")
    (src / "dynamic.tsx").write_text("export const dynamic = 1\n", encoding="utf-8")

    signal = ImportSignal(tmp_path)
    signal.load_from_file(active)

    assert signal.dep_files() == {
        "src/helper.ts",
        "src/nested/index.ts",
        "src/dynamic.tsx",
    }
    assert signal.score_chunk("src/helper.ts") == 1.0
    assert signal.score_chunk("src/missing.ts") == 0.0


def test_import_signal_resolves_python_absolute_imports(tmp_path):
    package = tmp_path / "pkg"
    package.mkdir()
    active = package / "active.py"
    active.write_text("from pkg.helper import run\nimport pkg.other\n", encoding="utf-8")
    (package / "helper.py").write_text("def run(): pass\n", encoding="utf-8")
    (package / "other.py").write_text("value = 1\n", encoding="utf-8")

    signal = ImportSignal(tmp_path)
    signal.load_from_file(active)

    assert signal.dep_files() == {"pkg/helper.py", "pkg/other.py"}
