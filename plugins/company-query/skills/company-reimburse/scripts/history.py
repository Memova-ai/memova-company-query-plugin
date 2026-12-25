"""Shortlist own approvals in memory without printing invoice, account or author information."""
import json
import re
import subprocess
import cli_path
import sys
import unicodedata
from decimal import Decimal
from datetime import date
from form import CODE, NAME

def page(token):
    if not CODE: raise ValueError("公司配置未就绪")
    cmd=[cli_path.executable(),"approval","instances","initiated","--as","user","--definition-code",CODE,
         "--page-size","50","--json"]
    if token:
        cmd.extend(["--page-token",token])
    r=subprocess.run(cmd, capture_output=True, timeout=30, check=True)
    return json.loads(r.stdout)["data"]

def shortlist(request,load=page):
    amount=request["cny"]
    if not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?",amount) or Decimal(amount)<=0:
        raise ValueError
    day=date.fromisoformat(request["date"])
    terms=request["terms"]
    if not isinstance(terms,list) or not terms or not all(isinstance(t,str) and t.strip() for t in terms):
        raise ValueError
    def normalized(s):
        return re.sub(r"\s+","",unicodedata.normalize("NFKC",s)).casefold()
    seen=set()
    ids=set()
    hits=[]
    token=None
    while True:
        data=load(token)
        if not isinstance(data["instances"],list) or type(data["has_more"]) is not bool:
            raise ValueError
        for item in data["instances"]:
            if item["definition_code"]!=CODE or item["definition_name"]!=NAME:
                raise ValueError
            code=item["instance_code"]
            if not isinstance(code,str) or not code.strip():
                raise ValueError
            if code in ids:
                continue
            ids.add(code)
            relevant={"报销事由","报销内容","费用发生日期","报销金额","附件（相关发票必须上传）"}
            fields=[x for x in (item.get("summaries") or []) if x.get("key") in relevant]
            text=normalized(" ".join(str(x.get("value") or "") for x in fields))
            amounts=" ".join(str(x["value"]) for x in fields if x["key"]=="报销金额").replace(",","")
            nums=re.findall(r"\d+(?:\.\d+)?",amounts)
            same_amount=any(Decimal(v)==Decimal(amount) for v in nums)
            same_date=day.strftime("%Y%m%d") in re.sub(r"\D","",text)
            same_term=any(normalized(t) in text for t in terms)
            sparse=not nums or len(nums)>1 or len(fields)<4 or "..." in text or "…" in text
            if same_amount or same_date or same_term or sparse:
                hits.append({"instance":code, "status":item.get("instance_status"),"incomplete_summary":sparse})
        if not data["has_more"]:
            break
        token=data["page_token"]
        if not isinstance(token,str) or not token.strip() or token in seen:
            raise ValueError
        seen.add(token)
    return {"initiated_count":len(ids),"candidates":hits,"detail_review_required":True}

if __name__=="__main__":
    try:
        print(json.dumps(shortlist(json.load(sys.stdin)),ensure_ascii=False))
    except (OSError,KeyError,ValueError,TypeError,AttributeError,subprocess.SubprocessError):
        sys.exit("本人审批摘要或分页无法核实，请勿视为查重通过。")
