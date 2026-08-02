"""Make verify/ importable and expose a fixture loader.

checks.py is deliberately free of side effects, so these tests exercise the
entire checking surface against captured JSON with no lab and no Docker. That
is what lets the CI "unit" job run on every push in seconds.
"""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "verify"))

FIXTURE_DIR = os.path.join(ROOT, "tests", "fixtures")


@pytest.fixture
def load_fixture():
    def _load(name):
        with open(os.path.join(FIXTURE_DIR, name), encoding="utf-8") as fh:
            return json.load(fh)
    return _load
