"""Runtime dependency prompts should match the extractor fallback semantics."""

from pathlib import Path

from book_to_skill import dependencies


def _fail_install(packages):
    raise AssertionError(f"unexpected dependency installation: {packages}")


def test_pdf_preflight_accepts_one_available_python_parser(monkeypatch):
    monkeypatch.setattr(dependencies.shutil, "which", lambda _command: None)
    monkeypatch.setattr(
        dependencies,
        "python_module_available",
        lambda module: module == "pypdf",
    )
    monkeypatch.setattr(dependencies, "install_python_packages", _fail_install)

    dependencies.prepare_dependencies(".pdf", "text", "yes")


def test_html_preflight_accepts_available_trafilatura(monkeypatch):
    monkeypatch.setattr(
        dependencies,
        "python_module_available",
        lambda module: module == "trafilatura",
    )
    monkeypatch.setattr(dependencies, "install_python_packages", _fail_install)

    dependencies.prepare_dependencies(".html", "text", "yes")


def test_any_of_group_installs_only_the_preferred_parser(monkeypatch):
    installed = []
    monkeypatch.setattr(dependencies, "python_module_available", lambda _module: False)
    monkeypatch.setattr(
        dependencies,
        "install_python_packages",
        lambda packages: installed.append(packages) or False,
    )

    dependencies.offer_dependency_install(
        feature="HTML extraction",
        module_names=["trafilatura", "bs4"],
        fallback="the stdlib HTML parser",
        install_mode="yes",
        any_of_modules=True,
    )

    assert installed == [["trafilatura"]]


def test_all_required_group_still_installs_every_missing_package(monkeypatch):
    installed = []
    monkeypatch.setattr(dependencies, "python_module_available", lambda _module: False)
    monkeypatch.setattr(
        dependencies,
        "install_python_packages",
        lambda packages: installed.append(packages) or False,
    )

    dependencies.offer_dependency_install(
        feature="EPUB extraction",
        module_names=["ebooklib", "bs4"],
        fallback="a stdlib ZIP/HTML parser",
        install_mode="yes",
    )

    assert installed == [["ebooklib", "beautifulsoup4"]]


def test_non_tty_ask_prints_fallback_notice_and_skill_instructs_asking(monkeypatch, capsys):
    monkeypatch.setattr(dependencies, "python_module_available", lambda _module: False)
    monkeypatch.setattr(dependencies, "install_python_packages", _fail_install)
    monkeypatch.setattr(dependencies.sys.stdin, "isatty", lambda: False)

    dependencies.offer_dependency_install(
        feature="HTML extraction",
        module_names=["trafilatura", "bs4"],
        fallback="the stdlib HTML parser",
        install_mode="ask",
        any_of_modules=True,
    )

    out = capsys.readouterr().out
    assert "Non-interactive mode or install disabled; using fallback." in out

    skill_text = (Path(__file__).resolve().parents[1] / "SKILL.md").read_text(encoding="utf-8")
    assert (
        "If a better extractor is missing, it asks at a terminal, else uses the fallback. "
        "If it can't ask, tell the user; rerun with `--install-missing yes` only if they agree."
    ) in skill_text
