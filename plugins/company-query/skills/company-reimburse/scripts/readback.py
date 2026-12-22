"""Strictly compare a live approval against the exact confirmed payload."""
from datetime import datetime
from decimal import Decimal
import hashlib
import json
import re
import ssl
import http.client
from urllib.parse import urlsplit

from approval_api import require, call
import form

def attachment_hash(link):
    url=urlsplit(link)
    require(url.scheme=="https" and url.netloc=="internal-api-drive-stream.feishu.cn"
            and url.path.startswith("/") and not url.fragment,"附件地址待核实")
    conn=http.client.HTTPSConnection(url.hostname,timeout=40,context=ssl.create_default_context())
    try:
        conn.request("GET",url.path+("?"+url.query if url.query else ""))
        resp=conn.getresponse()
        require(resp.status==200,"附件无法直接核实")
        h=hashlib.sha256()
        n=0
        while chunk:=resp.read(256*1024):
            n+=len(chunk)
            require(n<=50*1024*1024,"附件超过限制")
            h.update(chunk)
        require(n>0,"空附件")
        return h.hexdigest()
    finally:
        conn.close()

def check_instance(claim,code):
    require(isinstance(code,str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,100}",code),"单号有误")
    data=call("approval","instances","get","--as","user","--instance-code",code,
              "--user-id-type","open_id")
    msg="审批详情与本单不一致或资料不足"
    uid=claim["applicant"]
    require(data["instance_code"]==code and data["definition_code"]==claim["definition"]==form.CODE
            and data["definition_name"]==form.NAME and data["user_id"]==uid
            and data.get("reverted") is False and str(data["status"]).upper() in
            {"1","2","PENDING","RUNNING","APPROVED"} and
            int(data["start_time"])>=1000*(claim["created"]-60),msg)
    def decoded(value):
        return json.loads(value) if isinstance(value,str) else value
    def compare(expected,actual,top):
        require(isinstance(expected,list) and isinstance(actual,list) and
                len(actual)==len(expected)==(5 if top else 3),msg)
        byid={x["id"]:x for x in actual}
        require(len(byid)==len(expected) and {x["id"] for x in expected}==set(byid),msg)
        kinds=set()
        for field in expected:
            row=byid[field["id"]]
            kind=field["type"]
            kinds.add(kind)
            require(row["type"]==kind,msg)
            v=row["value"]
            target=field.get("value")
            if kind=="contact":
                ids=row.get("open_ids") or ([x.get("open_id") if isinstance(x,dict) else x for x in v] if isinstance(v,list) else [])
                if isinstance(v,list):
                    observed=[x.get("open_id") if isinstance(x,dict) else x for x in v]
                    require(len(v)==1 and all(not isinstance(a,str) or not a.startswith("ou_") or a==uid for a in observed),msg)
                require(ids==field["open_ids"]==[uid],msg)
            elif kind=="attachmentV2":
                require(isinstance(v,list) and len(v)==len(target)==len(claim["files"]),msg)
                hashes=[]
                for item in v:
                    link=item["url"] if isinstance(item,dict) else item
                    hashes.append(attachment_hash(link))
                require(sorted(hashes)==sorted(f["sha"] for f in claim["files"]),msg)
            elif kind=="fieldList":
                require(isinstance(v,list) and len(v)==len(target)>0,msg)
                for old,new in zip(target,v):
                    compare(old,new,False)
            elif kind=="radioV2":
                require((row.get("option") or {}).get("key",v)==target,msg)
            elif kind=="date":
                require(datetime.fromisoformat(v.replace("Z","+00:00")).date()==datetime.fromisoformat(target).date(),msg)
            elif kind=="amount":
                require(Decimal(str(v))==Decimal(str(target)) and row.get("currency","CNY")=="CNY",msg)
            else:
                require(kind in ("textarea","input") and v==target,msg)
        require(kinds==set((form.FIELDS if top else form.DETAIL).values()),msg)
    compare(decoded(claim["request"]["form"]),decoded(data["form"]),True)
    return True
