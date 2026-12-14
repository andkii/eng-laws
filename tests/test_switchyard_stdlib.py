"""P1 AC5: every absolute import under switchyard/ is the standard library or switchyard itself.
Run: python3 -m unittest discover -s tests -v
"""
import ast
import os
import sys
import unittest

PACKAGE = os.path.join(os.path.dirname(__file__), "..", "switchyard")


def absolute_imports(path):
    with open(path) as f:
        tree = ast.parse(f.read(), path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            yield node.module.split(".")[0]


class StdlibOnly(unittest.TestCase):
    def test_no_third_party_imports(self):
        files = [os.path.join(d, f) for d, _, names in os.walk(PACKAGE) for f in names if f.endswith(".py")]
        self.assertGreater(len(files), 5)
        for path in files:
            for name in absolute_imports(path):
                with self.subTest(file=os.path.relpath(path, PACKAGE), module=name):
                    self.assertTrue(name in sys.stdlib_module_names or name == "switchyard")


if __name__ == "__main__":
    unittest.main()
