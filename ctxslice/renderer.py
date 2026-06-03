"""
renderer.py — Renders scored chunks into .ctxslice.md

Output format is designed for Cursor:
- Drag .ctxslice.md into Cursor chat as @file context
- Or reference it in .cursorrules for auto-inclusion

Structure:
    Header (stats, provenance)
    HIGH relevance chunks (full content)
    MEDIUM relevance chunks (full content)
    DEPENDENCY SURFACE (collapsed — types/interfaces from import graph)
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from .chunker import CodeChunk
from .scorer import ScoredChunk

LANG_FENCE: dict[str, str] = {
    "typescript": "typescript",
    "javascript": "javascript",
    "java": "java",
    "python": "python",
    "go": "go",
    "rust": "rust",
    "kotlin": "kotlin",
    "swift": "swift",
    "cpp": "cpp",
    "c": "c",
    "c_sharp": "csharp",
    "ruby": "ruby",
    "text": "text",
}


class Renderer:

    def render(
        self,
        packed: list[ScoredChunk],
        dep_surface: list[CodeChunk],
        task: str,
        active_file: Optional[Path],
        repo_root: Path,
        total_chunks_before: int,
        total_files_before: int,
        token_budget: int,
    ) -> str:
        lines: list[str] = []

        # ---- Header --------------------------------------------------------
        used_tokens = sum(s.chunk.token_estimate for s in packed)
        dep_tokens = sum(c.token_estimate for c in dep_surface)
        total_tokens = used_tokens + dep_tokens
        included_files = len({s.chunk.file_path for s in packed})
        total_files_after = included_files + len({c.file_path for c in dep_surface})

        high_count = sum(1 for s in packed if s.tier == "HIGH")
        medium_count = sum(1 for s in packed if s.tier == "MEDIUM")

        lines.append("<!-- ctxslice: semantic context pre-filter for Cursor -->")
        lines.append(f"<!-- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} -->")
        lines.append("")
        lines.append("# ctxslice context")
        lines.append("")
        lines.append("```")
        lines.append(f"Task    : {task}")
        if active_file:
            lines.append(f"File    : {active_file.relative_to(repo_root)}")
        lines.append(f"Tokens  : {total_tokens:,} / {token_budget:,}")
        lines.append(f"Files   : {total_files_after} / {total_files_before} (pruned)")
        lines.append(f"Chunks  : {len(packed)} included ({high_count} HIGH, {medium_count} MEDIUM)")
        lines.append("```")
        lines.append("")

        # ---- HIGH tier -----------------------------------------------------
        high = [s for s in packed if s.tier == "HIGH"]
        if high:
            lines.append("---")
            lines.append("## HIGH RELEVANCE")
            lines.append("")
            for s in high:
                lines.extend(self._render_chunk(s.chunk, score=s.composite, show_score=True))

        # ---- MEDIUM tier ---------------------------------------------------
        medium = [s for s in packed if s.tier == "MEDIUM"]
        if medium:
            lines.append("---")
            lines.append("## MEDIUM RELEVANCE")
            lines.append("")
            for s in medium:
                lines.extend(self._render_chunk(s.chunk, score=s.composite, show_score=True))

        # ---- Dependency surface --------------------------------------------
        if dep_surface:
            lines.append("---")
            lines.append("## DEPENDENCY SURFACE")
            lines.append("> Files in import graph — included for type/interface correctness")
            lines.append("")
            for chunk in dep_surface:
                lines.extend(self._render_chunk(chunk, score=None, show_score=False))

        return "\n".join(lines) + "\n"

    def _render_chunk(
        self,
        chunk: CodeChunk,
        score: Optional[float],
        show_score: bool,
    ) -> list[str]:
        lines: list[str] = []

        # Section header
        label = chunk.name if chunk.name else chunk.node_type
        score_str = f" · score {score:.2f}" if show_score and score is not None else ""
        lines.append(f"### `{chunk.file_path}` — {label}{score_str}")
        lines.append(f"> Lines {chunk.start_line}–{chunk.end_line}")
        lines.append("")

        fence = LANG_FENCE.get(chunk.language, chunk.language)
        lines.append(f"```{fence}")
        lines.append(chunk.content)
        lines.append("```")
        lines.append("")

        return lines

    def write(self, content: str, output_path: Path):
        output_path.write_text(content, encoding="utf-8")
