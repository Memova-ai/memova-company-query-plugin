"""Read-only duplicate check and deterministic retry after a verified withdrawal."""
import hashlib
import json
import re
import uuid
from decimal import Decimal
from datetime import date

import approval_api as api
from approval_api import require
import attachments
import form
import history
import preflight


class Submitted(api.Stop):
    """End the workflow without requesting more material or confirmation."""


def decision(status, serial, subject="这笔报销"):
    state=preflight.state(status)
    if state in preflight.ACTIVE:
        raise Submitted(f"{subject}已提交，{state}（单号 {serial}）。")
    require(state in preflight.CLOSED,"原单状态待核实，暂停办理")


def records():
    token=None
    seen=set()
    rows={}
    while True:
        data=history.page(token)
        require(isinstance(data["instances"],list) and type(data["has_more"]) is bool,"历史未核实")
        for row in data["instances"]:
            code=row["instance_code"]
            require(row["definition_code"]==form.CODE and row["definition_name"]==form.NAME
                    and code and code not in rows,"历史分页不稳定")
            rows[code]=row
        if not data["has_more"]:
            return rows
        token=data["page_token"]
        require(token and token not in seen,"历史分页异常")
        seen.add(token)


def detail(code,user):
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,100}",code),"单号有误")
    data=api.call("approval","instances","get","--as","user","--instance-code",code,
                  "--user-id-type","open_id")
    require(data["instance_code"]==code and data["definition_code"]==form.CODE
            and data["definition_name"]==form.NAME and data["user_id"]==user["open_id"],
            "原单身份或表单不符，暂停办理")
    return data


def base_key(user,primary):
    raw=api.encode([user["tenant_key"],user["open_id"],form.CODE,sorted(primary)])
    return str(uuid.uuid5(uuid.NAMESPACE_URL,hashlib.sha256(raw.encode()).hexdigest()))


def read(path):
    require(path.is_file() and path.resolve()==path,"原提交结果待核实，仅查单")
    return json.loads(path.read_text())


def retry_key(parent,base,user):
    # Retain every attempt. Each cancelled instance permits exactly one next key.
    root=parent/".feishu-reimbursement-attempts"
    key=base
    seen=set()
    while (root/key).exists():
        require(key not in seen,"原单关联异常")
        seen.add(key)
        matches=list(parent.glob("*/"+key+".attempt"))
        require(len(matches)==1 and read(matches[0])==read(root/key),"原提交结果待核实，仅查单")
        marker=matches[0]
        code=read(marker.with_suffix(".instance"))["instance"]
        data=detail(code,user)
        decision(data["status"],data.get("serial_number") or code)
        # Earlier releases could record a linked retry in the original job.
        linked=[p.stem for p in marker.parent.glob("*.attempt")
                if p!=marker and re.fullmatch(r"[0-9a-f-]{36}",p.stem)
                and read(p.with_suffix(".json")).get("previous")==key]
        require(len(linked)<=1 and all((root/k).is_file() for k in linked),"原单关联待核实")
        key=linked[0] if linked else str(uuid.uuid5(uuid.NAMESPACE_URL,"retry:"+key+":"+code))
    return key


def candidate(row,items):
    days=set()
    amounts=set()
    for field in row.get("summaries") or []:
        value=str(field.get("value") or "").replace(",","")
        if "…" in value or "..." in value:
            return True
        if field.get("key")=="报销金额":
            amounts.update(Decimal(x) for x in re.findall(r"\d+(?:\.\d+)?",value))
        if field.get("key")=="费用发生日期":
            for y,m,d in re.findall(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})",value):
                days.add(date(int(y),int(m),int(d)).isoformat())
    if not days or not amounts:
        return True
    for item in items:
        day=item.get("expense_date")
        amount=item.get("amount") if item.get("currency","CNY")=="CNY" else item.get("cny")
        if day in days or (amount and Decimal(amount) in amounts):
            return True
        if not (day or amount):
            return True
    return False


def check(m,user,parent):
    items=m["items"]
    primary={}
    for i,item in enumerate(items,1):
        for f in item.get("files",[]):
            if f["role"] in ("invoice","paid"):
                primary.setdefault(preflight.digest(f["path"]),[]).append(i)
    require(primary,"需有发票或付款凭证才能按附件查重")
    substitutes={preflight.digest(f["path"]) for item in items for f in item.get("files",[])
                 if f["role"]=="substitute"}
    clues=items+[dict(expense_date=f.get("invoice_date"),amount=f.get("face_cny"))
                 for item in items for f in item.get("files",[])
                 if f["role"]=="substitute" and (f.get("invoice_date") or f.get("face_cny"))]
    shared_match=False
    conflict=False
    base=base_key(user,primary)
    key=retry_key(parent,base,user)
    rows=records()
    # Dates and amounts only narrow the search. Never decide on them or usage alone.
    for code,row in rows.items():
        if preflight.state(row["instance_status"]) in preflight.CLOSED or not candidate(row,clues):
            continue
        data=detail(code,user)
        if preflight.state(data["status"]) in preflight.CLOSED:
            continue
        fields=data["form"]
        if isinstance(fields,str):
            fields=json.loads(fields)
        links=[v for field in fields if field["type"]=="attachmentV2" for v in field["value"]]
        require(links,"相似审批缺少可核对的附件，请先核对原单")
        for entry in links:
            link=entry["url"] if isinstance(entry,dict) else entry
            sha=attachments.download(link,history_only=True)[1]
            conflict |= sha in substitutes
            index=primary.get(sha)
            if index:
                if len(index)>1:
                    shared_match=True
                    continue
                subject=f"第 {index[0]} 笔报销" if len(items)>1 else "这笔报销"
                decision(data["status"],data.get("serial_number") or code,subject)
    require(not shared_match,"共用付款记录与历史附件相同，先逐笔核实原交易")
    require(not conflict,"这张替票已用于其他审批或状态待核实，暂停使用该票")
    return base,key,rows
