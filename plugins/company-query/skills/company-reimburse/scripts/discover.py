"""Resolve the company form from the user's authorized Feishu catalog. No uploads."""
import company_policy as policy
import hashlib

import approval_api as api
import doctor
import form


def resolve(*, history_only=False):
    status=doctor.run("auth","status","--verify")
    if not status.get("appId"):
        raise api.Stop("app_config_required")
    if status.get("brand")!="feishu":
        raise api.Stop("brand_mismatch")
    identities=status.get("identities") or {}
    if (identities.get("bot") or {}).get("verified") is not True:
        raise api.Stop("app_unverified")
    user=identities.get("user") or {}
    if user.get("verified") is not True or not user.get("openId"):
        raise api.Stop("login")
    required=doctor.SCOPES[:2] if history_only else doctor.SCOPES
    scope=doctor.run("auth","check","--scope"," ".join(required))
    if scope.get("ok") is not True or not set(required).issubset(scope.get("granted") or []):
        raise api.Stop("user_scope")
    me=api.identity()
    if user["openId"]!=me["open_id"]:
        raise api.Stop("identity_mismatch")
    tenant_hash=hashlib.sha256(me["tenant_key"].encode()).hexdigest()
    if policy.fingerprint(tenant_hash.encode())!=policy.TENANT_PIN:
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
    result=policy.profile(tenant_hash,codes[0])
    if not policy.matches(tenant_hash,codes[0]):
        raise api.Stop("approval_mismatch")
    definition=api.call("approval","approvals","get","--as","user","--approval-code",codes[0])
    form.inspect(definition)
    now=api.identity()
    if any(me[k]!=now[k] for k in ("open_id","tenant_key")):
        raise api.Stop("identity_mismatch")
    latest=doctor.run("auth","status","--verify")
    if latest.get("appId")!=status["appId"] or latest.get("brand")!="feishu":
        raise api.Stop("app_changed")
    return result
