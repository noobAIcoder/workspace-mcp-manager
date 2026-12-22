import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]

class VersionReviewTests(unittest.TestCase):
    def render(self, old, new, ownership='standalone_distribution'):
        source = (ROOT / 'bootstrap.sh').read_text().split("<<'PYVERSIONS'\n", 1)[1].split('\nPYVERSIONS', 1)[0]
        payload = dict(ownership=ownership, installed_product_version=old,
                       candidate_product_version=new, installed_component_versions={},
                       candidate_component_versions={}, installed_distribution_id='a', candidate_distribution_id='b')
        return subprocess.check_output(['python3', '-', '', json.dumps(payload)], input=source, text=True)

    def test_order_and_warning(self):
        self.assertIn('Newer', self.render('0.9', '0.10'))
        self.assertIn('WARNING: selected release downgrades: Manager', self.render('1.0', '0.9'))
        self.assertIn('Same version', self.render('1.0', '1.0.0'))

    def test_unknown_is_not_absence(self):
        self.assertNotIn('Not installed', self.render(None, '1.0'))
        self.assertIn('Not installed', self.render(None, '1.0', 'absent'))
        self.assertNotIn('Newer', self.render('dev', '1.0'))

    def test_equal_version_different_release(self):
        self.assertIn('Different release', self.render('1.0', '1.0'))
