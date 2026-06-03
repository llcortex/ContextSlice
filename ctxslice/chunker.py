"""
chunker.py — AST-level code chunking using tree-sitter.

Splits files into semantic units (functions, classes, methods) rather than
arbitrary line windows. This is the MSA analogy: we operate on blocks, not
raw token streams.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from tree_sitter import Node
from tree_sitter_languages import get_language, get_parser

# ---------------------------------------------------------------------------
# Language registry
# ---------------------------------------------------------------------------

LANG_MAP: dict[str, str] = {
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".java": "java",
    ".py": "python",
    ".go": "go",
    ".rs": "rust",
    ".kt": "kotlin",
    ".swift": "swift",
    ".cpp": "cpp",
    ".c": "c",
    ".cs": "c_sharp",
    ".rb": "ruby",
}

# Node types that represent meaningful semantic units per language
CHUNK_NODE_TYPES: dict[str, list[str]] = {
    "typescript": [
        "function_declaration",
        "method_definition",
        "class_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
        "export_statement",
        "arrow_function",
        "lexical_declaration",   # const foo = () => ...
    ],
    "javascript": [
        "function_declaration",
        "method_definition",
        "class_declaration",
        "arrow_function",
        "lexical_declaration",
        "export_statement",
    ],
    "java": [
        "class_declaration",
        "method_declaration",
        "constructor_declaration",
        "interface_declaration",
        "enum_declaration",
        "annotation_type_declaration",
    ],
    "python": [
        "function_definition",
        "async_function_definition",
        "class_definition",
        "decorated_definition",
    ],
    "go": [
        "function_declaration",
        "method_declaration",
        "type_declaration",
        "const_declaration",
    ],
    "rust": [
        "function_item",
        "impl_item",
        "struct_item",
        "enum_item",
        "trait_item",
        "mod_item",
    ],
    "kotlin": [
        "function_declaration",
        "class_declaration",
        "object_declaration",
    ],
}

# Fallback: languages not in map get these generic types
DEFAULT_CHUNK_TYPES = ["function_declaration", "class_declaration", "method_declaration"]


@dataclass
class CodeChunk:
    """A semantic unit of code extracted from a file."""

    file_path: str          # relative to repo root
    start_line: int
    end_line: int
    content: str
    language: str
    node_type: str          # e.g. "function_declaration"
    name: str               # extracted symbol name if available
    chunk_id: str = field(init=False)

    # Scoring fields (populated later)
    semantic_score: float = 0.0
    dep_score: float = 0.0
    git_score: float = 0.0
    composite_score: float = 0.0

    def __post_init__(self):
        fingerprint = f"{self.file_path}:{self.start_line}:{self.end_line}"
        self.chunk_id = hashlib.sha1(fingerprint.encode()).hexdigest()[:12]

    @property
    def token_estimate(self) -> int:
        """Rough token count: ~4 chars per token."""
        return len(self.content) // 4

    def __repr__(self):
        return f"<Chunk {self.name or self.node_type} @ {self.file_path}:{self.start_line}-{self.end_line}>"


# ---------------------------------------------------------------------------
# Chunker
# ---------------------------------------------------------------------------

class Chunker:
    """Splits source files into AST-level semantic chunks."""

    MIN_CHUNK_LINES = 3      # ignore trivial nodes
    MAX_CHUNK_TOKENS = 2000  # split oversized nodes

    def chunk_file(self, file_path: Path, repo_root: Path) -> list[CodeChunk]:
        suffix = file_path.suffix.lower()
        lang_name = LANG_MAP.get(suffix)
        if not lang_name:
            # Fallback: treat whole file as one chunk
            return self._whole_file_chunk(file_path, repo_root, "text")

        try:
            parser = get_parser(lang_name)
            language = get_language(lang_name)
        except Exception:
            return self._whole_file_chunk(file_path, repo_root, lang_name)

        source = file_path.read_bytes()
        tree = parser.parse(source)
        source_lines = source.decode("utf-8", errors="replace").splitlines()

        target_types = set(CHUNK_NODE_TYPES.get(lang_name, DEFAULT_CHUNK_TYPES))
        chunks: list[CodeChunk] = []

        self._walk(
            node=tree.root_node,
            source_lines=source_lines,
            target_types=target_types,
            file_path=str(file_path.relative_to(repo_root)),
            lang_name=lang_name,
            chunks=chunks,
            depth=0,
        )

        # If no chunks extracted (e.g. script-level file), fall back to whole file
        if not chunks:
            return self._whole_file_chunk(file_path, repo_root, lang_name)

        return chunks

    # Node types that are containers — we extract their children instead of
    # emitting the whole node as one chunk when it exceeds MAX_CHUNK_TOKENS.
    CONTAINER_TYPES = {
        "class_declaration", "class_definition", "impl_item",
        "interface_declaration", "enum_declaration", "object_declaration",
    }

    # Language-aware comment syntax for the signature header chunk.
    # Used instead of injecting // ... into Python/Ruby/etc. source text.
    LANG_COMMENT: dict[str, str] = {
        "python": "#",
        "ruby": "#",
        "go": "//",
        "rust": "//",
        "java": "//",
        "typescript": "//",
        "javascript": "//",
        "kotlin": "//",
        "swift": "//",
        "cpp": "//",
        "c": "//",
        "c_sharp": "//",
    }
    _DEFAULT_COMMENT = "//"

    def _walk(
        self,
        node: Node,
        source_lines: list[str],
        target_types: set[str],
        file_path: str,
        lang_name: str,
        chunks: list[CodeChunk],
        depth: int,
    ):
        if node.type in target_types:
            start = node.start_point[0]
            end = node.end_point[0]
            line_count = end - start + 1

            if line_count < self.MIN_CHUNK_LINES:
                return

            content = "\n".join(source_lines[start : end + 1])
            token_estimate = len(content) // 4

            # If this is a large container (class/impl/interface), recurse into
            # its children to extract individual methods instead of one giant chunk.
            if token_estimate > self.MAX_CHUNK_TOKENS and node.type in self.CONTAINER_TYPES:
                # Still emit the class signature (first few lines) as a header chunk
                sig_end = min(start + 5, end)
                comment = self.LANG_COMMENT.get(lang_name, self._DEFAULT_COMMENT)
                sig_content = "\n".join(source_lines[start : sig_end + 1]) + f"\n  {comment} ... (method chunks follow)"
                name = self._extract_name(node, source_lines)
                chunks.append(CodeChunk(
                    file_path=file_path,
                    start_line=start + 1,
                    end_line=sig_end + 1,
                    content=sig_content,
                    language=lang_name,
                    node_type=node.type + "_header",
                    name=name + " (header)",
                ))
                # Recurse to extract individual methods
                for child in node.children:
                    self._walk(child, source_lines, target_types, file_path, lang_name, chunks, depth + 1)
                return

            name = self._extract_name(node, source_lines)
            chunks.append(CodeChunk(
                file_path=file_path,
                start_line=start + 1,
                end_line=end + 1,
                content=content,
                language=lang_name,
                node_type=node.type,
                name=name,
            ))
            # Do NOT recurse — methods inside a non-oversized class are part of
            # this chunk already.
            return

        for child in node.children:
            self._walk(child, source_lines, target_types, file_path, lang_name, chunks, depth + 1)

    def _extract_name(self, node: Node, source_lines: list[str]) -> str:
        """Try to find the identifier child of a declaration node."""
        for child in node.children:
            if child.type in ("identifier", "type_identifier", "property_identifier"):
                line = source_lines[child.start_point[0]]
                col_start = child.start_point[1]
                col_end = child.end_point[1]
                return line[col_start:col_end]
        return ""

    def _whole_file_chunk(self, file_path: Path, repo_root: Path, lang_name: str) -> list[CodeChunk]:
        try:
            content = file_path.read_text(errors="replace")
        except Exception:
            return []
        lines = content.splitlines()
        if not lines:
            return []
        return [
            CodeChunk(
                file_path=str(file_path.relative_to(repo_root)),
                start_line=1,
                end_line=len(lines),
                content=content,
                language=lang_name,
                node_type="file",
                name=file_path.name,
            )
        ]

    def chunk_repo(
        self,
        repo_root: Path,
        include_exts: Optional[set[str]] = None,
        exclude_dirs: Optional[set[str]] = None,
    ) -> list[CodeChunk]:
        """Walk entire repo and chunk all source files."""
        if include_exts is None:
            include_exts = set(LANG_MAP.keys())
        if exclude_dirs is None:
            exclude_dirs = {
                ".git", "node_modules", ".next", "dist", "build",
                "__pycache__", ".venv", "venv", "target", ".gradle",
                "coverage", ".nyc_output", "out", "bin", "obj",
            }

        all_chunks: list[CodeChunk] = []

        for path in repo_root.rglob("*"):
            if not path.is_file():
                continue
            # Skip excluded dirs
            if any(part in exclude_dirs for part in path.parts):
                continue
            if path.suffix.lower() not in include_exts:
                continue
            # Skip large generated files
            try:
                if path.stat().st_size > 500_000:
                    continue
            except OSError:
                continue

            chunks = self.chunk_file(path, repo_root)
            all_chunks.extend(chunks)

        return all_chunks