"""Offline tests at the CLI and HTTPS boundaries. Never contact Feishu."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import ExitStack, redirect_stdout
from unittest.mock import patch, Mock
from urllib.parse import quote

from test_employee import fields, digest
import approval_api as api
import attachments
import cli_path
import company_policy as policy
import doctor
import form
import history
import provision
import workflow as w


class MultiApp(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.use=stack.enter_context
        import webbrowser
        # Keep a record even when a workflow catches the guard exception.
        forbidden = []
        def no_ui(*a, **kw):
            forbidden.append("unexpected UI or process launch")
            raise AssertionError(forbidden[-1])
        for obj, name in ((webbrowser, "open"), (os, "system"), (subprocess, "Popen")):
            self.use(patch.object(obj, name, side_effect=no_ui))
        self.addCleanup(self.assertEqual, forbidden, [])
        self.no_ui = no_ui
        self.home=Path(self.use(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)))
        self.use(patch.dict(os.environ,CODEX_HOME=str(self.home)))
        self.code=str(uuid.uuid4()).upper()
        self.tenant=digest(b"org")
        self.config=policy.profile(self.tenant,self.code)
        self.use(patch.object(policy,"TENANT_PIN",policy.fingerprint(self.tenant.encode())))
        self.use(patch.object(policy,"PROFILE_PIN",policy.fingerprint(self.config)))
        for key in ("_app","_user","_profile"):
            self.use(patch.object(cli_path,key,None))
        self.use(patch.object(cli_path,"executable",return_value="offline"))
        self.use(patch.object(subprocess,"run",side_effect=self.cli))
        self.use(patch.object(attachments.http.client,"HTTPSConnection",side_effect=self.connection))
        self.use(patch.object(cli_path,"locate",return_value="offline"))
        self.app="demo-A"
        self.tenant_key="org"
        self.fault=""
        self.store={}
        self.routes=[]
        files=[]
        for name,role,data in (("1.pdf","invoice",b"%PDF-1.5 example %%EOF"),
                               ("2.jpg","paid",bytes.fromhex("ffd8ffe012ffd9")),
                               ("3.png","usage",bytes.fromhex("89504e470d0a1a0a49454e44"))):
            path=self.home/name
            path.write_bytes(data)
            files.append(dict(role=role,path=str(path)))
        item=dict(actor="self",claimant="self",content="合成测试",currency="CNY",amount="0.01",
                  paid_amount="0.01",expense_date="2026-12-02",paid_date="2026-12-02",
                  references=["demo"],files=files,evidence_verified=True,history_complete=True,history=[])
        self.m=dict(employee="示例",organization="verified-feishu-tenant",entity="演示",reason="模拟",
                    category="办公费",items=[item],test_only=True)
        self.path=self.home/"company-reimburse.json"

    def connection(self,host,**kw):
        self.assertEqual(host,"lf1-approval-sign.feishucdn.com")
        conn=Mock()
        def get(method,path):
            self.assertEqual(method,"GET")
            app,name,data=self.store[path[1:].split("?")[0]]
            self.assertEqual(app,self.app)
            resp=conn.getresponse.return_value
            resp.status=200
            resp.getheader.side_effect=lambda k,*a: str(len(data)) if k=="Content-Length" else "attachment; filename="+quote(name)
            resp.read.return_value=data if self.fault!="bad_download" else b"invalid"
        conn.request.side_effect=get
        return conn

    def cli(self,cmd,**kw):
        def response(obj):
            return subprocess.CompletedProcess(cmd,0,json.dumps(obj).encode(),b"")
        def ok(**data):
            return response(dict(data=data))
        if (cmd[0] != "offline" or "open" in cmd or "login" in cmd
                or any(x.startswith(("http:", "https:", "feishu:")) for x in cmd)):
            self.no_ui()
        if cmd[1:]==["profile","list"]:
            return response([dict(name="inactive",appId="other",effective=False),
                             dict(name="active",appId=self.app,effective=True)])
        if cmd[1:]==["auth","status","--json"]:
            implicit=getattr(self,"default_app",self.app)
            return response(dict(appId=implicit,brand="feishu",identities=dict(
                user=dict(openId=getattr(self,"default_uid","ou_"+implicit)))))
        if cli_path._profile:
            self.assertEqual(cmd[1:3],["--profile","active"])
            cmd=cmd[2:]
        uid="ou_"+self.app
        if cmd[1:3]==["auth","status"]:
            changed=self.fault=="switch" and self.store
            return response(dict(appId="other" if changed else self.app,brand="feishu",identities=dict(
                bot=dict(verified=self.fault!="bot"),user=dict(verified=True,openId=uid))))
        if cmd[1:3]==["auth","check"]:
            return response(dict(ok=True,granted=doctor.SCOPES))
        role=cmd[cmd.index("--as")+1]
        op=cmd[3]
        data=json.loads(kw["input"]) if kw.get("input") else {}
        self.assertEqual(role,"bot" if cmd[1:3]==["api","POST"] else "user")
        if op.endswith("/user_info"):
            return ok(open_id=uid,tenant_key=self.tenant_key,name="示例")
        if op=="search":
            return ok(approvals=[dict(approval_name=form.NAME,approval_code=self.code,is_external=False)],has_more=False)
        if op=="get":
            self.assertIn(self.code,cmd)
            return ok(approval_name=form.NAME,form=fields(form.FIELDS))
        if op=="initiated":
            return ok(instances=[],has_more=False)
        if op=="create":
            self.assertIn("--dry-run",cmd)
            return response(dict(identity="user",dry_run=True,data=dict(context=dict(user_open_id=uid),
                api=[dict(body=data,method="POST",url="/open-apis/approval/v4/instances/initiate")])))
        if op.endswith("/upload") and "--dry-run" in cmd:
            path=cmd[cmd.index("--file")+1].split("=",1)[1]
            return response(dict(identity="bot",dry_run=True,data=dict(api=[dict(body=dict(
                file=dict(path=path),form_fields=data))])))
        if op.endswith("/"+self.fault):
            return response(dict(ok=False,error=dict(code=99991672)))
        if op.endswith("/upload"):
            name=data["name"]
            code=str(uuid.uuid4())
            self.store[code]=(self.app,name,(kw["cwd"]/name).read_bytes())
            return ok(urls_detail=[dict(code=code,url="https://lf1-approval-sign.feishucdn.com/"+code+"?demo")])
        self.assertTrue(op.endswith("/preview"))
        self.assertEqual((data["user_id"],data["approval_code"]),(uid,self.code))
        rows=json.loads(data["form"])
        self.assertEqual(rows[-2]["open_ids"],[uid])
        self.assertEqual([self.store[x][0] for x in rows[-1]["value"]],[self.app]*3)
        self.routes.append(self.app)
        return ok(preview_nodes=[dict(node_id="fixed")])

    def preview(self,*extra):
        out=io.StringIO()
        with redirect_stdout(out):
            provision.provision(from_feishu=True)
        cfg=policy.read()
        for module in (w,doctor):
            self.use(patch.object(module,"POLICY",cfg))
        self.use(patch.object(w,"ORG",cfg["organization"]))
        for module in (form,history):
            self.use(patch.object(module,"CODE",cfg["approval_code"]))
        job=self.home/self.app
        job.mkdir(mode=0o700,exist_ok=True)
        with patch.object(sys,"argv",["workflow.py","preview","--job",str(job),*extra]), \
             patch.object(sys,"stdin",io.StringIO(json.dumps(self.m))), redirect_stdout(io.StringIO()) as result:
            w.main()
        return json.loads(result.getvalue())

    def test_two_apps_fresh_then_reuse(self):
        for self.app in ("demo-A","demo-B"):
            result=self.preview()
            self.assertEqual((result["attachments"],result["nodes"],result["stage"]),(3,1,"仅预览，未提交"))
            self.assertEqual(self.path.read_bytes(),self.config)
        self.assertEqual(self.routes,["demo-A","demo-B"])
        self.assertEqual(len(self.store),6)

    def test_legacy_config_other_app(self):
        original=policy.encode(dict(json.loads(self.config),allowed_apps=[digest(b"old")]))
        self.path.write_bytes(original)
        with patch.object(provision,"LEGACY_PROFILE_PIN",policy.fingerprint(original)):
            self.assertEqual(self.preview()["attachments"],3)
        self.assertEqual(self.path.read_bytes(),original)

    def test_tampered_cached_form(self):
        self.path.write_bytes(policy.encode(dict(json.loads(self.config),approval_code=str(uuid.uuid4()).upper())))
        self.assertEqual(policy.read(),{})

    def test_other_tenant_with_config(self):
        self.path.write_bytes(self.config)
        self.tenant_key="external"
        with self.assertRaisesRegex(api.Stop,"tenant_mismatch"):
            self.preview()
        self.assertFalse(self.store)

    def test_cached_config_unverified_bot(self):
        self.path.write_bytes(self.config)
        self.fault="bot"
        with self.assertRaisesRegex(api.Stop,"app_unverified"):
            self.preview()
        self.assertFalse(self.store)

    def test_prepared_receipt_cannot_switch_app(self):
        result=self.preview()
        job=self.home/self.app
        claimant=api.identity()
        with patch.object(cli_path,"_app","changed"):
            with self.assertRaisesRegex(api.Stop,"应用已变更"):
                w.build_claim(self.m,claimant,form.read(),job,result["confirmation"])

    def test_stop_on_changed_profile(self):
        self.fault="switch"
        with self.assertRaisesRegex(api.Stop,"app_changed"):
            self.preview()
        self.assertEqual(len(self.store),1)

    def test_missing_upload_permission(self):
        self.fault="upload"
        with self.assertRaisesRegex(api.Stop,"上传审批附件 99991672"):
            self.preview()
        self.assertFalse(self.store)

    def test_missing_preview_permission(self):
        self.fault="preview"
        with self.assertRaisesRegex(api.Stop,"预览审批流程 99991672"):
            self.preview()
        self.assertEqual(len(self.store),3)
        self.assertFalse(list((self.home/self.app).glob("*.json")))

    def test_bad_download(self):
        self.fault="bad_download"
        with self.assertRaisesRegex(api.Stop,"回验未通过"):
            self.preview()
        self.assertEqual(len(self.store),1)
        self.assertFalse(self.routes)
