"""Run every test, and succeed only if every one of them ran and passed.

    python -B -m tests        from the main folder of the repository

`python -m unittest` also reports success when tests were skipped, or when a file was never
loaded. This command does not. It reads the test files to see which tests they define, and then
checks that each one ran. Anything skipped or expected to fail counts as a problem."""
import ast
import collections
import importlib
import os
import sys
import unittest

FOLDER = os.path.dirname(os.path.abspath(__file__))


def defined(path, module):
    """-> (names of the tests this file defines, problems)"""
    with open(path, "rb") as f:
        tree = ast.parse(f.read())
    names, problems = [], []
    for node in tree.body:
        inside = node.body if isinstance(node, ast.ClassDef) else [node]
        for item in inside:
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                if item is node:
                    problems.append(f"{module}.{item.name} is outside a class, so unittest never runs it")
                else:
                    names.append(f"{module}.{node.name}.{item.name}")
    problems += [f"{name} is defined twice, and only the last one runs" for name, n in collections.Counter(names).items() if n > 1]
    return set(names), problems


class Result(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = collections.Counter()

    def startTest(self, test):
        self.started[test.id()] += 1
        super().startTest(test)


def main():
    root, package = os.path.split(FOLDER)
    sys.path[:0] = [root]
    expected, problems, suite, files = set(), [], unittest.TestSuite(), 0
    for folder, folders, names in os.walk(FOLDER):
        folders[:] = sorted(d for d in folders if d != "__pycache__")
        for name in sorted(n for n in names if n.endswith(".py")):
            path = os.path.join(folder, name)
            module = ".".join([package, *os.path.relpath(path, FOLDER)[:-3].split(os.sep)])
            try:
                tests, wrong = defined(path, module)
            except (SyntaxError, ValueError) as e:
                problems.append(f"{module} could not be read: {type(e).__name__}")
                continue
            problems += wrong
            expected |= tests                # also from a file whose name means it is not loaded below
            if not name.startswith("test"):
                continue
            files += 1
            try:
                found = unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(module))
            except KeyboardInterrupt:
                raise
            except BaseException as e:       # even a file that calls sys.exit(0)
                problems.append(f"{module} could not be imported: {type(e).__name__}: {e}")
                continue
            if not found.countTestCases():
                problems.append(f"{module} has no tests")
            suite.addTest(found)

    total = suite.countTestCases()
    result = unittest.TextTestRunner(resultclass=Result, stream=sys.stderr).run(suite)
    for kind, tests in (("failed", result.failures), ("stopped with an error", result.errors),
                        ("skipped", result.skipped), ("was expected to fail", result.expectedFailures)):
        problems += [f"{kind}: {test.id()}" for test, _ in tests]
    problems += [f"passed but was expected to fail: {test.id()}" for test in result.unexpectedSuccesses]
    problems += [f"never ran: {name}" for name in sorted(expected - set(result.started))]
    if not total or result.testsRun != total:
        problems.append(f"{result.testsRun} of {total} tests ran")
    if not result.wasSuccessful() and not problems:
        problems.append("unittest reports a failure")

    print(f"\nTest files: {files}. Tests defined: {len(expected)}. Tests run: {result.testsRun}.")
    for problem in problems:
        print("PROBLEM:", problem.encode("ascii", "backslashreplace").decode())
    print(f"Result: {'FAILED, ' + str(len(problems)) + ' problem(s)' if problems else 'ALL TESTS PASSED, none skipped'}", flush=True)
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit("This command always runs every test, and takes no options. For some of them, use: python -m unittest")
    sys.exit(main())
