"""Simulated first use with different apps, no employee credentials."""
import hashlib
import sys
from contextlib import ExitStack
from pathlib import Path
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"plugins/company-query/skills/company-reimburse/scripts"))
import discover as d


class Discovery(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.status=dict(appId="test",brand="feishu",identities=dict(
            bot=dict(verified=True),user=dict(verified=True,openId="ou_test")))
        self.access=dict(ok=True,granted=list(d.doctor.SCOPES))
        self.me=dict(open_id="ou_test",tenant_key="org")
        self.record=dict(approval_code="sample",approval_name=d.form.NAME,is_external=False)
        self.rows=dict(approvals=[self.record],has_more=False)
        self.expected=d.policy.profile(hashlib.sha256(b"org").hexdigest(),"sample")
        for key,val in [("TENANT_PIN",b"org"),("PROFILE_PIN",self.expected)]:
            raw=val if key=="PROFILE_PIN" else hashlib.sha256(val).hexdigest().encode()
            stack.enter_context(patch.object(d.policy,key,d.policy.fingerprint(raw)))
        self.run=stack.enter_context(patch.object(d.doctor,"run",side_effect=self.auth))
        self.user=stack.enter_context(patch.object(d.api,"identity",return_value=self.me))
        self.call=stack.enter_context(patch.object(d.api,"call",side_effect=self.catalog))
        self.inspect=stack.enter_context(patch.object(d.form,"inspect"))
    def auth(self,*args):
        self.assertEqual(args[0],"auth")
        self.assertIn(args[1],["status","check"])
        return self.status if args[1]=="status" else self.access
    def catalog(self,*args,**kw):
        self.assertEqual(args[:2],("approval","approvals"))
        self.assertIn(args[2],["search","get"])
        self.assertIn("user",args)
        return self.rows if args[2]=="search" else {}
    def refused(self,msg):
        with self.assertRaisesRegex(d.api.Stop,msg):
            d.resolve()
    def test_first_login_then_resolve(self):
        user=self.status["identities"]["user"]
        user["verified"]=False
        self.refused("login")
        self.call.assert_not_called()
        user["verified"]=True
        self.assertEqual(d.resolve(),self.expected)
        self.assertEqual(self.call.call_count,2)
        self.inspect.assert_called_once()
    def test_same_company_another_app(self):
        self.status["appId"]="different"
        self.assertEqual(d.resolve(),self.expected)
        self.assertNotIn(b"allowed_apps",self.expected)
    def test_no_login_for_wrong_brand_or_invalid_bot(self):
        self.status["brand"]="lark"
        self.refused("brand_mismatch")
        self.status["brand"]="feishu"
        self.status["identities"]["bot"]["verified"]=False
        self.refused("app_unverified")
        self.call.assert_not_called()
    def test_scope_account_and_tenant(self):
        self.access["ok"]=False
        self.refused("user_scope")
        self.access["ok"]=True
        self.me["open_id"]="ou_changed"
        self.refused("identity_mismatch")
        self.me.update(open_id="ou_test",tenant_key="other")
        self.refused("tenant_mismatch")
        self.call.assert_not_called()
    def test_duplicate_or_wrong_form(self):
        self.rows["approvals"].append(self.record)
        self.refused("ambiguous")
        self.rows["approvals"].pop()
        self.record["is_external"]=True
        self.refused("ambiguous")
        self.record.update(is_external=False,approval_code="different")
        self.refused("approval_mismatch")
        self.inspect.assert_not_called()
    def test_looping_pages(self):
        self.rows.update(has_more=True,page_token="same")
        self.refused("catalog_unverified")
    def test_changed_identity(self):
        self.user.side_effect=[self.me,dict(self.me,open_id="ou_new")]
        self.refused("identity_mismatch")
