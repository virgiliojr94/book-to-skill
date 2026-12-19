"""Testes unitários do Book-to-Skill Studio (extrator, store e pipeline offline)."""

from __future__ import annotations

import asyncio
import importlib
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class BookToSkillBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        os.environ["B2S_BOOKS_DIR"] = str(self.base / "books")
        os.environ["B2S_SKILLS_DIR"] = str(self.base / "skills")
        os.environ["B2S_UPLOADS_DIR"] = str(self.base / "books" / "_uploads")

        # Recarrega módulos para usar os diretórios temporários
        import backend.config as cfg
        import backend.extractor as ext
        import backend.skills_store as store
        import backend.runner as runner

        importlib.reload(cfg)
        importlib.reload(ext)
        importlib.reload(store)
        importlib.reload(runner)

        cfg.ensure_directories()
        self.cfg = cfg
        self.ext = ext
        self.store = store
        self.runner = runner

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_provider_key_writes_private_file(self) -> None:
        import backend.auth as auth

        key_file = self.cfg.SKILLS_DIR / ".provider_keys.json"
        with patch.object(auth, "KEYS_FILE", key_file):
            saved = auth.save_provider_key("groq", "new-secret")
            self.assertEqual(saved, {"groq": "new-secret"})
            self.assertEqual(auth.load_saved_keys(), saved)

        if os.name == "posix":
            self.assertEqual(key_file.stat().st_mode & 0o777, 0o600)

    def test_save_provider_key_fails_closed_when_permissions_cannot_be_set(self) -> None:
        import backend.auth as auth

        key_file = self.cfg.SKILLS_DIR / ".provider_keys.json"
        key_file.write_text('{"groq": "existing-secret"}', encoding="utf-8")

        with (
            patch.object(auth, "KEYS_FILE", key_file),
            patch.object(auth.os, "chmod", side_effect=PermissionError("permission denied")),
        ):
            with self.assertRaises(PermissionError):
                auth.save_provider_key("groq", "new-secret")

        self.assertEqual(
            key_file.read_text(encoding="utf-8"),
            '{"groq": "existing-secret"}',
        )
        self.assertEqual(list(key_file.parent.glob(".provider_keys.json.*")), [])

    def test_inspect_markdown_chapters(self) -> None:
        book = self.cfg.BOOKS_DIR / "clean-arch.md"
        book.write_text(
            "# Chapter 1: Introduction\n"
            + ("Architecture is about boundaries and intent. " * 20)
            + "\n\n# Chapter 2: Dependency Rule\n"
            + ("Source code dependencies must only point inward. " * 20),
            encoding="utf-8",
        )

        result = self.ext.inspect_source(book)
        self.assertEqual(result.suggested_slug, "clean-arch")
        self.assertEqual(len(result.chapters), 2)
        self.assertIn("Introduction", result.chapters[0].title)
        self.assertIn("Dependency Rule", result.chapters[1].title)

    def test_offline_pipeline_generates_skill_and_zip(self) -> None:
        book = self.cfg.BOOKS_DIR / "sample-book.md"
        book.write_text(
            "# Capítulo 1: Fundamentos\n"
            + ("Regra prática essencial para o sistema. " * 25)
            + "\n\n# Capítulo 2: Anti-Padrões\n"
            + ("Evite acoplamento circular em módulos centrais. " * 25),
            encoding="utf-8",
        )

        async def _run() -> object:
            req = self.runner.JobRequest(
                source_path=str(book),
                slug="sample-book",
                runner_mode="local_only",
                include_page_evidence=True,
            )
            job = self.runner.job_manager.start_job(req)
            assert job._task is not None
            await job._task
            return job

        job = asyncio.run(_run())
        self.assertEqual(job.status, "completed")

        skills = self.store.list_skills()
        self.assertEqual(len(skills), 1)
        self.assertEqual(skills[0]["slug"], "sample-book")
        self.assertEqual(skills[0]["chapters_count"], 2)

        skill_md = self.store.get_skill_file("sample-book", "SKILL.md")
        self.assertIn("name: sample-book", skill_md)
        self.assertIn("chapters/ch01-", skill_md)

        evidence = self.store.get_skill_file("sample-book", "evidence.json")
        self.assertIn("sample-book.md", evidence)

        # Edição e persistência
        self.store.save_skill_file("sample-book", "cheatsheet.md", "# Updated\n")
        self.assertEqual(
            self.store.get_skill_file("sample-book", "cheatsheet.md"),
            "# Updated\n",
        )

        # Roteamento sob demanda para chat
        ctx_text, sources = self.store.select_relevant_skill_context(
            "sample-book", "Quais são os anti-padrões e acoplamento circular?"
        )
        self.assertIn("SKILL.md", sources)
        self.assertTrue(any("ch02-" in s for s in sources))
        self.assertIn("acoplamento circular", ctx_text)

        # Exportação ZIP
        zip_bytes = self.store.build_skill_zip("sample-book")
        with zipfile.ZipFile(self.base / "out.zip", "w") as _:
            pass
        (self.base / "out.zip").write_bytes(zip_bytes)
        with zipfile.ZipFile(self.base / "out.zip", "r") as zf:
            names = zf.namelist()
            self.assertIn("sample-book/SKILL.md", names)
            self.assertIn("sample-book/cheatsheet.md", names)
            self.assertIn("sample-book/glossary.md", names)
            self.assertIn("sample-book/evidence.json", names)


if __name__ == "__main__":
    unittest.main()
