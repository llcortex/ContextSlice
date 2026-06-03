"""
scorer.py — Composite relevance scoring and token-budget packing.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .chunker import CodeChunk
from .signals import GitSignal, ImportSignal

W_SEMANTIC = 0.55
W_DEP      = 0.25
W_GIT      = 0.20

TIER_HIGH   = 0.60
TIER_MEDIUM = 0.35


@dataclass
class ScoredChunk:
    chunk: CodeChunk
    semantic_score: float
    dep_score: float
    git_score: float
    composite: float
    tier: str  # "HIGH" | "MEDIUM" | "DROPPED"


class Scorer:
    def __init__(
        self,
        repo_root: Path,
        active_file: Optional[Path] = None,
        weights: Optional[tuple[float, float, float]] = None,
    ):
        self.repo_root = repo_root
        self.active_file = active_file

        w = weights or (W_SEMANTIC, W_DEP, W_GIT)
        self.w_semantic, self.w_dep, self.w_git = w

        self._git = GitSignal(repo_root)
        self._imports = ImportSignal(repo_root)
        if active_file:
            self._imports.load_from_file(active_file)

    def score(self, chunks_with_similarity: list[tuple[CodeChunk, float]]) -> list[ScoredChunk]:
        scored: list[ScoredChunk] = []

        for chunk, _ in chunks_with_similarity:
            sem = chunk.semantic_score
            dep = self._imports.score_chunk(chunk.file_path)
            git = self._git.score_chunk(chunk.file_path, chunk.start_line, chunk.end_line)

            composite = (
                self.w_semantic * sem
                + self.w_dep * dep
                + self.w_git * git
            )

            if composite >= TIER_HIGH:
                tier = "HIGH"
            elif composite >= TIER_MEDIUM:
                tier = "MEDIUM"
            else:
                tier = "DROPPED"

            chunk.semantic_score = sem
            chunk.dep_score = dep
            chunk.git_score = git
            chunk.composite_score = composite

            scored.append(ScoredChunk(
                chunk=chunk,
                semantic_score=sem,
                dep_score=dep,
                git_score=git,
                composite=composite,
                tier=tier,
            ))

        scored.sort(key=lambda s: s.composite, reverse=True)
        return scored

    def pack(
        self,
        scored: list[ScoredChunk],
        token_budget: int,
        active_file: Optional[Path] = None,
    ) -> tuple[list[ScoredChunk], list[CodeChunk]]:
        packed: list[ScoredChunk] = []
        used_tokens = 0
        dep_files = self._imports.dep_files()
        included_chunk_ids: set[str] = set()  # chunk-level dedup, not file-level
        included_files: set[str] = set()       # used only for dep-surface exclusion

        # Active file: include all its chunks first, budget permitting
        if active_file:
            try:
                active_rel = str(active_file.relative_to(self.repo_root))
                active_scored = [s for s in scored if s.chunk.file_path == active_rel]
                for s in active_scored:
                    if used_tokens + s.chunk.token_estimate <= token_budget:
                        packed.append(s)
                        used_tokens += s.chunk.token_estimate
                        included_chunk_ids.add(s.chunk.chunk_id)
                        included_files.add(s.chunk.file_path)
            except ValueError:
                pass  # active_file outside repo_root — skip priority treatment

        # Fill remaining budget by score — multiple chunks per file allowed
        for s in scored:
            if s.tier == "DROPPED":
                break
            if s.chunk.chunk_id in included_chunk_ids:
                continue
            if used_tokens + s.chunk.token_estimate > token_budget:
                # Don't break — a later smaller chunk might still fit
                continue
            packed.append(s)
            used_tokens += s.chunk.token_estimate
            included_chunk_ids.add(s.chunk.chunk_id)
            included_files.add(s.chunk.file_path)

        # Dependency surface: dep files with no chunks already packed
        dep_surface: list[CodeChunk] = []
        dep_token_budget = max(0, int(token_budget * 0.15))
        dep_tokens_used = 0

        for s in scored:
            if s.chunk.file_path in dep_files and s.chunk.file_path not in included_files:
                if dep_tokens_used + s.chunk.token_estimate <= dep_token_budget:
                    dep_surface.append(s.chunk)
                    dep_tokens_used += s.chunk.token_estimate
                    included_files.add(s.chunk.file_path)

        return packed, dep_surface

    def stats(self, scored: list[ScoredChunk]) -> dict:
        tiers = {"HIGH": 0, "MEDIUM": 0, "DROPPED": 0}
        for s in scored:
            tiers[s.tier] += 1
        return {
            "total": len(scored),
            "high": tiers["HIGH"],
            "medium": tiers["MEDIUM"],
            "dropped": tiers["DROPPED"],
        }