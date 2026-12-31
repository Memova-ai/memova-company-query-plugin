"""Check own history first, then preview and submit only after explicit confirmation."""
import argparse
import cli_path
import tempfile
import attachments
import re
import hashlib
import json
import os
import subprocess
import sys
import time
import dedup
import doctor
import permissions
import install_setup
from pathlib import Path
from decimal import Decimal, InvalidOperation
import approval_api as api
import form
import preflight
import history
import readback
from approval_api import require, Stop

from company_policy import POLICY
ORG=POLICY.get("organization")
# Receipt protocol, independent of release numbers. Older attempts remain readable.
BACKEND_PREVIEW="backend-only-v1"

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                          separators=(",",":"),allow_nan=False).encode()).hexdigest()

def validate(m,user,*,resuming=False):
    require(m["organization"]==ORG and m["employee"]==user["name"] and
            m["employee"].strip() and m["entity"].strip(),"请核对组织、本人和费用主体")
    require(m["items"] and m["category"].strip() and m["reason"].strip(),"缺少明细、类别或事由")
    lines,files,refs,primary=[],{},set(),set()
    indices={}
    tickets={}
    payment_rows=set()
    for index,item in enumerate(m["items"]):
        if item["actor"]==item["claimant"]=="self":
            item=dict(item,actor=user["open_id"],claimant=user["open_id"],
                      history=[dict(x,owner=user["open_id"]) if x["owner"]=="self" else x
                               for x in item["history"]])
        require(item["actor"]==item["claimant"]==user["open_id"],"仅限已登录本人")
        summary=preflight.inspect(item,entity=m["entity"],employer=m.get("employer"),resuming=resuming)
        if summary["stage"]=="已提交":
            raise dedup.Submitted("这笔报销已提交，"+summary["status"]+"。")
        require(summary["stage"]=="可准备草稿","查重未通过")
        content=item["content"]
        require(isinstance(content,str) and content.strip(),"缺少真实报销内容")
        if "actual_cny" in summary:
            content+=f'【替票另附，原票缺失原因为{item["missing_invoice_reason"]}。实际支出{summary["actual_cny"]}元，替票分配{summary["cover_cny"]}元，本次申请{summary["cny"]}元】'
        lines.append(dict(date=item["expense_date"],cny=summary["cny"],content=content))
        for k in item["references"]:
            ref=preflight.norm(k)
            require(ref not in refs,"批次内重复交易")
            refs.add(ref)
        for f in item["files"]:
            path=Path(f["path"])
            sha=preflight.digest(path)
            role=f["role"]
            indices.setdefault(sha,[]).append(index)
            if role=="substitute":
                ref=preflight.norm(f["invoice_ref"])
                face=preflight.money(f["face_cny"])
                original,amount,previous=tickets.get(ref,(sha,face,Decimal(0)))
                allocated=previous+preflight.substitute_amount(f)
                require(original==sha and amount==face and allocated<=face,"替票重复或累计分配超过票面")
                tickets[ref]=(sha,face,allocated)
            if role=="paid" and f.get("payment_row") is not None:
                row=f["payment_row"]
                require(type(row) is int and row>0 and (sha,row) not in payment_rows
                        and f.get("row_verified") is True,"请核对付款截图内各笔交易")
                payment_rows.add((sha,row))
            if sha in files:
                require(role==files[sha][1],"同一凭证不可跨类别使用")
                if role=="paid":
                    require(len([1 for h,_ in payment_rows if h==sha])==len(indices[sha]),
                            "同图多笔付款需核对不同交易行")
                elif role=="substitute":
                    require(len([1 for h,_,_ in tickets.values() if h==sha])==1,
                            "同一替票编号不一致")
                else:
                    require(role=="usage","批次内重复凭证")
                continue
            files[sha]=(path,role)
            if role in ("invoice","paid"):
                primary.add(sha)
    require(not set(tickets) & refs,"替票与原交易标识重复")
    key=dedup.base_key(user,primary)
    names={h:attachments.label(user["name"],m["category"],lines,indices[h],role,i,path.suffix)
           for i,(h,(path,role)) in enumerate(files.items(),1)}
    require(len(names)==len(set(names.values())),"生成的凭证名称冲突")
    return lines, files, key, names

def exclusive(path,data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as stream:
        json.dump(data,stream)
        stream.flush()
        os.fsync(stream.fileno())

def history_state(rows=None):
    if rows is None:
        rows=dedup.records()
    return digest({code:item["instance_status"] for code,item in rows.items()})

def prepare(m,user,definition,folder,*,after_permission=False):
    base,key,rows=dedup.check(m,user,folder.parent)
    lines,files,verified,names=validate(m,user)
    require(verified==base,"查重后凭证变化")
    receipt=folder/(key+".json")
    require(not receipt.exists() and not (folder/(key+".attempt")).exists(),"已有预览或尝试记录，请先查单")
    require(not (folder.parent/".feishu-reimbursement-attempts"/key).exists(),
            "同一批凭证已有提交尝试，先查单，禁止重提")
    # Reject a bad category or schema before transmitting bytes.
    api.payload(definition,user["open_id"],m["category"],m["reason"],lines,list(files))
    require(3<=len(files)<=30 and all(0<p.stat().st_size<=50*1024**2 for p,_ in files.values()),"附件数量或大小不符")
    for sha,(path,_) in files.items():
        attachments.local(path,sha)
    prior=history_state(rows)
    codes=[]
    batch=digest([cli_path.binding(),m,user["open_id"],user["tenant_key"],list(names.items()),prior])
    if after_permission:
        require(any((folder/(key+f".{i}.denied")).is_file() for i in range(len(files))),
                "没有原单明确拒绝记录，禁止批量重传")
    for i,(sha,(path,_)) in enumerate(files.items()):
        same_user(user)
        marker=folder/(key+f".{i}.upload")
        verified=folder/(key+f".{i}.verified")
        if verified.is_file() and not verified.is_symlink():
            saved=json.loads(verified.read_text())
            require(saved["batch"]==batch and saved["sha"]==sha and
                    0<=time.time()-saved["time"]<=1800,"已上传批次变化，需重新核对")
            codes.append(saved["code"])
            continue
        denial=folder/(key+f".{i}.denied")
        if marker.exists():
            require(after_permission and denial.is_file() and not denial.is_symlink()
                    and not marker.is_symlink(),"上次上传结果未核实，禁止批量重传")
            record=dict(batch=batch,sha=sha)
            require(json.loads(marker.read_text())==record==json.loads(denial.read_text()),
                    "批次或应用已变化，不可续传")
            marker=folder/(key+f".{i}.retry")
            require(not marker.exists(),"已重试，先核实权限和上传结果")
        else:
            require(not denial.exists(),"权限记录不完整，停止")
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            copy=Path(tmp)/names[sha]
            with copy.open("xb") as f:
                f.write(attachments.local(path,sha))
            exclusive(marker,dict(batch=batch,sha=sha))
            try:
                code=api.upload(copy)
            except Exception as exc:
                if isinstance(exc,api.PermissionDenied) and marker.suffix==".upload":
                    exclusive(denial,dict(batch=batch,sha=sha))
                    raise api.PermissionDenied(f"第 {i+1} 份{attachments.LABELS[files[sha][1]]}未通过，{exc}，未提交",
                                               exc.operation,exc.scope) from None
                if isinstance(exc,api.PermissionDenied):
                    raise Stop("已重试仍被拒，核对已发布版本和权限，不重复申请或上传") from None
                reason=str(exc) if isinstance(exc, Stop) else "上传或回验未完成"
                raise Stop(f"第 {i+1} 份{attachments.LABELS[files[sha][1]]}未通过，{reason}，未提交") from None
            require(preflight.digest(path)==sha==preflight.digest(copy),"上传时文件变化")
            exclusive(verified,dict(batch=batch,sha=sha,code=code,time=time.time()))
            codes.append(code)
    same_user(user)
    if history_state()!=prior:
        dedup.check(m,user,folder.parent)
        raise Stop("历史变化，重新核实后再预览")
    body=api.payload(definition,user["open_id"],m["category"],m["reason"],lines,codes)
    request=api.simulate(body,user["open_id"],key)
    nodes=api.preview(body,user["open_id"])["preview_nodes"]
    require(isinstance(nodes,list) and nodes and all(isinstance(n,dict) and n.get("node_id")
            and not n.get("is_approver_type_free") and not n.get("has_cc_type_free") for n in nodes),
            "需检查审批或抄送节点")
    require(all(preflight.digest(p)==h for h,(p,_) in files.items()),"预览前凭证已变化")
    created=time.time()
    stamp=digest([cli_path.binding(),m,request,list(names.items()),user["tenant_key"],BACKEND_PREVIEW,prior,created,digest(nodes)])
    exclusive(receipt,dict(protocol=BACKEND_PREVIEW,app=cli_path.binding(),base=base,stamp=stamp,codes=codes,created=created,nodes=digest(nodes),history=prior))
    return dict(stage="仅预览，未提交",source="preview",channel="feishu_api",substitute_details=[line for line,item in zip(lines,m["items"]) if any(f["role"]=="substitute" for f in item["files"])],nodes=len(nodes),attachments=len(files),
                cny=str(sum(Decimal(line["cny"]) for line in lines)),receipt=key,confirmation=stamp,verified_names=list(names.values()))

def build_claim(m,user,definition,folder,confirmation,resuming=False):
    lines,files,base,names=validate(m,user,resuming=resuming)
    key=base
    if resuming:
        # Resume must never allocate a fresh attempt, even after withdrawal.
        matches=[p.stem for p in folder.glob("*.attempt") if re.fullmatch(r"[a-f0-9-]{36}",p.stem)
                 and dedup.read(p.with_suffix(".json")).get("base",p.stem)==base]
        require(len(matches)==1,"未找到唯一的原提交记录，仅查单")
        key=matches[0]
    else:
        key=dedup.retry_key(folder.parent,base,user)
    path=folder/(key+".json")
    require(path.is_file() and not path.is_symlink(),"无有效预览，请先查单")
    receipt=json.loads(path.read_text())
    protocol=receipt.get("protocol","verified-files-v2")
    require(protocol==BACKEND_PREVIEW or (resuming and protocol=="verified-files-v2"),
            "旧预览仅供验单，先查原单，确认未提交后重新预览并确认")
    legacy=resuming and "app" not in receipt
    require(legacy or ("app" in receipt and receipt["app"]==cli_path.binding()),"应用已变更，原预览不可复用")
    require(len(files)==len(receipt["codes"]),"附件不符")
    body=api.payload(definition,user["open_id"],m["category"],m["reason"],lines,receipt["codes"])
    request=api.simulate(body,user["open_id"],key)
    stamp=digest(([] if legacy else [cli_path.binding()])+[m,request,list(names.items()),user["tenant_key"],protocol,
                  receipt["history"],receipt["created"],receipt["nodes"]])
    require(stamp==receipt["stamp"] and (resuming or confirmation==stamp),"预览、材料或身份已变更")
    if not resuming:
        require(not (folder/(key+".attempt")).exists(),"已尝试，仅可核单续办")
        require(0<=time.time()-receipt["created"]<=1800,"预览过期")
        require(receipt["nodes"]==digest(api.preview(body,user["open_id"])["preview_nodes"]),"审批路径变化")
    claim=dict(request_id=key,applicant=user["open_id"],definition=request["approval_code"],
               confirmation=stamp,created=receipt["created"],request=request,
               files=[dict(sha=h,name=names[h]) for h in files])
    return claim,files,receipt

def same_user(user):
    now=api.identity()
    require(all(now[k]==user[k] for k in ("open_id","tenant_key","name")),"账号已变更，停止")

def finish(claim,instance,*,source,channel):
    result=dict(source=source,channel=channel,instance=instance)
    try:
        require(readback.check_instance(claim,instance) is True,"待核单")
    except Exception:
        return dict(result,stage="已有单号，验单待核实，禁止重提",verified=False,pending=True)
    stage="已发起并核对飞书单据，审批结果以飞书为准" if source=="created" else "已核对原单，本次未重新提交"
    return dict(result,stage=stage,verified=True,
                attachments=len(claim["files"]))

def reserve(folder,key,stamp):
    # Atomic across sibling task directories. Store no originals, names or bank data.
    root=folder.parent/".feishu-reimbursement-attempts"
    root.mkdir(mode=0o700,exist_ok=True)
    require(root.resolve()==root and root.stat().st_uid==os.getuid() and
            not root.stat().st_mode & 0o077,"请核对本机任务目录")
    record=dict(timestamp=time.time(),stamp=stamp)
    try:
        exclusive(root/key,record)
        exclusive(folder/(key+".attempt"),record)
    except FileExistsError:
        raise Stop("本批凭证已有提交尝试，请先查单，禁止重提") from None

def submit_confirmed(m,user,definition,folder,confirmation):
    claim,files,receipt=build_claim(m,user,definition,folder,confirmation)
    key=claim["request_id"]
    require(m.get("test_only",False) is False,"测试预览禁止提交")
    require(not any(p.name.startswith(("测试发票","测试使用","测试付款")) for p,_ in files.values()),
            "合成测试凭证不可提交")
    same_user(user)
    if history_state()!=receipt["history"]:
        dedup.check(m,user,folder.parent)
        raise Stop("本人历史已变化，复核查重后重新预览")
    require(all(preflight.digest(p)==h for h,(p,_) in files.items()),"凭证变化，未提交")
    require(0<=time.time()-receipt["created"]<=1800,"预览过期，未提交")
    same_user(user)
    reserve(folder,key,confirmation)
    try:
        same_user(user)
        created=api.call("approval","instances","create","--as","user","--yes",data=claim["request"])
        instance=created["instance_code"]
        require(isinstance(instance,str) and re.fullmatch("[a-zA-Z0-9_-]{1,100}",instance),"缺单号")
    except Exception:
        raise Stop("未得到明确提交结果，保留尝试记录，先查本人已发起，禁止重提") from None
    try:
        exclusive(folder/(key+".instance"),dict(instance=instance,channel="feishu_api"))
    except Exception:
        return dict(stage="已发起，单号记录失败，按单号续办，禁止重提",instance=instance,pending=True,
                    source="created",channel="feishu_api",verified=False)
    return finish(claim,instance,source="created",channel="feishu_api")

def resume(m,user,definition,folder,instance=None):
    claim,_,_=build_claim(m,user,definition,folder,None,True)
    key=claim["request_id"]
    attempt=folder/(key+".attempt")
    require(attempt.is_file() and not attempt.is_symlink() and
            json.loads(attempt.read_text())["stamp"]==claim["confirmation"],"无本单尝试记录，仅可查单")
    path=folder/(key+".instance")
    same_user(user)
    # A matching history entry alone cannot establish how the claim was filed.
    channel="unknown"
    if path.exists():
        saved=dedup.read(path)
        known=saved["instance"]
        if saved.get("channel")=="feishu_api":
            channel="feishu_api"
        require(not instance or instance==known,"单号与本单不符")
        instance=known
    else:
        require(instance,"先从本人已发起记录找回单号，禁止重提")
        require(readback.check_instance(claim,instance) is True,"找回的单号未通过核验")
        exclusive(path,dict(instance=instance))
    return finish(claim,instance,source="resume",channel=channel)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["check","preview","submit-confirmed","resume"])
    parser.add_argument("--job",type=Path,required=True)
    parser.add_argument("--confirmation")
    parser.add_argument("--instance")
    parser.add_argument("--after-permission",action="store_true",
                        help="Resume an explicitly denied upload once, after access is restored")
    args=parser.parse_args()
    require(not args.after_permission or args.action=="preview","仅预览支持权限恢复")
    require(not args.instance or args.action=="resume","仅续办可指定单号")
    folder=args.job
    require(folder.is_absolute() and folder.resolve()==folder and folder.is_dir() and not folder.is_symlink() and
            folder.stat().st_uid==os.getuid() and not folder.stat().st_mode & 0o077,
            "需本人专有的私有任务目录，权限为 700")
    if args.action=="submit-confirmed":
        require(re.fullmatch("[0-9a-f]{64}",args.confirmation or ""),"需要已确认的本单预览")
        require(any(folder.glob("*.json")),"无预览，未提交")
    m=json.load(sys.stdin)
    # A direct invocation must not bypass the same first-run identity checks.
    try:
        cli_path.bind()
    except cli_path.ProfileMismatch as exc:
        raise Stop(str(exc)+"，请复核飞书配置，未切换应用") from None
    readiness=doctor.check({"check":"history","preview":"preview"}.get(args.action,"apply"))
    require(not readiness["issues"],"预检未通过 "+",".join(readiness["issues"]))
    user=api.identity()
    require(hashlib.sha256(user["tenant_key"].encode()).hexdigest()==POLICY["tenant_sha256"],"组织不符")
    if args.action=="check":
        _,_,rows=dedup.check(m,user,folder.parent)
        same_user(user)
        print(api.encode(dict(stage="未命中相同发票或付款文件，继续核对交易标识",checked=len(rows),
                              setup_checked=install_setup.prepared(user["open_id"],POLICY))))
        return
    definition=form.read()
    form.inspect(definition)
    if args.action=="preview":
        try:
            result=prepare(m,user,definition,folder,after_permission=args.after_permission)
        except api.PermissionDenied as exc:
            # Keep diagnosis in this process, bound to the original app + user.
            # The CLI adapter emits only a private action plan, never raw API text.
            try:
                plan=permissions.inspect(mode="preview",denied=exc.operation,
                                         bot_scope=exc.scope,console=True)
            except doctor.Issue as issue:
                plan=dict(action="stop",issue=str(issue))
            except (OSError,ValueError,TypeError,KeyError,AttributeError,subprocess.SubprocessError):
                plan=dict(action="stop",issue="unverified")
            exc.plan=plan
            raise
    elif args.action=="resume":
        result=resume(m,user,definition,folder,args.instance)
    else:
        result=submit_confirmed(m,user,definition,folder,args.confirmation)
    print(api.encode(result))
    if result.get("pending"): sys.exit(4)

if __name__=="__main__":
    try:
        main()
    except dedup.Submitted as e:
        print(api.encode(dict(stage="已提交",message=str(e),source="history",channel="unknown")))
    except api.PermissionDenied as e:
        if hasattr(e,"plan"):
            print(api.encode(dict(stage="权限受阻，未提交",permission_plan=e.plan)))
        sys.exit(str(e))
    except (Stop,preflight.EntityError) as e:
        sys.exit(str(e))
    except (KeyError,TypeError,ValueError,AttributeError,OSError,InvalidOperation,subprocess.SubprocessError):
        sys.exit("请求或校验未完成。检查材料、目录、登录、权限及字段。如已尝试提交，仅查单。")
