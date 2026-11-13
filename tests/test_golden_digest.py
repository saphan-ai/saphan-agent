import hashlib
import unittest
from pathlib import Path

from saphan_agent.events import EVENTS


class GoldenDigestTests(unittest.TestCase):
    def test_golden_digest_manifest_matches_each_event(self):
        golden_dir = Path(__file__).parent / "golden"
        rows = (golden_dir / "GOLDEN.sha256").read_text().splitlines()
        declared = {}
        for row in rows:
            digest, name = row.split("  ", 1)
            declared[name] = digest
        self.assertEqual(set(declared), {f"{event}.jsonl" for event in EVENTS})
        for name, digest in declared.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((golden_dir / name).read_bytes()).hexdigest(), digest)
