"""Two separate invocations: server preview, then an explicitly confirmed user action."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from decimal import Decimal, InvalidOperation
import approval_api as api
import form
import preflight
import finance_archive
from approval_api import require, Stop

from company_policy import POLICY
ORG=POLICY.get("organization")

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,
                          separators=(",",":"),allow_nan=False).encode()).hexdigest()

def validate(m,user):
    require(m["organization"]==ORG and m["employee"]==user["name"] and
            m["employee"].strip() and m["entity"].strip(),"请核对组织、本人和费用主体")
    require(m["items"] and m["category"].strip() and m["reason"].strip(),"缺少明细、类别或事由")
    lines,files,refs,primary=[],{},set(),set()
    for item in m["items"]:
        if item["actor"]==item["claimant"]=="self":
            item=dict(item,actor=user["open_id"],claimant=user["open_id"],
                      history=[dict(x,owner=user["open_id"]) if x["owner"]=="self" else x
                               for x in item["history"]])
        require(item["actor"]==item["claimant"]==user["open_id"],"仅限已登录本人")
        summary=preflight.inspect(item)
        require(summary["stage"]=="可准备草稿","查重未通过")
        lines.append(dict(date=item["expense_date"],cny=summary["cny"],content=item["content"]))
        for k in item["references"]:
            ref=preflight.norm(k)
            require(ref not in refs,"批次内重复交易")
            refs.add(ref)
        for f in item["files"]:
            path=Path(f["path"])
            sha=preflight.digest(path)
            role=f["role"]
            if sha in files:
                require(role==files[sha][1]=="usage","批次内重复凭证")
                continue
            require(path.name.casefold() not in {v[0].name.casefold() for v in files.values()},"附件重名")
            files[sha]=(path,role)
            if role!="usage":
                primary.add(sha)
    key=str(uuid.uuid5(uuid.NAMESPACE_URL,digest([user["tenant_key"],user["open_id"],form.CODE,sorted(primary)])))
    return lines, files, key

def exclusive(path,data):
    with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as stream:
        json.dump(data,stream)
        stream.flush()
        os.fsync(stream.fileno())

def prepare(m,user,definition,folder):
    lines,files,key=validate(m,user)
    receipt=folder/(key+".json")
    require(not receipt.exists() and not (folder/(key+".attempt")).exists(),"已有预览或尝试记录，请先查单")
    # Reject a bad category or schema before transmitting bytes.
    api.payload(definition,user["open_id"],m["category"],m["reason"],lines,list(files))
    codes=[]
    for sha,(path,role) in files.items():
        require(preflight.digest(path)==sha,"上传前原件已变更")
        codes.append(api.upload(path))
        require(preflight.digest(path)==sha,"上传时原件已变更")
    body=api.payload(definition,user["open_id"],m["category"],m["reason"],lines,codes)
    request=api.simulate(body,user["open_id"],key)
    nodes=api.preview(body,user["open_id"])["preview_nodes"]
    require(isinstance(nodes,list) and nodes and all(isinstance(n,dict) and n.get("node_id")
            and not n.get("is_approver_type_free") and not n.get("has_cc_type_free") for n in nodes),
            "需检查审批或抄送节点")
    stamp=digest([m,request,list(files),user["tenant_key"]])
    exclusive(receipt,dict(stamp=stamp,codes=codes,created=time.time(),nodes=digest(nodes)))
    return dict(stage="仅预览，未提交",nodes=len(nodes),attachments=len(files),
                cny=str(sum(Decimal(line["cny"]) for line in lines)),receipt=key,confirmation=stamp)

def submit_confirmed(m,user,definition,folder,confirmation):
    lines,files,key=validate(m,user)
    path=folder/(key+".json")
    require(confirmation and path.is_file() and not path.is_symlink() and
            not (folder/(key+".attempt")).exists(),"无有效预览或已经尝试，请查单")
    receipt=json.loads(path.read_text())
    require(0<=time.time()-receipt["created"]<=1800 and len(files)==len(receipt["codes"]),"预览过期或附件不符")
    body=api.payload(definition,user["open_id"],m["category"],m["reason"],lines,receipt["codes"])
    request=api.simulate(body,user["open_id"],key)
    require(confirmation==receipt["stamp"]==digest([m,request,list(files),user["tenant_key"]]),
            "表单、本人、材料或预览指纹已变化，停止提交")
    current=api.preview(body,user["open_id"])["preview_nodes"]
    require(receipt["nodes"]==digest(current),"审批路径已变化，请重新预览")
    current_user=api.identity()
    require(current_user["open_id"]==user["open_id"] and current_user["tenant_key"]==user["tenant_key"],"身份发生变化")
    finance_archive.require_stage(tenant=user["tenant_key"],applicant=user["open_id"],
        definition=form.CODE,request_id=key,confirmation=confirmation,hashes=tuple(sorted(files)))
    exclusive(folder/(key+".attempt"),dict(timestamp=time.time()))
    try:
        created=api.call("approval","instances","create","--as","user","--yes",data=request)
        instance=created["instance_code"]
        require(isinstance(instance,str) and instance.strip(),"缺单号")
    except Exception:
        raise Stop("未得到明确提交结果，保留尝试记录，先查本人已发起，禁止重提") from None
    return dict(stage="已发起，待独立验单",instance=instance)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=["preview","submit-confirmed"])
    parser.add_argument("--job",type=Path,required=True)
    parser.add_argument("--confirmation")
    args=parser.parse_args()
    folder=args.job
    require(folder.is_absolute() and folder.is_dir() and not folder.is_symlink() and
            folder.stat().st_uid==os.getuid() and not folder.stat().st_mode & 0o077,
            "需本人专有的私有任务目录，权限为 700")
    if args.action=="submit-confirmed" and not finance_archive.capabilities()["can_submit"]:
        raise Stop("财务归档服务尚未接通，本次未提交。无需更换 SharePoint 账号。")
    m=json.load(sys.stdin)
    # A direct invocation must not bypass the same first-run identity checks.
    import doctor
    readiness=doctor.check("preview" if args.action=="preview" else "apply")
    require(not readiness["issues"],"预检未通过 "+",".join(readiness["issues"]))
    definition=form.read()
    form.inspect(definition)
    user=api.identity()
    require(hashlib.sha256(user["tenant_key"].encode()).hexdigest()==POLICY["tenant_sha256"],"组织不符")
    if args.action=="preview":
        result=prepare(m,user,definition,folder)
    else:
        result=submit_confirmed(m,user,definition,folder,args.confirmation)
    print(api.encode(result))

if __name__=="__main__":
    try:
        main()
    except Stop as e:
        sys.exit(str(e))
    except (KeyError,TypeError,ValueError,AttributeError,OSError,InvalidOperation,subprocess.SubprocessError):
        sys.exit("请求或校验未完成。检查材料、目录、登录、权限及字段。如已尝试提交，仅查单。")
