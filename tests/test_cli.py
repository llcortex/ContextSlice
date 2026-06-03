import pytest

pytest.importorskip("typer")
from typer.testing import CliRunner

from ctxslice import cli as cli_module


runner = CliRunner()


class FakeChunker:
    chunks = []

    def chunk_repo(self, _repo_root):
        return list(self.chunks)


class FakeIndex:
    instances = []

    def __init__(self, _repo_root):
        self.clear_all_called = False
        self.needs_reindex_called = False
        self.added = []
        self.count_value = 1
        FakeIndex.instances.append(self)

    def clear_all(self):
        self.clear_all_called = True

    def needs_reindex(self, chunks):
        self.needs_reindex_called = True
        return list(chunks)

    def add_chunks(self, chunks, show_progress=True):
        self.added.extend(chunks)

    def count(self):
        return self.count_value


@pytest.fixture(autouse=True)
def reset_fakes():
    FakeChunker.chunks = []
    FakeIndex.instances = []
    yield


def test_run_rejects_missing_active_file(tmp_path):
    result = runner.invoke(
        cli_module.app,
        ["run", "task", "--repo", str(tmp_path), "--file", str(tmp_path / "missing.py")],
    )

    assert result.exit_code == 1
    assert "--file does not exist" in result.output


def test_run_rejects_active_file_outside_repo(tmp_path):
    outside = tmp_path.parent / "outside_ctxslice_test.py"
    outside.write_text("print('outside')\n", encoding="utf-8")
    try:
        result = runner.invoke(
            cli_module.app,
            ["run", "task", "--repo", str(tmp_path), "--file", str(outside)],
        )
    finally:
        outside.unlink(missing_ok=True)

    assert result.exit_code == 1
    assert "--file is outside --repo root" in result.output


def test_run_rejects_tokens_below_minimum(tmp_path):
    result = runner.invoke(
        cli_module.app,
        ["run", "task", "--repo", str(tmp_path), "--tokens", "0"],
    )

    assert result.exit_code != 0
    assert "1000" in result.output


def test_index_force_clears_existing_collections_before_reindex(monkeypatch, tmp_path):
    from ctxslice.chunker import CodeChunk

    FakeChunker.chunks = [
        CodeChunk(
            file_path="app.py",
            start_line=1,
            end_line=2,
            content="def run():\n    return 1\n",
            language="python",
            node_type="function_definition",
            name="run",
        )
    ]
    monkeypatch.setattr("ctxslice.chunker.Chunker", lambda: FakeChunker())
    monkeypatch.setattr("ctxslice.index.ChunkIndex", FakeIndex)

    result = runner.invoke(cli_module.app, ["index", "--repo", str(tmp_path), "--force"])

    assert result.exit_code == 0
    assert FakeIndex.instances[0].clear_all_called is True
    assert FakeIndex.instances[0].needs_reindex_called is False
    assert FakeIndex.instances[0].added == FakeChunker.chunks


def test_index_incremental_uses_needs_reindex(monkeypatch, tmp_path):
    from ctxslice.chunker import CodeChunk

    FakeChunker.chunks = [
        CodeChunk(
            file_path="app.py",
            start_line=1,
            end_line=2,
            content="def run():\n    return 1\n",
            language="python",
            node_type="function_definition",
            name="run",
        )
    ]
    monkeypatch.setattr("ctxslice.chunker.Chunker", lambda: FakeChunker())
    monkeypatch.setattr("ctxslice.index.ChunkIndex", FakeIndex)

    result = runner.invoke(cli_module.app, ["index", "--repo", str(tmp_path)])

    assert result.exit_code == 0
    assert FakeIndex.instances[0].clear_all_called is False
    assert FakeIndex.instances[0].needs_reindex_called is True
    assert FakeIndex.instances[0].added == FakeChunker.chunks
