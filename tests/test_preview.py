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
    def test_original_marketplace_and_name(self):
        market=json.loads((ROOT/'.agents/plugins/marketplace.json').read_text())
        plugin=json.loads((PLUGIN/'.codex-plugin/plugin.json').read_text())
        self.assertEqual(market['name'],'memova-company-query-preview')
        self.assertEqual(plugin['name'],'company-query-preview')
        self.assertIn(plugin['version'],(ROOT/'setup.sh').read_text())

    def test_installation_guide_is_packaged_and_selectable(self):
        meta = json.loads((PLUGIN/".codex-plugin/plugin.json").read_text())
        guide = meta["onboardingSkill"]
        self.assertEqual(guide, meta["extensions"]["com.openai"]["onboardingSkill"])
        self.assertEqual((PLUGIN/guide).resolve(), SKILLS/"company-query-setup/SKILL.md")
        self.assertIn("install_setup.py finish", (PLUGIN/guide).read_text())
        self.assertIn("install_setup.py", (ROOT/"setup.sh").read_text())
        self.assertIn(guide[2:], (ROOT/"setup.sh").read_text())

    def test_no_approval_ui_fallback_in_setup_or_continuation(self):
        skill = SKILLS/"company-reimburse"
        instructions = (skill/"SKILL.md").read_text()
        self.assertIn("全程后台", instructions)
        self.assertIn("原对话续办", instructions)
        for name in ("company-query-setup", "company-reimburse"):
            prompt = (SKILLS/name/"agents/openai.yaml").read_text().split("default_prompt:")[-1]
            self.assertIn("公司查询 2.0 测试版", prompt)
        self.assertIn("禁止打开网页、桌面审批表单", (SKILLS/"company-query-setup/SKILL.md").read_text())
        self.assertNotIn("审批 → 报销申请", (skill/"references/setup.md").read_text())

    def test_ui_or_unapproved_routes_fail_before_cli(self):
        with patch.object(subprocess,"run") as runner:
            for cmd in [
                ("open","-a","Feishu"),
                ("auth","login"),
                ("api","GET","https://www.feishu.cn/approval","--as","user"),
                ("api","POST","/open-apis/approval/v4/instances/initiate","--as","user"),
                ("api","POST","/open-apis/approval/v4/files/upload","--as","user","--file","file=./a.pdf"),
                ("approval","instances","create","--as","bot","--yes"),
                ("approval","instances","create","--as","user"),
                ("approval","instances","create","--as","user","--yes","--open"),
            ]:
                with self.subTest(cmd=cmd), self.assertRaisesRegex(approval_api.Stop,"非报销后台"):
                    approval_api.call(*cmd)
            runner.assert_not_called()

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

    def test_missing_settings_grouped_without_login(self):
        def no_app(*args):
            self.assertEqual(args,("auth","status"))
            raise doctor.Issue("app_config_required")
        with patch.object(doctor,"POLICY",{}):
            issues=doctor.check(read=no_app,locate=lambda _:True)["issues"]
            self.assertEqual(issues,["company_policy_missing","app_config_required"])

    def test_managed_profile_untrusted_or_missing(self):
        import os
        import provision
        with tempfile.TemporaryDirectory(dir=ROOT) as td, patch.dict(os.environ, HOME=td,CODEX_HOME=td):
            home=Path(td)
            self.assertRaises(SystemExit,provision.provision,True)
            source=home/".config/memova/company-reimburse.json"
            source.parent.mkdir(parents=True)
            source.write_text("{}")
            self.assertRaises(SystemExit,provision.provision,True)
            self.assertFalse((home/source.name).exists())
            (home/source.name).write_text("preserve")
            self.assertRaises(SystemExit,provision.provision,True)
            self.assertEqual((home/source.name).read_text(),"preserve")

if __name__=='__main__':
    unittest.main()

class IconAssets(unittest.TestCase):
    def test_test_marketplace_icons(self):
        from xml.etree import ElementTree as ET
        ui=json.loads((PLUGIN/'.codex-plugin/plugin.json').read_text())['interface']
        self.assertNotEqual(ui['composerIcon'],ui['logo'])
        for field in ('logo','composerIcon'):
            asset=(PLUGIN/ui[field]).resolve()
            self.assertEqual(asset.parent,PLUGIN/'assets')
            self.assertLess(asset.stat().st_size,5*1024*1024)
            root=ET.parse(asset).getroot()
            self.assertEqual(root.get('viewBox'),'0 0 1024 1024')
            for node in root.iter():
                self.assertIn(node.tag.split('}')[-1],{'svg','title','defs','linearGradient',
                              'stop','g','rect','path','circle'})
                self.assertFalse(any('href' in k or k.startswith('on') for k in node.attrib))
