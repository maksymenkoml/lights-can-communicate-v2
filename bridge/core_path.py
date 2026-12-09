"""Find the core package for a bridge module that imports it on demand."""

import sys
from pathlib import Path

ARCHIVE = "lights-can-communicate-v2.pyz"
PACKAGE = "lights_can_communicate_v2_core"


def add_core_to_path():
    """Put the core package on ``sys.path`` from where this module runs.

    The adapter archive holds the package next to the bridge modules. The gateway
    gets the archive mounted next to its modules (the development Compose file
    mounts the package there), and a source checkout has the package one level up.
    A module imports a core submodule, calls this on ``ModuleNotFoundError`` and
    imports it again.
    """
    here = Path(__file__).resolve().parent
    for path, present in ((here / ARCHIVE, (here / ARCHIVE).is_file()),
                          (here, (here / PACKAGE).is_dir()),
                          (here.parent, (here.parent / PACKAGE).is_dir())):
        if present and str(path) not in sys.path:
            sys.path.append(str(path))
