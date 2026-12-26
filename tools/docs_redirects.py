"""Keep case-only legacy redirects from overwriting pages on Windows."""

import logging
import os


def on_files(files, config):
    redirects = config.plugins["redirects"].redirects
    for old, target in list(redirects.items()):
        if old != target and os.path.normcase(old) == os.path.normcase(target):
            logging.getLogger("mkdocs").warning(
                "Skipping case-colliding redirect %s -> %s on this filesystem", old, target
            )
            del redirects[old]
    return files
