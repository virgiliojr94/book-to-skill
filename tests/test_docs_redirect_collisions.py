"""Exercise redirects using the actual output filesystem."""

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from tools import docs_redirects


class RedirectCollisionTests(unittest.TestCase):
    def test_filter_uses_the_output_filesystem_and_preserves_config(self):
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory) / "site"
            site.mkdir()
            (site / "usage").mkdir()
            case_insensitive = (site / "USAGE").is_dir()
            redirects = {"USAGE.md": "usage.md", "OTHER.md": "other-page.md"}
            plugin = SimpleNamespace(redirects=redirects)
            config = SimpleNamespace(site_dir=str(site), plugins={"redirects": plugin})
            docs_redirects.on_files([], config)
            self.assertEqual("USAGE.md" in plugin.redirects, not case_insensitive)
            self.assertIn("OTHER.md", plugin.redirects)
            self.assertIn("USAGE.md", redirects)
            self.assertEqual(list(site.iterdir()), [site / "usage"])

    @unittest.skipUnless(
        importlib.util.find_spec("mkdocs") and importlib.util.find_spec("mkdocs_redirects"),
        "requires MkDocs and mkdocs-redirects",
    )
    def test_mkdocs_build_preserves_usage_page(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            docs = root / "docs"
            docs.mkdir()
            (docs / "usage.md").write_text("# Actual Usage Content\n", encoding="utf-8")
            (docs / "index.md").write_text("# Home\n", encoding="utf-8")
            hook = Path(docs_redirects.__file__).resolve()
            config = root / "mkdocs.yml"
            config.write_text(
                "site_name: Test\n"
                f"hooks:\n  - {json.dumps(str(hook))}\n"
                "plugins:\n  - redirects:\n"
                "      redirect_maps:\n        USAGE.md: usage.md\n        old.md: usage.md\n",
                encoding="utf-8",
            )
            result = subprocess.run(
                [sys.executable, "-m", "mkdocs", "build", "-f", str(config)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            site = root / "site"
            usage = site / "usage" / "index.html"
            legacy = site / "USAGE" / "index.html"
            self.assertIn("Actual Usage Content", usage.read_text(encoding="utf-8"))
            self.assertIn("Redirecting", (site / "old" / "index.html").read_text(encoding="utf-8"))
            if usage.samefile(legacy):
                self.assertIn("Skipping case-colliding redirect USAGE.md", result.stderr)
            else:
                self.assertIn("Redirecting", legacy.read_text(encoding="utf-8"))
