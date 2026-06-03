from pathlib import Path

import pytest

from ctxslice.chunker import CodeChunk
from ctxslice.scorer import ScoredChunk, Scorer


def make_chunk(file_path, name, content_size=40, semantic_score=0.8, start_line=1):
    chunk = CodeChunk(
        file_path=file_path,
        start_line=start_line,
        end_line=start_line + 2,
        content=name * content_size,
        language="python",
        node_type="function_definition",
        name=name,
    )
    chunk.semantic_score = semantic_score
    return chunk


class FakeGitSignal:
    def __init__(self, scores=None):
        self.scores = scores or {}

    def score_chunk(self, file_path, _start_line, _end_line):
        return self.scores.get(file_path, 0.0)


class FakeImportSignal:
    def __init__(self, dep_files=None):
        self._dep_files = set(dep_files or [])

    def load_from_file(self, _active_file):
        pass

    def score_chunk(self, file_path):
        return 1.0 if file_path in self._dep_files else 0.0

    def dep_files(self):
        return set(self._dep_files)


def test_score_combines_semantic_dependency_and_git_signals(monkeypatch, tmp_path):
    monkeypatch.setattr("ctxslice.scorer.GitSignal", lambda _repo: FakeGitSignal({"a.py": 0.5}))
    monkeypatch.setattr("ctxslice.scorer.ImportSignal", lambda _repo: FakeImportSignal({"a.py"}))

    chunk = make_chunk("a.py", "alpha", semantic_score=0.6)
    scored = Scorer(tmp_path).score([(chunk, 0.4)])

    assert len(scored) == 1
    assert scored[0].semantic_score == pytest.approx(0.6)
    assert scored[0].dep_score == pytest.approx(1.0)
    assert scored[0].git_score == pytest.approx(0.5)
    assert scored[0].composite == pytest.approx(0.55 * 0.6 + 0.25 * 1.0 + 0.20 * 0.5)
    assert scored[0].tier == "HIGH"


def test_pack_allows_multiple_chunks_from_same_file_and_skips_oversized_chunks(monkeypatch, tmp_path):
    monkeypatch.setattr("ctxslice.scorer.GitSignal", lambda _repo: FakeGitSignal())
    monkeypatch.setattr("ctxslice.scorer.ImportSignal", lambda _repo: FakeImportSignal())

    same_file_a = ScoredChunk(make_chunk("same.py", "a", content_size=40), 0.9, 0, 0, 0.9, "HIGH")
    same_file_b = ScoredChunk(make_chunk("same.py", "b", content_size=40, start_line=10), 0.8, 0, 0, 0.8, "HIGH")
    too_large = ScoredChunk(make_chunk("large.py", "x", content_size=500), 0.7, 0, 0, 0.7, "HIGH")
    small_later = ScoredChunk(make_chunk("later.py", "c", content_size=40), 0.6, 0, 0, 0.6, "HIGH")

    scorer = Scorer(tmp_path)
    packed, dep_surface = scorer.pack(
        [same_file_a, same_file_b, too_large, small_later],
        token_budget=90,
    )

    assert [item.chunk.name for item in packed] == ["a", "b", "c"]
    assert dep_surface == []


def test_pack_prioritizes_active_file_chunks_when_budget_allows(monkeypatch, tmp_path):
    monkeypatch.setattr("ctxslice.scorer.GitSignal", lambda _repo: FakeGitSignal())
    monkeypatch.setattr("ctxslice.scorer.ImportSignal", lambda _repo: FakeImportSignal())

    active = tmp_path / "active.py"
    active.write_text("print('active')\n", encoding="utf-8")
    active_low_score = ScoredChunk(make_chunk("active.py", "active", semantic_score=0.1), 0.1, 0, 0, 0.1, "DROPPED")
    other_high_score = ScoredChunk(make_chunk("other.py", "other", semantic_score=0.9), 0.9, 0, 0, 0.9, "HIGH")

    packed, _ = Scorer(tmp_path, active_file=active).pack(
        [other_high_score, active_low_score],
        token_budget=100,
        active_file=active,
    )

    assert [item.chunk.file_path for item in packed] == ["active.py", "other.py"]


def test_pack_adds_dependency_surface_only_for_files_not_already_packed(monkeypatch, tmp_path):
    monkeypatch.setattr("ctxslice.scorer.GitSignal", lambda _repo: FakeGitSignal())
    monkeypatch.setattr("ctxslice.scorer.ImportSignal", lambda _repo: FakeImportSignal({"dep.py", "included.py"}))

    included_dep = ScoredChunk(make_chunk("included.py", "included"), 0.8, 1, 0, 0.8, "HIGH")
    dep = ScoredChunk(make_chunk("dep.py", "dep"), 0.2, 1, 0, 0.2, "DROPPED")
    unrelated = ScoredChunk(make_chunk("other.py", "other"), 0.1, 0, 0, 0.1, "DROPPED")

    packed, dep_surface = Scorer(tmp_path).pack(
        [included_dep, dep, unrelated],
        token_budget=400,
    )

    assert [item.chunk.file_path for item in packed] == ["included.py"]
    assert [chunk.file_path for chunk in dep_surface] == ["dep.py"]
