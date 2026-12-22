"""Client of the isolated, same-host finance pilot. No credentials or remote URLs."""
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import uuid

from approval_api import Stop, require, encode
from company_policy import POLICY

PROTOCOL=2
PENDING="财务归档服务尚未接通，本次未提交。无需更换 SharePoint 账号。"

def endpoint():
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex"))
    root=home/"finance-preview"
    path=root/"agent.sock"
    require(os.name=="posix" and root.is_absolute() and root.resolve()==root and
            root.stat().st_uid==os.getuid() and root.stat().st_mode & 0o077==0 and
            stat.S_ISSOCK(path.lstat().st_mode) and path.stat().st_uid==os.getuid(),PENDING)
    return path

def exchange(action, claim=None, files=None, instance=None):
    try:
        target=endpoint()
        nonce=uuid.uuid4().hex
        packet=dict(protocol=PROTOCOL,nonce=nonce,action=action,claim=claim,instance=instance)
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
            conn.settimeout(12 if action=="health" else 360)
            conn.connect(str(target))
            conn.sendall(encode(packet).encode()+b"\n")
            for sha,(path,_) in (files or {}).items():
                blob=path.read_bytes()
                require(hashlib.sha256(blob).hexdigest()==sha,"暂存前文件变化")
                conn.sendall(blob)
            conn.shutdown(socket.SHUT_WR)
            with conn.makefile('rb') as stream:
                reply=json.loads(stream.readline(4096))
            require(reply["nonce"]==nonce and reply["protocol"]==PROTOCOL and
                    reply["action"]==action and reply["ok"] is True and
                    reply["request_id"]==(claim or {}).get("request_id") and
                    reply["instance"]==instance,"归档回执未通过")
            return reply
    except Exception:
        raise Stop("归档未核实，未发起新审批。已有审批请仅续办归档。") from None

def capabilities():
    try:
        result=exchange("health")
        require(result["mode"]=="pilot" and result["tenant"]==POLICY["tenant_sha256"]
                and result["definition"]==POLICY["approval_code"],PENDING)
        return dict(protocol=PROTOCOL,state="archive_pilot_ready",can_submit=True)
    except Exception:
        return dict(protocol=PROTOCOL,state="archive_service_pending",can_submit=False)

def plan(key,user,files):
    def safe(name):
        require(name and name.isprintable() and not any(c in name for c in '/\\:*?"<>|')
                and name.strip(' .')==name and len(name.encode())<=180,"归档文件名或本人目录不适用")
        return name
    require(3<=len(files)<=30,"附件数量不符")
    names=[key+"_"+safe(path.name) for path,_ in files.values()]
    return dict(queue=POLICY["queue"]+"/待提交/",destination=POLICY["queue"]+"/已处理/"+safe(user["name"])+"/",names=names)

def manifest(key,user,files,stamp,request,created):
    layout=plan(key,user,files)
    entries=[]
    for (sha,(path,role)),name in zip(files.items(),layout["names"]):
        size=path.stat().st_size
        require(0<size<=50*1024*1024,"附件大小不符")
        entries.append(dict(role=role,name=name,size=size,sha=sha))
    return dict(request_id=key,tenant=user["tenant_key"],applicant=user["open_id"],
                employee=user["name"],definition=request["approval_code"],confirmation=stamp,
                routing=layout,files=entries,created=created,request=request)

def require_stage(claim,files):
    exchange("stage",claim,files)

def reserve(claim):
    exchange("reserve",claim)

def finalize(claim,instance):
    exchange("finish",claim,instance=instance)
