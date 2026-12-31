"""Cells for src/saphan_agent/flowrun.py: the manifest digest and the order bullets.

The digest is sha256: + hex(sha256(data)) over the manifest file's exact bytes,
and the bullets are the two order bullets the engine reads
for a flow-run order:

    - flow-manifest: <path>
    - flow: <digest>
"""

from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from saphan_agent.flowrun import flow_run_bullets, manifest_digest

_REPO = Path(__file__).resolve().parents[1]
_MANIFEST = _REPO / "examples" / "langgraph_demo" / "flow.manifest.json"
_MANIFEST_BYTES = _MANIFEST.read_bytes()

# Computed with saphan_agent.flowrun.manifest_digest over the committed manifest's exact bytes.
_MANIFEST_DIGEST_LITERAL = "sha256:3b439b4b41fe736a20b8a7794eebdd746435989d93c0c31a9d51693c0d28af06"


class ManifestDigestTests(unittest.TestCase):
    def test_digest_is_sha256_prefixed_hex_over_the_exact_bytes(self):
        self.assertEqual(manifest_digest(b""), "sha256:" + hashlib.sha256(b"").hexdigest())
        self.assertEqual(manifest_digest(b"one"), "sha256:" + hashlib.sha256(b"one").hexdigest())

    def test_digest_of_the_committed_demo_manifest_matches_the_pasted_literal(self):
        self.assertEqual(manifest_digest(_MANIFEST_BYTES), _MANIFEST_DIGEST_LITERAL)

    def test_one_byte_change_changes_the_digest(self):
        mutated = bytearray(_MANIFEST_BYTES)
        mutated[0] ^= 1
        self.assertNotEqual(manifest_digest(bytes(mutated)), manifest_digest(_MANIFEST_BYTES))


class FlowRunBulletsTests(unittest.TestCase):
    def test_bullets_are_exactly_the_two_order_bullets(self):
        bullets = flow_run_bullets("examples/langgraph_demo/flow.manifest.json", _MANIFEST_BYTES)
        self.assertEqual(
            bullets,
            [
                "- flow-manifest: examples/langgraph_demo/flow.manifest.json",
                "- flow: " + _MANIFEST_DIGEST_LITERAL,
            ],
        )


if __name__ == "__main__":
    unittest.main()
