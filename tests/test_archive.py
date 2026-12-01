"""Exercise a real search-to-audition-to-reproduction path and damaged archives."""
from pathlib import Path
import shutil
import tempfile
import unittest

from ecosound.archive import curate, export_static, verify_archive
from ecosound.evolution import CampaignConfig, run_campaign
from ecosound.storage import read_json, write_json


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.campaign = cls.root / "campaign"
        run_campaign(CampaignConfig(name="archive-qualification", seed=81, evaluations=64), cls.campaign)
        cls.archive = cls.root / "archive"
        curate([cls.campaign], cls.archive, count=2, sample_rate=16000, oversample=1)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_descendants_have_closed_ancestry_and_exact_reproduction(self):
        report = verify_archive(self.archive, rerender=2)
        self.assertTrue(report["passed"], report["errors"])
        self.assertEqual(report["genomes_validated"], 2)
        self.assertEqual(len(report["rerenders"]), 2)
        self.assertTrue(all(row["exact_float64"] for row in report["rerenders"]))
        index = read_json(self.archive / "index.json")
        for brief in index["instruments"]:
            full = read_json(self.archive / "instruments" / f"{brief['id']}.json")
            ancestors = {row["id"] for row in full["lineage"]}
            self.assertIn(full["candidate_id"], ancestors)
            self.assertTrue(full["parents"])
            self.assertTrue(all("genome" in row for row in full["lineage"]))
            self.assertTrue(all(parent in ancestors for row in full["lineage"] for parent in row["parents"]))

    def test_missing_audio_is_failed_report_and_export_refuses(self):
        damaged = self.root / "damaged"
        shutil.copytree(self.archive, damaged)
        first = read_json(damaged / "index.json")["instruments"][0]
        (damaged / "audio" / f"{first['id']}.wav").unlink()
        report = verify_archive(damaged, rerender=2)
        self.assertFalse(report["passed"])
        self.assertTrue(any("missing or corrupted" in error for error in report["errors"]))
        write_json(self.root / "damage-report.json", report)  # Must stay JSON-safe.
        with self.assertRaisesRegex(ValueError, "verification"):
            export_static(damaged, self.root / "damaged-export")

    def test_source_generations_cannot_be_mixed(self):
        altered = self.root / "altered-source"
        shutil.copytree(self.campaign, altered)
        summary = read_json(altered / "summary.json")
        summary["provenance"]["source"]["sha256"] = "0" * 64
        write_json(altered / "summary.json", summary)
        with self.assertRaisesRegex(ValueError, "different scientific source"):
            curate([self.campaign, altered], self.root / "mixed", count=2)

    def test_existing_population_is_preserved(self):
        original = (self.archive / "manifest.json").read_bytes()
        with self.assertRaisesRegex(ValueError, "already exists"):
            curate([self.campaign], self.archive, count=2)
        self.assertEqual((self.archive / "manifest.json").read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
