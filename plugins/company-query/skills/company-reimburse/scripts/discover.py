"""Resolve the company form from the user's authorized Feishu catalog. No uploads."""
import base64
import hashlib
import json

import approval_api as api
import doctor
import form


def fingerprint(value):
    return base64.urlsafe_b64encode(hashlib.sha256(value).digest())


def encode(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()


def profile(app_hash,tenant_hash,code):
    # Internal marker only. The legal entity still comes from each transaction.
    return encode(dict(organization="verified-feishu-tenant",allowed_apps=[app_hash],
                       tenant_sha256=tenant_hash,approval_code=code))


APP_PIN = b"s4AiN3mIOzTSvwhB8dvB9dVzEjG57JMvUYIi-go4BXA="
TENANT_PIN = b"W13XTT1ALbWzZyL9Irfz_6SsZiuDAmKCMe1SycGUBbI="
PROFILE_PIN = b"sk1sOSbckQsZvipzx3IfqdWVGO90q1RC2ptVpOu64gc="


def resolve():
    status=doctor.run("auth","status","--verify")
    if not status.get("appId"):
        raise api.Stop("app_config_required")
    app_hash=hashlib.sha256(status["appId"].encode()).hexdigest()
    if status.get("brand")!="feishu" or fingerprint(app_hash.encode())!=APP_PIN:
        raise api.Stop("app_mismatch")
    identities=status.get("identities") or {}
    if (identities.get("bot") or {}).get("verified") is not True:
        raise api.Stop("app_unverified")
    user=identities.get("user") or {}
    if user.get("verified") is not True or not user.get("openId"):
        raise api.Stop("login")
    scope=doctor.run("auth","check","--scope"," ".join(doctor.SCOPES))
    if scope.get("ok") is not True or not set(doctor.SCOPES).issubset(scope.get("granted") or []):
        raise api.Stop("user_scope")
    me=api.identity()
    if user["openId"]!=me["open_id"]:
        raise api.Stop("identity_mismatch")
    tenant_hash=hashlib.sha256(me["tenant_key"].encode()).hexdigest()
    if fingerprint(tenant_hash.encode())!=TENANT_PIN:
        raise api.Stop("tenant_mismatch")
    query=dict(keyword=form.NAME,locale="zh-CN",page_size=50)
    seen=set()
    codes=[]
    while True:
        data=api.call("approval","approvals","search","--as","user",data=dict(query))
        if not isinstance(data.get("approvals"),list) or type(data.get("has_more")) is not bool:
            raise api.Stop("catalog_unverified")
        for row in data["approvals"]:
            if row.get("approval_name")==form.NAME and row.get("is_external") is False:
                codes.append(row["approval_code"])
        if not data["has_more"]:
            break
        token=data.get("page_token")
        if not token or token in seen or len(seen)>=20:
            raise api.Stop("catalog_unverified")
        seen.add(token)
        query["page_token"]=token
    if len(codes)!=1:
        raise api.Stop("approval_missing_or_ambiguous")
    result=profile(app_hash,tenant_hash,codes[0])
    if fingerprint(result)!=PROFILE_PIN:
        raise api.Stop("approval_mismatch")
    definition=api.call("approval","approvals","get","--as","user","--approval-code",codes[0])
    form.inspect(definition)
    now=api.identity()
    if any(me[k]!=now[k] for k in ("open_id","tenant_key")):
        raise api.Stop("identity_mismatch")
    return result
