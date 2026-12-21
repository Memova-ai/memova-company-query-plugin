"""Offline one-transaction check. Input on stdin only. Never scans, submits or stores files."""
import hashlib
import json
import re
import sys
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

ROLES = {"invoice","paid","usage"}
ACTIVE = {"1","2","APPROVED","PENDING","RUNNING"}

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

def inspect(m):
    require(norm(m["actor"])==norm(m["claimant"]),"仅限本人")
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
    files = {}
    for entry in m["files"]:
        role = entry["role"]
        require(role in ROLES,"附件类别不符")
        sha = digest(entry["path"])
        require(sha not in files,"同一原件重复或跨类别使用")
        files[sha] = role
    require(set(files.values()) == ROLES,"缺少凭证类别")
    require(isinstance(m["references"],list) and isinstance(m["history"],list) and m["history_complete"] is True,"历史核对不完整")
    ids = {norm(x) for x in m["references"]}
    reused = False
    for item in m["history"]:
        require(norm(item["owner"])==norm(m["actor"]),"历史范围不符")
        require(isinstance(item["references"],list) and isinstance(item["sha256"],list), "候选标识格式异常")
        prev = {norm(x) for x in item["sha256"]}
        require(all(re.fullmatch("[0-9a-f]{64}",x) for x in prev),"历史摘要不完整")
        overlap = {files[h] for h in prev if h in files}
        reused |= "usage" in overlap
        match = bool(overlap - {"usage"} or ids & {norm(x) for x in item["references"]})
        if match and str(item["status"]).upper() in ACTIVE:
            return {"stage":"重复，停止"}
        require(not match and item["possible_match"] is False,"相似交易或旧单需核查")
    return {"stage":"可准备草稿","cny":str(total),"attachments":len(files),"usage_reused":reused}

if __name__ == "__main__":
    try:
        result=inspect(json.load(sys.stdin))
        print(json.dumps(result,ensure_ascii=False))
        sys.exit(0 if result["stage"]=="可准备草稿" else 2)
    except (ValueError,KeyError,TypeError,OSError,InvalidOperation,AttributeError):
        sys.exit("预检未过，请检查身份、材料、汇率和历史候选，勿提交。")
