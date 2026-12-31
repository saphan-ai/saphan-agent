"""Flow-run order helpers.

``manifest_digest`` is the digest the engine computes over a flow manifest's
exact bytes, and ``flow_run_bullets`` writes the two order bullets the engine
reads for a flow-run order:

    - flow-manifest: <path>
    - flow: <digest>

Stdlib only: the core library stays dependency-free and never imports LangGraph.
"""

from __future__ import annotations

import hashlib
from typing import List


def manifest_digest(data: bytes) -> str:
    """``sha256:`` + hex(sha256(data)) over the manifest file's exact bytes."""

    return "sha256:" + hashlib.sha256(data).hexdigest()


def flow_run_bullets(manifest_path: str, data: bytes) -> List[str]:
    """Return the two order bullets for a flow-run order, in engine order."""

    return [
        "- flow-manifest: " + manifest_path,
        "- flow: " + manifest_digest(data),
    ]
