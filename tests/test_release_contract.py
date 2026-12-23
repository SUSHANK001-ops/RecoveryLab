"""Prevent the worker, packaging and deployment versions from drifting."""
from pathlib import Path
import tomllib
import unittest

from recoverylab import __version__
from recoverylab.kubernetes import IMAGE

ROOT = Path(__file__).resolve().parents[1]


class ReleaseContractTests(unittest.TestCase):
    def test_version_metadata_and_worker_image_agree(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())
        self.assertEqual(project["project"]["version"], __version__)
        self.assertEqual(IMAGE, f"recoverylab:{__version__}")
        chart = (ROOT / "charts/recoverylab/Chart.yaml").read_text().splitlines()
        self.assertIn(f"version: {__version__}", chart)
        self.assertIn(f'appVersion: "{__version__}"', chart)
        values = (ROOT / "charts/recoverylab/values.yaml").read_text()
        self.assertIn(f"worker:\n  image: {IMAGE}\n", values)
        reports = (ROOT / "kubernetes/monitoring/reports.yaml").read_text()
        self.assertIn(f"image: {IMAGE}\n", reports)

    def test_ci_builds_and_installs_the_same_release_version(self):
        workflow = (ROOT / ".github/workflows/ci.yaml").read_text()
        self.assertIn(f"-t {IMAGE} .", workflow)
        self.assertIn(f"kind load docker-image {IMAGE}", workflow)
        self.assertIn(f"/tmp/recoverylab-{__version__}.tgz", workflow)
