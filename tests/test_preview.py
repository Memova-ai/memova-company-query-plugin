"""Offline regression tests for the preview release. No external account required."""
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT/'plugins/company-query'
SKILLS = PLUGIN/'skills'
SCRIPTS = SKILLS/'company-reimburse/scripts'
sys.path.insert(0, str(SCRIPTS))
import approval_api
import doctor
import workflow

class PreviewBoundary(unittest.TestCase):
    def test_marketplace_is_separate(self):
        market=json.loads((ROOT/'.agents/plugins/marketplace.json').read_text())
        plugin=json.loads((PLUGIN/'.codex-plugin/plugin.json').read_text())
        self.assertEqual(market['name'],'memova-company-query-preview')
        self.assertEqual(plugin['name'],'company-query-preview')
        self.assertIn(plugin['version'],(ROOT/'setup.sh').read_text())

    def test_check_no_external_tools(self):
        with patch.object(subprocess,'run',side_effect=AssertionError):
            result=doctor.check(locate=lambda _:None)
            self.assertIn('cli_missing',result['issues'])
            self.assertNotIn('archive',result)
            self.assertNotIn('submission_blockers',result)
            self.assertNotIn('archive',doctor.check('history',locate=lambda _:None))
            self.assertNotIn('submission_blockers',doctor.check('preview',locate=lambda _:None))

    def test_no_client_supplied_confirmation_can_unlock_submit(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as td:
            args=['workflow.py','submit-confirmed','--job',td,'--confirmation','demo']
            with patch.object(subprocess,'run',side_effect=AssertionError),patch.object(sys,'argv',args),patch.object(sys,'stdin',io.StringIO('{"archived":true}')):
                with self.assertRaises(approval_api.Stop):
                    workflow.main()
            self.assertFalse(list(Path(td).iterdir()))

    def test_no_shared_connector_in_workflows(self):
        for f in SKILLS.rglob('*'):
            if f.suffix in {'.py','.md'}:
                for tool in ('microsoft_sharepoint_', 'upload_file_to_folder', 'move_or_rename_item','list_folder_items'):
                    self.assertNotIn(tool,f.read_text(),str(f))

if __name__=='__main__':
    unittest.main()
