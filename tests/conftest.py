import sys
import types


def _install_tree_sitter_stubs():
    if "tree_sitter" not in sys.modules:
        tree_sitter = types.ModuleType("tree_sitter")

        class Node:
            pass

        tree_sitter.Node = Node
        sys.modules["tree_sitter"] = tree_sitter

    if "tree_sitter_languages" not in sys.modules:
        tree_sitter_languages = types.ModuleType("tree_sitter_languages")

        def unavailable(*_args, **_kwargs):
            raise RuntimeError("tree-sitter-languages is not installed")

        tree_sitter_languages.get_language = unavailable
        tree_sitter_languages.get_parser = unavailable
        sys.modules["tree_sitter_languages"] = tree_sitter_languages


_install_tree_sitter_stubs()
