"""Background-only Feishu approval preparation. No live create/submit operation here."""
import json
import re
import subprocess
import cli_path
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
import form
import attachments
import hashlib
from permissions import BOT_SCOPES

class Stop(Exception):
    pass

class PermissionDenied(Stop):
    """Only raised for an explicit denial, never for a transport failure."""
    def __init__(self,message,operation,scope):
        super().__init__(message)
        self.operation=operation
        self.scope=scope


def require(condition,message):
    if not condition:
        raise Stop(message)

def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),allow_nan=False)

def scope_hint(out, operation):
    """Use exact API scope names. Never select broad approval rights or follow links."""
    error=out.get("error") or {}
    if not isinstance(error,dict):
        error={}
    violations=error.get("permission_violations") or out.get("permission_violations")
    if isinstance(violations,list) and violations:
        scopes={v["subject"] for v in violations if isinstance(v,dict)
                and isinstance(v.get("subject"),str)
                and v.get("type","action_scope_required")=="action_scope_required"}
    else:
        # Some CLI versions expose only a text message. Ignore hints, URLs and logs.
        messages=[d.get(k) for d in (out,error) for k in ("message","msg")]
        scopes={name for msg in messages if isinstance(msg,str)
                for name in re.findall(r"(?<![a-zA-Z0-9_:./?=&-])approval:[a-z_.:]+(?![a-zA-Z0-9_:./?=&-])",msg)}
    return next((" "+x for x in BOT_SCOPES[operation] if x in scopes),"")


def backend_route(args, dry):
    """Restrict this adapter to the exact CLI operations used by this skill."""
    if args[:3] == ("approval", "instances", "create"):
        return args[3:] == (("--as", "user") if dry else ("--as", "user", "--yes"))
    if args[:5] == ("api", "POST", "/open-apis/approval/v4/files/upload", "--as", "bot"):
        return (len(args) == 7 and args[5] == "--file"
                and re.fullmatch(r"file=\./[^/\\\x00-\x1f]+", args[6]) is not None)
    if dry:
        return False
    if args in (
        ("api", "GET", "/open-apis/authen/v1/user_info", "--as", "user"),
        ("api", "POST", "/open-apis/approval/v4/instances/preview", "--as", "bot",
         "--params", encode({"user_id_type":"open_id"})),
        ("approval", "approvals", "search", "--as", "user"),
    ):
        return True
    if (len(args) == 7 and args[:6] == ("approval", "approvals", "get", "--as", "user", "--approval-code")
            or len(args) == 9 and args[:6] == ("approval", "instances", "get", "--as", "user", "--instance-code")
            and args[7:] == ("--user-id-type", "open_id")):
        return re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", args[6]) is not None
    return False


def call(*args, data=None, dry=False, cwd=None, timeout=45):
    require(backend_route(args, dry), "非报销后台操作，已停止，禁止切换到审批表单")
    if not dry and (args[:2]==("api","POST") or args[:3]==("approval","instances","create")):
        require(cli_path.current(),"app_changed，飞书应用或本人身份变化，停止")
    cmd=[*cli_path.command(),*args,"--json"]
    if data is not None:
        cmd.extend(["--data","-"])
    if dry:
        cmd.append("--dry-run")
    result=subprocess.run(cmd,cwd=cwd,input=encode(data).encode() if data is not None else None,
                          capture_output=True,timeout=timeout)
    raw=(result.stdout or result.stderr).decode("utf-8","replace")
    try:
        out=json.loads(raw[raw.index("{"):])
    except ValueError:
        raise Stop("CLI 未返回可核实的响应") from None
    require(isinstance(out,dict),"CLI 未返回可核实的响应")
    if (result.returncode or out.get("ok") is False or out.get("error")
            or out.get("code") not in (None,0,"0")):
        err=encode(out.get("error",out))
        hints=re.findall(r'approval:[a-z_.:]+|\b[0-9]{5,9}\b',err)
        operation={"/open-apis/approval/v4/files/upload":"应用身份上传审批附件",
                   "/open-apis/approval/v4/instances/preview":"应用身份预览审批流程"}.get(args[2],str(args[2]))
        error=out.get("error") or {}
        codes={str(d["code"]) for d in (out,error) if isinstance(d,dict) and d.get("code")}
        endpoint=args[2]
        if (not dry and args[:2]==("api","POST") and args[3:5]==("--as","bot") and
                endpoint in ("/open-apis/approval/v4/files/upload","/open-apis/approval/v4/instances/preview")
                and codes=={"99991672"} and out.get("ok") is not True
                and out.get("data") in (None,{})
                and isinstance(error,dict) and error.get("data") in (None,{})):
            detail=scope_hint(out,endpoint.rsplit("/",1)[1])
            raise PermissionDenied("飞书接口未通过 "+operation+" 99991672 bot_permission "+
                                   endpoint.rsplit("/",1)[1]+detail,
                                   endpoint.rsplit("/",1)[1],detail.strip() or None)
        raise Stop("飞书接口未通过 "+operation+" "+" ".join(dict.fromkeys(hints)))
    return out if dry else out["data"]

def identity():
    user=call("api","GET","/open-apis/authen/v1/user_info","--as","user")
    require(user["open_id"].startswith("ou_") and user["tenant_key"] and user["name"],"本人身份未核实")
    require(cli_path.bound_to(user["open_id"]),"identity_mismatch")
    return user

def upload(path):
    path=Path(path)
    require(path.is_absolute() and path.is_file() and not path.is_symlink() and
            path.suffix.lower() in (".pdf",".png",".jpg",".jpeg",".heic") and
            0<path.stat().st_size<=50*1024*1024 and not any(ord(c)<32 for c in path.name),"附件路径或大小有误")
    args=("api","POST","/open-apis/approval/v4/files/upload","--as","bot","--file","file=./"+path.name)
    fields=dict(name=path.name,type="attachment")
    trial=call(*args,data=fields,cwd=path.parent,dry=True)
    body=trial["data"]["api"][0]["body"]
    require(trial["dry_run"] is True and trial["identity"]=="bot" and
            body["file"]["path"]=="./"+path.name and body["form_fields"]==fields,
            "文件名预检失败，停止上传")
    sha=hashlib.sha256(path.read_bytes()).hexdigest()
    result=call(*args,data=fields,cwd=path.parent,timeout=120)
    details=result.get("urls_detail",[])
    require(len(details)==1 and not details[0].get("message"),"附件返回不完整")
    code=details[0]["code"]
    require(isinstance(code,str) and re.fullmatch(r"[0-9a-fA-F-]{36}",code),"未取得附件 code")
    try:
        actual=attachments.download(details[0]["url"],upload=True)
        require(actual==(path.name,sha),"文件名或内容不符")
    except Exception:
        raise Stop("飞书附件下载、文件名、后缀或内容回验未通过，禁止提交") from None
    return code

def payload(definition,uid,category,reason,lines,codes):
    form.inspect(definition)
    rows=definition["form"]
    byname={x["name"]:x for x in (json.loads(rows) if isinstance(rows,str) else rows)}
    require(uid.startswith("ou_") and reason.strip() and lines and len(set(codes))==len(codes)>=3,
            "本人、事由、明细或附件不完整")
    def field(row,**kwargs):
        return dict(id=row["id"],type=row["type"],**kwargs)
    cat=byname["报销类别"]
    selected=[o["value"] for o in cat["option"] if o["text"]==category]
    require(len(selected)==1,"类别不唯一")
    details=byname["报销明细"]
    children={i["name"]:i for i in details["children"]}
    values=[]
    for row in lines:
        require(row["content"].strip() and re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?",row["cny"]) and Decimal(row["cny"])>0,"明细不合规")
        day=date.fromisoformat(row["date"]).isoformat()
        values.append([field(children["报销内容"],value=row["content"]),
            field(children["费用发生日期"],value=day+"T00:00:00+08:00"),
            field(children["报销金额"],value=float(row["cny"]),currency="CNY")])
    return {"approval_code":form.CODE,"form":encode([field(cat,value=selected[0]),
        field(byname["报销事由"],value=reason),field(details,value=values),
        field(byname["收款人"],open_ids=[uid]),
        field(byname["附件（相关发票必须上传）"],value=codes)])}

def preview(body,uid):
    return call("api","POST","/open-apis/approval/v4/instances/preview","--as","bot",
                "--params",encode({"user_id_type":"open_id"}),data=dict(body,user_id=uid))

def simulate(body,uid,key):
    request=dict(body,uuid=str(uuid.UUID(key)))
    out=call("approval","instances","create","--as","user",data=request,dry=True)
    require(out.get("dry_run") is True and out["identity"]=="user"
            and out["data"]["context"]["user_open_id"]==uid,"飞书 CLI 创建模拟身份不符")
    out=out["data"]
    require(len(out["api"])==1 and out["api"][0]["method"]=="POST" and
            out["api"][0]["body"]==request and out["api"][0]["url"]=="/open-apis/approval/v4/instances/initiate",
            "用户身份或创建请求模拟未通过")
    return request
