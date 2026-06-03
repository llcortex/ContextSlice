"""
signals.py — Non-semantic relevance signals.

Two signals complement pure embedding similarity:

1. GitSignal   — which files/symbols are currently being modified (recency)
2. ImportSignal — which files are in the static dependency graph of the
                  active file (correctness surface)

These are combined with the semantic score in scorer.py.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

try:
    import git
    GIT_AVAILABLE = True
except ImportError:
    GIT_AVAILABLE = False


# ---------------------------------------------------------------------------
# Git signal
# ---------------------------------------------------------------------------

class GitSignal:
    """
    Extracts changed files and symbols from the current git diff.

    Covers:
    - Staged changes (git diff --cached)
    - Unstaged changes (git diff)
    - Untracked files
    """

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self._changed_files: Optional[set[str]] = None
        self._changed_lines: Optional[dict[str, set[int]]] = None

    def _load(self):
        if self._changed_files is not None:
            return

        self._changed_files = set()
        self._changed_lines = {}

        if not GIT_AVAILABLE:
            return

        try:
            repo = git.Repo(self.repo_root, search_parent_directories=True)
        except Exception:
            return

        # Staged + unstaged diffs
        for diff_type in ("HEAD", None):
            try:
                if diff_type == "HEAD":
                    diffs = repo.index.diff("HEAD")
                else:
                    diffs = repo.index.diff(None)

                for diff in diffs:
                    fp = diff.a_path or diff.b_path
                    if fp:
                        self._changed_files.add(fp)
            except Exception:
                pass

        # Also parse raw diff for changed line numbers
        try:
            raw = repo.git.diff("HEAD", unified=0)
            self._parse_diff_lines(raw)
        except Exception:
            pass

        # Untracked files
        try:
            for uf in repo.untracked_files:
                self._changed_files.add(uf)
        except Exception:
            pass

    def _parse_diff_lines(self, raw_diff: str):
        """Parse unified diff to extract changed line ranges per file."""
        current_file = None
        hunk_pattern = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

        for line in raw_diff.splitlines():
            if line.startswith("+++ b/"):
                current_file = line[6:]
                if current_file not in self._changed_lines:
                    self._changed_lines[current_file] = set()
            elif current_file and line.startswith("@@"):
                m = hunk_pattern.match(line)
                if m:
                    start = int(m.group(1))
                    count = int(m.group(2)) if m.group(2) else 1
                    self._changed_lines[current_file].update(range(start, start + count))

    def changed_files(self) -> set[str]:
        self._load()
        return self._changed_files

    def score_chunk(self, file_path: str, start_line: int, end_line: int) -> float:
        """
        Returns a score in [0, 1]:
        - 1.0 if chunk overlaps directly with changed lines
        - 0.5 if file is changed but no line-level data
        - 0.0 if file not changed
        """
        self._load()

        if file_path not in self._changed_files:
            return 0.0

        changed_lines = self._changed_lines.get(file_path)
        if not changed_lines:
            return 0.5

        chunk_lines = set(range(start_line, end_line + 1))
        overlap = len(chunk_lines & changed_lines)
        if overlap == 0:
            return 0.2   # file changed but not this chunk specifically

        # Score by overlap ratio (capped at 1.0)
        return min(1.0, overlap / max(1, len(chunk_lines)))


# ---------------------------------------------------------------------------
# Import graph signal
# ---------------------------------------------------------------------------

class ImportSignal:
    """
    Builds a lightweight static import graph from the active file outward.

    Supports TypeScript/JavaScript and Java import patterns.
    For other languages, falls back to simple path matching.
    """

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self._dep_files: Optional[set[str]] = None

    def load_from_file(self, active_file: Optional[Path]):
        """Resolve imports from the active file (1 level deep)."""
        self._dep_files = set()

        if active_file is None or not active_file.exists():
            return

        suffix = active_file.suffix.lower()

        if suffix in (".ts", ".tsx", ".js", ".jsx"):
            self._dep_files = self._resolve_ts_imports(active_file)
        elif suffix == ".java":
            self._dep_files = self._resolve_java_imports(active_file)
        elif suffix == ".py":
            self._dep_files = self._resolve_py_imports(active_file)
        else:
            # Generic: look for string literals that look like relative paths
            self._dep_files = self._resolve_generic(active_file)

    def _resolve_ts_imports(self, file: Path) -> set[str]:
        """Parse import/require statements in TS/JS files."""
        deps: set[str] = set()
        content = file.read_text(errors="replace")

        # Match: import ... from './foo' | import('./foo') | require('./foo')
        patterns = [
            r"""from\s+['"]([^'"]+)['"]""",
            r"""import\s*\(\s*['"]([^'"]+)['"]\s*\)""",
            r"""require\s*\(\s*['"]([^'"]+)['"]\s*\)""",
        ]

        for pattern in patterns:
            for match in re.finditer(pattern, content):
                spec = match.group(1)
                if not spec.startswith("."):
                    continue  # skip node_modules
                resolved = self._resolve_relative(file.parent, spec, [".ts", ".tsx", ".js", ".jsx"])
                if resolved:
                    try:
                        deps.add(str(resolved.relative_to(self.repo_root)))
                    except ValueError:
                        pass

        return deps

    def _resolve_java_imports(self, file: Path) -> set[str]:
        """Parse Java import statements and find matching source files."""
        deps: set[str] = set()
        content = file.read_text(errors="replace")

        for match in re.finditer(r"^import\s+([\w.]+);", content, re.MULTILINE):
            fqn = match.group(1)
            # Convert com.example.Foo → search for Foo.java
            class_name = fqn.split(".")[-1]
            for candidate in self.repo_root.rglob(f"{class_name}.java"):
                try:
                    deps.add(str(candidate.relative_to(self.repo_root)))
                except ValueError:
                    pass

        return deps

    def _resolve_py_imports(self, file: Path) -> set[str]:
        deps: set[str] = set()
        content = file.read_text(errors="replace")

        for match in re.finditer(r"^from\s+(\S+)\s+import|^import\s+(\S+)", content, re.MULTILINE):
            module = match.group(1) or match.group(2)
            if not module:
                continue
            # Convert dotted.path → dotted/path.py
            rel = Path(module.replace(".", "/") + ".py")
            candidate = self.repo_root / rel
            if candidate.exists():
                deps.add(str(rel))

        return deps

    def _resolve_generic(self, file: Path) -> set[str]:
        deps: set[str] = set()
        content = file.read_text(errors="replace")
        for match in re.finditer(r"""['"](\.\.?/[^'"]+)['"]""", content):
            spec = match.group(1)
            resolved = self._resolve_relative(file.parent, spec, [])
            if resolved and resolved.exists():
                try:
                    deps.add(str(resolved.relative_to(self.repo_root)))
                except ValueError:
                    pass
        return deps

    def _resolve_relative(self, base: Path, spec: str, extensions: list[str]) -> Optional[Path]:
        """Resolve a relative import specifier to an actual file."""
        candidate = (base / spec).resolve()

        # Exact match
        if candidate.is_file():
            return candidate

        # Try with extensions
        for ext in extensions:
            with_ext = candidate.with_suffix(ext)
            if with_ext.is_file():
                return with_ext

        # Try index file (e.g. ./foo → ./foo/index.ts)
        for ext in extensions:
            index = candidate / f"index{ext}"
            if index.is_file():
                return index

        return None

    def dep_files(self) -> set[str]:
        if self._dep_files is None:
            return set()
        return self._dep_files

    def score_chunk(self, file_path: str) -> float:
        """
        Returns 1.0 if file is a direct dependency, 0.0 otherwise.
        (Binary signal — either you're in the import graph or you're not.)
        """
        if self._dep_files is None:
            return 0.0
        return 1.0 if file_path in self._dep_files else 0.0
