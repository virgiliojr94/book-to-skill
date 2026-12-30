"""Protect canonical pages on case-insensitive output filesystems."""

import logging
import tempfile
from pathlib import Path


def _case_insensitive(site_dir):
    """Probe the actual destination, which need not follow OS defaults."""
    site_dir = Path(site_dir)
    site_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=site_dir, suffix=".probe") as probe:
        return Path(probe.name).with_suffix(".PROBE").exists()


def on_files(files, config):
    plugin = config.plugins["redirects"]
    collisions = [
        old for old, target in plugin.redirects.items()
        if old != target and old.casefold() == target.casefold()
    ]
    if collisions and _case_insensitive(config.site_dir):
        # The plugin initially shares its mapping with the configuration.
        plugin.redirects = plugin.redirects.copy()
        for old in collisions:
            target = plugin.redirects.pop(old)
            logging.getLogger("mkdocs").warning(
                "Skipping case-colliding redirect %s -> %s on this filesystem", old, target
            )
    return files
