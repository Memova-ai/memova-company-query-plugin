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
        self.ctx.enter_context(patch.object(attachments,"download",side_effect=lambda n,**kw:(n,self.hashes[n])))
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
        if args[args.index("--instance-code")+1]=="other":
            return dict(definition_code="demo",definition_name=form.NAME,user_id="ou_pilot",
                        instance_code="other",status="PENDING",form=[dict(type="attachmentV2",value=["usage.png"])])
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
        recovered = self.resume("synthetic")
        self.assertEqual(recovered["instance"],"synthetic")
        for result in (recovered, self.resume()):
            self.assertEqual((result["source"],result["channel"],result["verified"]),
                             ("resume","unknown",True))
        self.assertEqual(self.live,1)

    def test_old_conversation_receipt_never_claims_backend_creation(self):
        self.send()
        path = self.job/(self.preview["receipt"]+".instance")
        path.write_text(json.dumps(dict(instance="synthetic")))
        result = self.resume()
        self.assertEqual((result["source"],result["channel"],result["verified"]),
                         ("resume","unknown",True))
        self.assertEqual(self.live,1)

    def test_readback_failure_cannot_be_reported_as_verified(self):
        self.fault="file"
        result=self.send()
        self.assertEqual((result["source"],result["pending"],result["verified"]),
                         ("created",True,False))
        self.fault=""
        result=self.resume()
        self.assertEqual((result["source"], result["verified"]), ("resume", True))
        self.assertEqual(self.live,1)

    def test_pre_upgrade_confirmation_cannot_create_but_original_attempt_can_resume(self):
        older=self.tmp/"prior"
        older.mkdir()
        with patch.object(w,"BACKEND_PREVIEW","verified-files-v2"):
            self.preview=w.prepare(self.m,self.identity,self.defn,older)
        self.job=older
        previous=older/(self.preview["receipt"]+".json")
        raw=json.loads(previous.read_text())
        del raw["protocol"]
        previous.write_text(json.dumps(raw))
        with self.assertRaisesRegex(api.Stop,"旧预览"):
            self.send()
        self.assertEqual(self.live,0)
        # Simulate a pre-upgrade attempt with an existing instance. Only read it.
        with patch.object(w,"BACKEND_PREVIEW","verified-files-v2"):
            self.send()
        (older/(self.preview["receipt"]+".instance")).write_text(json.dumps(dict(instance="synthetic")))
        recovered=self.resume()
        self.assertEqual((recovered["channel"], recovered["verified"]),("unknown", True))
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

    def remote(self,status,code="remote",link="invoice.pdf"):
        self.entries.append(dict(definition_code="demo",definition_name=form.NAME,instance_code=code,
                                 instance_status=status,summaries=[dict(key="费用发生日期",value="2026年12月1日"),
                                                                  dict(key="报销金额",value="42.05 CNY")]))
        return dict(definition_code="demo",definition_name=form.NAME,user_id="ou_pilot",
                    instance_code=code,status=status,serial_number="1234",
                    form=json.dumps([dict(type="attachmentV2",value=[link])]))

    def test_duplicate_before_business_questions_or_upload(self):
        minimal=dict(items=[dict(files=self.files[:1],amount="42.05")])
        count=api.upload.call_count
        for status in ("PENDING","APPROVED",1,2):
            self.entries.clear()
            with patch.object(api,"call",return_value=self.remote(status)):
                with self.assertRaisesRegex(w.dedup.Submitted,"已提交.*1234"):
                    w.prepare(minimal,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,count)
        self.assertEqual(self.live,0)

    def test_usage_or_equal_amount_not_proof(self):
        with patch.object(api,"call",return_value=self.remote(2,link="usage.png")):
            base,key,_=w.dedup.check(self.m,self.identity,self.tmp)
            self.assertEqual(base,key)

    def test_withdrawn_does_not_hide_pending(self):
        self.remote(4,"old")
        with patch.object(api,"call",return_value=self.remote(1,link="paid.jpg")):
            with self.assertRaisesRegex(w.dedup.Submitted,"审批中"):
                w.dedup.check(self.m,self.identity,self.tmp)

    def test_duplicate_arrives_after_preview(self):
        old=self.fake
        row=self.remote(2)
        def call(*a,**kw):
            if a[2]=="get":return row
            return old(*a,**kw)
        with patch.object(api,"call",side_effect=call):
            with self.assertRaisesRegex(w.dedup.Submitted,"已通过"):
                self.send()
        self.assertEqual(self.live,0)

    def test_withdraw_then_retry_once_and_resume(self):
        self.send()
        key=self.preview["receipt"]
        previous={p:p.read_bytes() for p in self.job.iterdir() if p.is_file()}
        self.job=self.tmp/"next"
        self.job.mkdir(mode=0o700)
        with self.assertRaisesRegex(w.dedup.Submitted,"审批中"):
            w.prepare(self.m,self.identity,self.defn,self.job)
        with patch.object(w.dedup,"detail",return_value=dict(status="CANCELED")):
            self.preview=w.prepare(self.m,self.identity,self.defn,self.job)
            self.assertNotEqual(key,self.preview["receipt"])
            self.assertEqual(self.send()["attachments"],3)
            self.assertEqual(self.resume()["instance"],"synthetic")
            self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,2)
        self.assertTrue(all(p.read_bytes()==v for p,v in previous.items()))

    def test_unproven_result_does_not_permit_retry(self):
        self.send()
        with patch.object(w.dedup,"detail",return_value=dict(status="UNKNOWN")):
            with self.assertRaisesRegex(api.Stop,"待核实"):
                w.dedup.check(self.m,self.identity,self.tmp)
        self.identity["open_id"]="ou_someone"
        self.assertRaises(api.Stop,w.dedup.retry_key,self.tmp,self.preview["receipt"],self.identity)

    def test_reference_first_and_closed_statuses(self):
        item=self.m["items"][0]
        entry=dict(owner="self",references=item["references"],sha256=[],possible_match=True)
        for state in ("CANCELED","CANCELLED",4,"REJECTED",3):
            item["history"]=[dict(entry,status=state)]
            self.assertEqual(w.preflight.inspect(item)["stage"],"可准备草稿")
        item["history"].append(dict(entry,status="APPROVED"))
        item["files"]=[]
        item["evidence_verified"]=False
        self.assertEqual(w.preflight.inspect(item)["stage"],"已提交")
        item["history"]=[dict(entry,status="UNKNOWN")]
        self.assertRaises(ValueError,w.preflight.inspect,item)

    def test_old_linked_retry_then_new_submission_key(self):
        self.send()
        base=self.preview["receipt"]
        linked="00000000-0000-4000-8000-000000000001"
        w.reserve(self.job,linked,"old")
        w.exclusive(self.job/(linked+".json"),dict(previous=base))
        w.exclusive(self.job/(linked+".instance"),dict(instance="next"))
        with patch.object(w.dedup,"detail",side_effect=[dict(status="CANCELED"),dict(status="PENDING")]):
            self.assertRaises(w.dedup.Submitted,w.dedup.retry_key,self.tmp,base,self.identity)
        with patch.object(w.dedup,"detail",return_value=dict(status="CANCELED")):
            fresh=w.dedup.retry_key(self.tmp,base,self.identity)
            self.assertNotIn(fresh,[linked,base])
            self.assertEqual(fresh,w.dedup.retry_key(self.tmp,base,self.identity))

    def test_date_without_zero_padding_and_pagination(self):
        row=self.remote("APPROVED")
        self.m["items"][0]["amount"]="99"
        pages=[dict(instances=[],has_more=True,page_token="second"),dict(instances=self.entries,has_more=False)]
        with patch.object(w.history,"page",side_effect=pages),patch.object(api,"call",return_value=row):
            self.assertRaises(w.dedup.Submitted,w.dedup.check,self.m,self.identity,self.tmp)

    def test_partial_batch_identifies_only_matching_item(self):
        item=dict(files=self.files[:1],amount="42.05")
        other=dict(files=self.files[1:2],amount="21")
        with patch.object(api,"call",return_value=self.remote(1)):
            with self.assertRaisesRegex(w.dedup.Submitted,"第 2 笔报销已提交"):
                w.dedup.check(dict(items=[other,item]),self.identity,self.tmp)

    def alternative(self,face="120.00"):
        import base64
        buyer="测试抬头"
        pin=base64.urlsafe_b64encode(hashlib.sha256(buyer.encode()).digest())
        child_pin=base64.urlsafe_b64encode(hashlib.sha256("测试子公司".encode()).digest())
        self.ctx.enter_context(patch.object(w.preflight,"TITLE_PINS",{pin,child_pin}))
        self.m.update(entity=buyer,employer=buyer)
        self.m["items"][0].update(entity=buyer,employer=buyer)
        ticket=dict(self.files[0],role="substitute",buyer=buyer,category="办公用品",invoice_ref="issuer/test",
                    eligible_verified=True,face_cny=face)
        self.job=self.tmp/"alt"
        self.job.mkdir(mode=0o700)
        item=self.m["items"][0]
        item.update(content="云服务账户充值（预付）",amount="110.00",paid_amount="110.00",
                    exception_approved=True,missing_invoice_reason="充值未开票",files=[ticket,*self.files[1:]])
        return item,ticket

    def two_charges(self):
        item,ticket=self.alternative()
        self.m["items"]=[dict(item,amount=cost,paid_amount=cost,references=["cloud/"+str(i)],
                          files=[dict(ticket,allocated_cny=cost),
                                 dict(self.files[1],payment_row=i,row_verified=True),self.files[2]])
                         for i,cost in enumerate(("50.00","60.00"),1)]

    def test_two_charges_shared_proof(self):
        self.two_charges()
        self.preview=w.prepare(self.m,self.identity,self.defn,self.job)
        self.assertEqual(self.preview["cny"],"110.00")
        self.assertEqual(self.preview["attachments"],3)
        self.assertEqual(len(self.preview["substitute_details"]),2)
        names=self.preview["verified_names"]
        self.assertEqual(len([n for n in names if n.startswith("替票_")]),1)
        self.assertFalse("110" in names[0] or "办公费" in names[0])
        self.assertEqual(self.live,0)
        self.assertEqual(self.send()["attachments"],3)
        lines=json.loads(self.req["form"])[2]["value"]
        self.assertEqual([l[2]["value"] for l in lines],[50,60])
        for line in lines:
            self.assertIn("替票另附",line[0]["value"])
            self.assertIn("云服务账户充值",line[0]["value"])
        self.assertEqual(self.live,1)

    def test_lower_amount_and_ticket_change(self):
        item,ticket=self.alternative("85.00")
        self.preview=w.prepare(self.m,self.identity,self.defn,self.job)
        self.assertEqual(self.preview["cny"],"85.00")
        self.assertEqual(item["paid_amount"],"110.00")
        self.assertIn("实际支出110.00元",self.preview["substitute_details"][0]["content"])
        ticket["face_cny"]="100.00"
        self.assertRaises(api.Stop,self.send)
        self.assertEqual(self.live,0)

    def test_two_distinct_tickets(self):
        item,ticket=self.alternative("80")
        other=self.tmp/"other.pdf"
        other.write_bytes(b"%PDF-1.5 other %%EOF")
        item["files"].append(dict(ticket,invoice_ref="issuer/other",path=str(other),face_cny="45"))
        result=w.prepare(self.m,self.identity,self.defn,self.job)
        self.assertEqual(result["cny"],"110.00")
        self.assertEqual(result["attachments"],4)
        self.assertIn("分配125.00元",result["substitute_details"][0]["content"])

    def test_no_upload_if_unverified(self):
        item,ticket=self.alternative()
        count=api.upload.call_count
        for target,key,value in [(item,"exception_approved",False),(item,"missing_invoice_reason",""),
                                 (ticket,"eligible_verified",False),(ticket,"buyer","错误抬头"),
                                 (ticket,"category","餐费"),(ticket,"category","超市购物"),
                                 (ticket,"category","住宿费"),(ticket,"category","生活用品"),
                                 (ticket,"face_cny","0"),(ticket,"invoice_ref"," ")]:
            with patch.dict(target,{key:value}):
                self.assertRaises(ValueError,w.prepare,self.m,self.identity,self.defn,self.job)
        for role in ("usage","paid"):
            with patch.dict(item,files=[f for f in item["files"] if f["role"]!=role]):
                self.assertRaises((api.Stop,ValueError),w.prepare,self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,count)

    def test_batch_repeat_payment_or_excess_allocation(self):
        self.two_charges()
        ticket,payment,_=self.m["items"][1]["files"]
        for target,key,value in [(ticket,"allocated_cny","75"),(payment,"payment_row",1),
                                 (payment,"row_verified",False),(ticket,"invoice_ref","issuer/changed")]:
            with patch.dict(target,{key:value}):
                self.assertRaises(api.Stop,w.prepare,self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,3)

    def test_active_ticket_is_not_duplicate_payment(self):
        item,ticket=self.alternative()
        with patch.object(api,"call",return_value=self.remote(2)):
            with self.assertRaisesRegex(api.Stop,"替票已用于"):
                w.prepare(self.m,self.identity,self.defn,self.job)
        item["history"]=[dict(owner="self",references=[ticket["invoice_ref"]],sha256=[],status=1,possible_match=False)]
        self.assertRaisesRegex(ValueError,"替票",w.preflight.inspect,item)
        item["history"][0]["status"]="CANCELED"
        self.assertEqual(w.preflight.inspect(item)["cny"],"110.00")

    def test_actual_duplicate_first_even_without_approval(self):
        item,ticket=self.alternative()
        item["exception_approved"]=False
        with patch.object(api,"call",return_value=self.remote(1,link="paid.jpg")):
            self.assertRaises(w.dedup.Submitted,w.prepare,self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,3)

    def test_shared_attachment_match_does_not_identify_last_row(self):
        self.two_charges()
        with patch.object(api,"call",return_value=self.remote(2,link="paid.jpg")):
            with self.assertRaisesRegex(api.Stop,"逐笔核实"):
                w.prepare(self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,3)

    def test_subsidiary_two_receipts_and_two_charges(self):
        self.two_charges()
        self.m.update(entity="测试子公司",employer="测试子公司")
        for item in self.m["items"]:
            item.update(entity="测试子公司",employer="测试子公司")
            item["files"][0].update(buyer="测试 子公司",face_cny="66.60")
        other=self.tmp/"other.pdf"
        other.write_bytes(b"%PDF-1.5 example2 %%EOF")
        self.m["items"][1]["files"][0]["allocated_cny"]="10"
        self.m["items"][1]["files"].append(dict(self.m["items"][1]["files"][0],
                  invoice_ref="issuer/second",path=str(other),face_cny="59",allocated_cny="50"))
        self.preview=w.prepare(self.m,self.identity,self.defn,self.job)
        self.assertEqual(self.preview["cny"],"110.00")
        self.assertEqual(self.preview["attachments"],4)
        self.assertEqual(self.live,0)
        self.assertEqual(self.send()["attachments"],4)
        self.assertEqual(self.live,1)

    def test_both_approved_but_cross_entity_blocked(self):
        item,ticket=self.alternative()
        for obj,key,value in [(self.m,"entity","测试子公司"),(self.m,"employer","测试子公司"),
                              (item,"entity","测试子公司"),(ticket,"buyer","测试子公司"),
                              (ticket,"buyer","测试子"),(self.m,"employer","")]:
            with patch.dict(obj,{key:value}):
                self.assertRaises(w.preflight.EntityError,w.prepare,self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,3)

    def test_second_ticket_checked_and_unknown_entity_rejected(self):
        item,ticket=self.alternative()
        other=self.tmp/"other.pdf"
        other.write_bytes(b"%PDF-1.5 example2 %%EOF")
        item["files"].append(dict(ticket,buyer="测试子公司",invoice_ref="issuer/second",path=str(other)))
        self.assertRaisesRegex(w.preflight.EntityError,"第 2 张",w.preflight.inspect,item)
        for target in (item,self.m):
            target.update(entity="第三方",employer="第三方")
        for f in item["files"]:
            if f["role"]=="substitute":f.update(buyer="第三方")
        self.assertRaisesRegex(w.preflight.EntityError,"支持范围",w.prepare,self.m,self.identity,self.defn,self.job)
        self.assertEqual(api.upload.call_count,3)

    def test_recheck_employer_before_submission(self):
        self.alternative()
        self.preview=w.prepare(self.m,self.identity,self.defn,self.job)
        self.m["employer"]="测试子公司"
        self.assertRaises(w.preflight.EntityError,self.send)
        self.assertEqual(self.live,0)
