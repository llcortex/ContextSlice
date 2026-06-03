from pathlib import Path

import pytest

from ctxslice import chunker as chunker_module
from ctxslice.chunker import Chunker, CodeChunk


class FakeNode:
    def __init__(self, type_, start_line, end_line, children=None, start_col=0, end_col=0):
        self.type = type_
        self.start_point = (start_line, start_col)
        self.end_point = (end_line, end_col)
        self.children = children or []


class FakeTree:
    def __init__(self, root_node):
        self.root_node = root_node


class FakeParser:
    def __init__(self, root_node):
        self.root_node = root_node

    def parse(self, _source):
        return FakeTree(self.root_node)


def test_code_chunk_uses_stable_location_id_and_token_estimate():
    chunk = CodeChunk(
        file_path="src/example.py",
        start_line=3,
        end_line=8,
        content="abcd" * 7,
        language="python",
        node_type="function_definition",
        name="work",
    )

    same_location = CodeChunk(
        file_path="src/example.py",
        start_line=3,
        end_line=8,
        content="changed content",
        language="python",
        node_type="function_definition",
        name="work",
    )
    different_location = CodeChunk(
        file_path="src/example.py",
        start_line=4,
        end_line=8,
        content=chunk.content,
        language="python",
        node_type="function_definition",
        name="work",
    )

    assert chunk.chunk_id == same_location.chunk_id
    assert chunk.chunk_id != different_location.chunk_id
    assert chunk.token_estimate == 7


def test_unknown_extension_falls_back_to_whole_file_chunk(tmp_path):
    source = tmp_path / "notes.weird"
    source.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    chunks = Chunker().chunk_file(source, tmp_path)

    assert len(chunks) == 1
    assert chunks[0].file_path == "notes.weird"
    assert chunks[0].language == "text"
    assert chunks[0].node_type == "file"
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 3


def test_oversized_python_container_splits_into_header_and_child_chunks(monkeypatch, tmp_path):
    lines = [
        "class Service:",
        "    def first(self):",
        "        value = 1",
        "        return value",
        "",
        "    def second(self):",
        "        value = 2",
        "        return value",
        "",
    ]
    source = tmp_path / "service.py"
    source.write_text("\n".join(lines), encoding="utf-8")

    class_name = FakeNode("identifier", 0, 0, start_col=6, end_col=13)
    first_name = FakeNode("identifier", 1, 1, start_col=8, end_col=13)
    second_name = FakeNode("identifier", 5, 5, start_col=8, end_col=14)
    first_method = FakeNode("function_definition", 1, 3, children=[first_name])
    second_method = FakeNode("function_definition", 5, 7, children=[second_name])
    class_node = FakeNode(
        "class_definition",
        0,
        8,
        children=[class_name, first_method, second_method],
    )
    root = FakeNode("module", 0, 8, children=[class_node])

    monkeypatch.setattr(chunker_module, "get_parser", lambda _language: FakeParser(root))
    monkeypatch.setattr(chunker_module, "get_language", lambda _language: object())
    monkeypatch.setattr(Chunker, "MAX_CHUNK_TOKENS", 1)

    chunks = Chunker().chunk_file(source, tmp_path)

    assert [chunk.node_type for chunk in chunks] == [
        "class_definition_header",
        "function_definition",
        "function_definition",
    ]
    assert chunks[0].name == "Service (header)"
    assert "# ... (method chunks follow)" in chunks[0].content
    assert "// ... (method chunks follow)" not in chunks[0].content
    assert [chunk.name for chunk in chunks[1:]] == ["first", "second"]


def test_chunk_repo_skips_excluded_directories_and_large_files(tmp_path):
    keep = tmp_path / "keep.py"
    keep.write_text("print('small script')\n", encoding="utf-8")
    excluded = tmp_path / ".venv" / "ignored.py"
    excluded.parent.mkdir()
    excluded.write_text("print('ignored')\n", encoding="utf-8")
    large = tmp_path / "large.py"
    large.write_text("x" * 500_001, encoding="utf-8")

    chunks = Chunker().chunk_repo(tmp_path)

    assert [chunk.file_path for chunk in chunks] == ["keep.py"]
