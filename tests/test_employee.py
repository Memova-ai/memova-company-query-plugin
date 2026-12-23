"""Feishu-only employee workflow, fully offline with synthetic receipts."""
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"plugins/company-query/skills/company-reimburse/scripts"))
import workflow as w
import approval_api as api
import readback
import attachments
import form

def digest(data):
    return hashlib.sha256(data).hexdigest()


def fields(mapping):
    return [dict(name=k,type=v,id="x"+k,required=True,
                 option={"multi":False} if v=="contact" else [{"text":"办公费","value":"opt"}],
                 children=fields(form.DETAIL) if v=="fieldList" else []) for k,v in mapping.items()]


class Pilot(unittest.TestCase):
    def setUp(self):
        self.ctx=ExitStack()
        self.addCleanup(self.ctx.close)
        self.tmp=Path(self.ctx.enter_context(tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)))
        self.job=self.tmp/"case"
        self.job.mkdir(mode=0o700)
        self.identity=dict(open_id="ou_pilot",name="示例",tenant_key="org")
        self.live=0
        self.fault=""
        self.calls=[]
        self.entries=[]
        self.defn=dict(approval_name=form.NAME,form=fields(form.FIELDS))
        self.ctx.enter_context(patch.object(form,"CODE","demo"))
        self.ctx.enter_context(patch.object(w,"ORG","演示"))
        self.ctx.enter_context(patch.object(subprocess,"run",side_effect=AssertionError("no CLI")))
        self.ctx.enter_context(patch.object(socket,"create_connection",side_effect=AssertionError("offline")))
        self.ctx.enter_context(patch.object(api,"identity",side_effect=lambda:dict(self.identity)))
        self.ctx.enter_context(patch.object(w.history,"page",side_effect=lambda token:dict(instances=self.entries,has_more=False)))
        def uploaded(p):
            self.hashes[p.name]=digest(p.read_bytes())
            return p.name
        self.ctx.enter_context(patch.object(api,"upload",side_effect=uploaded))
        self.ctx.enter_context(patch.object(api,"preview",return_value=dict(preview_nodes=[dict(node_id="fixed")])))
        self.ctx.enter_context(patch.object(api,"call",side_effect=self.fake))
        self.ctx.enter_context(patch.object(readback,"call",side_effect=self.fake))
        self.ctx.enter_context(patch.object(attachments,"download",side_effect=lambda n:(n,self.hashes[n])))
        self.files=[]
        self.hashes={}
        for role,ext in zip(("invoice","paid","usage"),("pdf","jpg","png")):
            f=self.tmp/(role+"."+ext)
            f.write_bytes({"pdf":b"%PDF-1.5 example %%EOF", "jpg":bytes.fromhex("ffd8ffe012ffd9"),
                           "png":bytes.fromhex("89504e470d0a1a0a49454e44")}[ext])
            self.files.append(dict(role=role,path=str(f)))
            self.hashes[f.name]=digest(f.read_bytes())
        item=dict(actor="self",claimant="self",content="办公",currency="CNY",amount="42.05",paid_amount="42.05",
                  paid_date="2026-12-02",expense_date="2026-12-01",references=["demo/1"],files=self.files,
                  evidence_verified=True,history_complete=True,history=[])
        self.m=dict(employee="示例",organization="演示",entity="演示",reason="模拟",category="办公费",items=[item])
        self.preview=w.prepare(self.m,self.identity,self.defn,self.job)

    def fake(self,*args,**kw):
        if kw.get("dry"):
            return dict(identity="user",dry_run=True,data=dict(context=dict(user_open_id="ou_pilot"),
                        api=[dict(body=kw["data"],method="POST",url="/open-apis/approval/v4/instances/initiate")]))
        if args[2]=="create":
            assert args==("approval","instances","create","--as","user","--yes")
            self.live+=1
            self.req=kw["data"]

            if self.fault=="timeout":raise TimeoutError
            return dict(instance_code="synthetic")
        assert args[2]=="get" and "--user-id-type" in args
        rows=json.loads(self.req["form"])
        rows[0].update(option={"key":"opt"},value="办公费")
        rows[3]["value"]=["ou_bad" if self.fault=="recipient" else "ou_pilot"]
        if self.fault=="empty_value":rows[3]["value"]=[]
        if self.fault=="wrong_id":rows[3].update(value=[],open_ids=["ou_bad"])
        if self.fault=="amount":rows[2]["value"][0][2]["value"]=123
        if self.fault=="file":rows[4]["value"][0]="other"
        return dict(definition_code="demo",definition_name=form.NAME,user_id="ou_pilot",reverted=False,
                    instance_code="synthetic",status="PENDING",form=json.dumps(rows),start_time=int(w.time.time()*1000))

    def send(self):
        return w.submit_confirmed(self.m,self.identity,self.defn,self.job,self.preview["confirmation"])

    def resume(self,instance=None):
        return w.resume(self.m,self.identity,self.defn,self.job,instance)

    def test_verified_without_storage(self):
        result=self.send()
        self.assertEqual(result["attachments"],3)
        self.assertFalse(result.get("pending"))
        self.assertEqual(self.live,1)
        self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.resume()["instance"],"synthetic")
        self.assertEqual(self.live,1)
        self.assertNotIn("archive_plan",self.preview)

    def test_second_job(self):
        second=self.tmp/"second"
        second.mkdir()
        other=w.prepare(self.m,self.identity,self.defn,second)
        self.send()
        self.assertRaises(api.Stop,w.submit_confirmed,self.m,self.identity,self.defn,second,other["confirmation"])
        self.assertEqual(self.live,1)

    def test_unknown_result(self):
        self.fault="timeout"
        self.assertRaises(api.Stop,self.send)
        self.assertRaises(api.Stop,self.send)
        self.assertRaises(api.Stop,self.resume)
        self.assertRaises(api.Stop,self.resume,"wrong")
        self.assertEqual(self.resume("synthetic")["instance"],"synthetic")
        self.assertEqual(self.live,1)

    def test_mismatched_details(self):
        self.fault="recipient"
        self.assertTrue(self.send()["pending"])
        for self.fault in ("amount","file","wrong_id"):
            self.assertTrue(self.resume()["pending"])
        self.assertEqual(self.live,1)

    def test_expiry(self):
        with patch.object(w.time,"time",return_value=w.time.time()+1900):
            self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)

    def test_history_change(self):
        self.entries.append(dict(definition_code="demo",definition_name=form.NAME,instance_code="other",instance_status="PENDING"))
        self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)

    def test_changed_identity(self):
        self.identity["open_id"]="ou_different"
        self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)

    def test_modified_approval_path(self):
        with patch.object(api,"preview",return_value=dict(preview_nodes=[dict(node_id="changed")])):
            self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)

    def test_wrong_confirmation(self):
        self.preview["confirmation"]="wrong"
        self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)

    def test_changed_after_preview(self):
        Path(self.files[2]["path"]).write_bytes(b"x")
        self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)


    def test_real_contact_empty_value(self):
        self.fault="empty_value"
        self.assertEqual(self.send()["attachments"],3)

    def test_labels_and_originals(self):
        for f,prefix,name in zip(self.files,["发票","付款记录","使用截图"],self.preview["verified_names"]):
            original=Path(f["path"])
            self.assertTrue(name.startswith(prefix+"_示例_2026-12-01_办公费_01_42.05元"))
            self.assertEqual(Path(name).suffix,original.suffix)
            self.assertEqual(self.hashes[name],digest(original.read_bytes()))
            self.assertEqual(original.stem,f["role"])
        self.assertFalse(any(x.is_dir() for x in self.job.iterdir()))

    def test_renamed_format_mismatch(self):
        Path(self.files[0]["path"]).write_bytes(b"<html>not pdf</html>")
        with self.assertRaises(ValueError):
            w.prepare(self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,3)

    def test_unknown_first_upload_never_retried(self):
        second=self.tmp/"second"
        second.mkdir()
        api.upload.side_effect=api.Stop("download mismatch")
        count=api.upload.call_count
        for i in range(2):
            self.assertRaises(api.Stop,w.prepare,self.m,self.identity,self.defn,second)
        self.assertEqual(api.upload.call_count,count+1)
        self.assertFalse(list(second.glob("*.json")))
        self.assertEqual(self.live,0)
