"""Protect canonical documentation when redirects differ only by case."""

import ntpath
import posixpath
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tools import docs_redirects


class RedirectCollisionTests(unittest.TestCase):
    def run_hook(self, normalize):
        redirects = {"USAGE.md": "usage.md", "HOW_IT_WORKS.md": "how-it-works.md"}
        config = SimpleNamespace(plugins={"redirects": SimpleNamespace(redirects=redirects)})
        with patch.object(docs_redirects.os.path, "normcase", normalize):
            docs_redirects.on_files([], config)
        return redirects

    def test_case_insensitive_build_preserves_noncolliding_redirect(self):
        self.assertEqual(self.run_hook(ntpath.normcase), {"HOW_IT_WORKS.md": "how-it-works.md"})

    def test_case_sensitive_build_keeps_legacy_redirects(self):
        self.assertEqual(len(self.run_hook(posixpath.normcase)), 2)
