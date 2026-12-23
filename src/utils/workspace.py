"""Approved workspace root shared by the Python orchestrator and Omega.

Every repository that Night Crew analyses or modifies must live inside the
approved workspace root. The location is configured with the
``NIGHTCREW_WORKSPACE_ROOT`` environment variable and defaults to the
``workspace`` directory at the root of this project.
"""

from __future__ import annotations

import os
from pathlib import Path


WORKSPACE_ENV_VAR = "NIGHTCREW_WORKSPACE_ROOT"
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKSPACE_ROOT = PROJECT_ROOT / "workspace"


def get_workspace_root() -> Path:
    """Return the resolved approved workspace root.

    The directory does not have to exist yet, but it must not be a
    filesystem root or the user's home directory, because the workspace
    is the boundary that limits what Omega can read.
    """

    configured = os.environ.get(WORKSPACE_ENV_VAR, "").strip()
    candidate = (
        Path(configured).expanduser()
        if configured
        else DEFAULT_WORKSPACE_ROOT
    )
    root = candidate.resolve()

    if root == Path(root.anchor):
        raise ValueError(
            f"{WORKSPACE_ENV_VAR} must not be a filesystem root."
        )

    try:
        home = Path.home().resolve()
    except RuntimeError:
        home = None

    if home is not None and root == home:
        raise ValueError(
            f"{WORKSPACE_ENV_VAR} must not be the home directory. "
            "Use a dedicated directory that contains only the "
            "repositories Night Crew may inspect."
        )

    return root
