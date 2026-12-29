"""Offline one-transaction check. Input on stdin only. Never scans, submits or stores files."""
import base64
import hashlib
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

ROLES = {"invoice","substitute","paid","usage"}
# Exact legal names stay out of the public package.
TITLE_PINS = frozenset({
    b'IKKm_UIZDj8XOZL3BgCVPgGQd3Z3V0-fAt4gFHW4xYg=',
    b'TiJEuxXPN8JFmMvsvgrlweL2WUo464uOToC2c2cRdCk=',
})

class EntityError(ValueError):
    pass

def legal_name(value):
    if not isinstance(value,str) or not value.strip():
        raise EntityError("请核实替票购买方、本人所属公司及本笔费用承担公司的全称")
    return "".join(value.split())

def verify_entity(files,entity,employer):
    company=legal_name(entity)
    if legal_name(employer)!=company:
        raise EntityError("员工所属公司和费用承担公司不一致，请先核实跨主体处理依据")
    if base64.urlsafe_b64encode(hashlib.sha256(company.encode()).digest()) not in TITLE_PINS:
        raise EntityError("费用主体未列入支持范围，请核对公司全称")
    for number,entry in enumerate(files,1):
        if legal_name(entry.get("buyer"))!=company:
            raise EntityError(f"第 {number} 张替票抬头与费用承担公司不一致，请核实该票")

def substitute_amount(entry):
    require(entry.get("eligible_verified") is True and entry.get("category","").strip()
            and not re.search(r"餐饮|餐费|食品|超市|生活用品|住宿|酒店|个人消费",entry["category"]),
            "核对替票类别和经营用途")
    norm(entry.get("invoice_ref"))
    require("face_cny" in entry,"缺少替票金额")
    face=money(entry["face_cny"])
    allocation=money(entry.get("allocated_cny",entry["face_cny"]))
    require(face==face.quantize(Decimal(".01")) and allocation==allocation.quantize(Decimal(".01"))
            and allocation<=face,"替票金额或分配不符")
    return allocation

ACTIVE = {"审批中","已通过"}
CLOSED = {"已撤回","已拒绝"}

def state(value):
    token=str(value).strip().upper()
    if token in {"1","PENDING","RUNNING","审批中","待审核"}: return "审批中"
    if token in {"2","APPROVED","已通过","已审核通过"}: return "已通过"
    if token in {"4","CANCELED","CANCELLED","WITHDRAWN","已撤回","撤回"}: return "已撤回"
    if token in {"3","REJECTED","已拒绝","已驳回"}: return "已拒绝"
    return None

def require(ok, message):
    if not ok:
        raise ValueError(message)

def digest(value):
    p = Path(value)
    require(p.is_absolute() and ".." not in p.parts and not any(x.is_symlink() for x in [p,*p.parents])
            and p.is_file() and p.suffix.lower() in {".png",".jpg",".jpeg",".pdf",".heic"}, "请使用明确的原件路径")
    h = hashlib.sha256()
    with p.open("rb") as data:
        while chunk := data.read(1024*1024):
            h.update(chunk)
    require(p.stat().st_size > 0,"空文件")
    return h.hexdigest()

def money(v):
    require(isinstance(v,str) and re.fullmatch(r"\d{1,12}(?:\.\d{1,10})?",v) and Decimal(v)>0,"金额或汇率无效")
    return Decimal(v)

def norm(v):
    require(isinstance(v,str) and v.strip(),"标识为空")
    return v.strip().casefold()

def inspect(m,*,entity=None,employer=None,resuming=False):
    require(norm(m["actor"])==norm(m["claimant"]),"仅限本人")
    files = {}
    for entry in m.get("files",[]):
        role = entry["role"]
        require(role in ROLES,"附件类别不符")
        sha = digest(entry["path"])
        require(sha not in files,"同一原件重复或跨类别使用")
        files[sha] = role
    ids = {norm(x) for x in m.get("references",[])}
    substitutes=[f for f in m.get("files",[]) if f["role"]=="substitute"]
    invoice_ids={norm(f.get("invoice_ref")) for f in substitutes if f.get("invoice_ref")}
    conflict=False
    reused = False
    unresolved=False
    for item in m.get("history",[]):
        require(norm(item["owner"])==norm(m["actor"]),"历史范围不符")
        status=state(item["status"])
        if status in CLOSED:
            continue
        require(isinstance(item["references"],list) and isinstance(item["sha256"],list), "候选标识格式异常")
        prev = {norm(x) for x in item["sha256"]}
        require(all(re.fullmatch("[0-9a-f]{64}",x) for x in prev),"历史摘要不完整")
        overlap = {files[h] for h in prev if h in files}
        reused |= "usage" in overlap
        old_ids={norm(x) for x in item["references"]}
        conflict |= bool("substitute" in overlap or invoice_ids & old_ids)
        match = bool(overlap & {"invoice","paid"} or ids & old_ids)
        if match and status in ACTIVE:
            return {"stage":"已提交","status":status}
        unresolved |= match or item["possible_match"] is not False
    require(not conflict,"替票已在其他审批中使用或状态待核实，请先核对票据")
    require(not unresolved,"相似交易或旧单需核查")
    expected={"paid","usage","substitute" if substitutes else "invoice"}
    require(set(files.values())==expected,"每笔需付款、使用证明及原票或替票，请分开核对")
    if substitutes:
        # A legacy read-only resume rechecks its original confirmation hash, never creates.
        if not resuming:
            company=entity if entity is not None else m.get("entity")
            affiliation=employer if employer is not None else m.get("employer")
            verify_entity(substitutes,company,affiliation)
            for key,value in (("entity",company),("employer",affiliation)):
                if key in m and legal_name(m[key])!=legal_name(value):
                    raise EntityError("明细与整单主体不一致，请按实际承担公司分别办理")
        require(m.get("exception_approved") is True and m.get("missing_invoice_reason","").strip(),
                "需核实原票缺失原因和例外批准")
        require(len(invoice_ids)==len(substitutes) and not ids & invoice_ids,"替票编号缺失或重复")
    require(isinstance(m["references"],list) and isinstance(m["history"],list) and m["history_complete"] is True,"历史核对不完整")
    require(m["evidence_verified"] is True,"材料未核实")
    paid = date.fromisoformat(m["paid_date"])
    date.fromisoformat(m["expense_date"])
    require(money(m["amount"])==money(m["paid_amount"]),"原币金额不一致")
    if m["currency"] == "CNY":
        rate = Decimal(1)
        require(money(m["amount"]) == money(m["amount"]).quantize(Decimal(".01")), "人民币金额精度不符")
    else:
        require(re.fullmatch("[A-Z]{3}",m["currency"]) and m.get("rate_verified") is True
                and date.fromisoformat(m["rate_date"])<=paid and m.get("rate_source"), "核对币种与官方汇率")
        rate = money(m["cny_per_unit"])
    total = (money(m["amount"])*rate).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    require(total>0,"人民币金额无效")
    result=dict(stage="可准备草稿",cny=str(total),attachments=len(files),usage_reused=reused)
    if substitutes:
        cover=sum(substitute_amount(f) for f in substitutes)
        result.update(actual_cny=str(total),cover_cny=f"{cover:.2f}",cny=f"{min(total,cover):.2f}")
    return result

if __name__ == "__main__":
    try:
        result=inspect(json.load(sys.stdin))
        print(json.dumps(result,ensure_ascii=False))
        sys.exit(0 if result["stage"]=="可准备草稿" else 2)
    except EntityError as e:
        sys.exit(str(e))
    except (ValueError,KeyError,TypeError,OSError,InvalidOperation,AttributeError):
        sys.exit("预检未过，请检查身份、材料、汇率和历史候选，勿提交。")
