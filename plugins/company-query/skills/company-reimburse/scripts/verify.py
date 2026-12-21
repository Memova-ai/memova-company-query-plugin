"""Compare two in-memory masked summaries before submission or during recovery."""
from collections import Counter
from decimal import Decimal
import json
import re
import sys
from company_policy import POLICY

def check(m):
    state=m["state"]
    if state=="unknown":
        return "先查单，禁止重提"
    if state not in ("draft","submitted"):
        return "核查状态，禁止重提"
    a,b=m["expected"],m["observed"]
    if not all(isinstance(a[k],str) and a[k].strip() and a[k]==b[k] for k in
               ("organization","entity","form","claimant","category","reason","actor_id","recipient_id")):
        return "关键信息不一致，停止"
    if a["organization"]!=POLICY.get("organization") or a["form"]!="报销申请" or a["actor_id"]!=a["recipient_id"] or not a["actor_id"].startswith("ou_"):
        return "组织、表单或收款人不符"
    def lines(data):
        result=Counter()
        if not isinstance(data,list) or not data:
            raise ValueError
        for row in data:
            from datetime import date
            day = date.fromisoformat(row["date"])
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?",row["cny"]) or Decimal(row["cny"])<=0 or not row["content"].strip():
                raise ValueError
            result[(day,row["content"],Decimal(row["cny"]))] += 1
        return result
    if lines(a["lines"])!=lines(b["lines"]):
        return "明细不一致，停止"
    files = a["files"]
    if (not isinstance(files,list) or not isinstance(b["files"],list) or len(files)<3 or
            not all(isinstance(k,str) and k.strip() for k in files) or
            len(set(files))!=len(files) or Counter(files)!=Counter(b["files"])):
        return "附件不一致，停止"
    if state=="draft":
        return "字段一致，待最终确认"
    if not b.get("instance") or str(b.get("status")).upper() not in ("1","2","APPROVED","PENDING","RUNNING"):
        return "核查单号与状态，禁止重提"
    return "仅核验或续办归档，禁止重提"

if __name__ == "__main__":
    try:
        msg=check(json.load(sys.stdin))
        print(msg)
        sys.exit(0 if msg in {"字段一致，待最终确认","仅核验或续办归档，禁止重提"} else 2)
    except (ValueError,KeyError,TypeError,AttributeError):
        sys.exit("字段不完整，停止办理并核查")
