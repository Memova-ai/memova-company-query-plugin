"""Read-only routing for first use. Never grant rights or start OAuth here."""
import argparse
import hashlib
import json
import re
import subprocess

import cli_path
import company_policy
import doctor

# Never infer tenant permissions from auth scopes (which only lists user scopes).
BOT_READ = "approval:approval:readonly"
BOT_FILE = "approval:instance.file"
BOT_SCOPES = {"upload":(BOT_FILE,BOT_READ), "preview":(BOT_READ,)}
OPERATIONS = {"upload":"上传报销附件","preview":"预览报销审批流程"}


def check(condition, code):
    if not condition:
        raise doctor.Issue(code)


def inspect(mode="apply", denied=None, bot_scope=None, console=False,
            expected=None, read=doctor.run):
    required=doctor.SCOPES[:2] if mode=="history" else doctor.SCOPES
    status=read("auth","status","--verify")
    app=status.get("appId")
    check(isinstance(app,str) and re.fullmatch(r"cli_[a-zA-Z0-9]{6,64}",app),"app_config_required")
    check(status.get("brand")=="feishu","brand_mismatch")
    check(not cli_path.binding() or cli_path.binding()==hashlib.sha256(app.encode()).hexdigest(),"app_changed")
    identities=status["identities"]
    if mode!="history":
        check((identities.get("bot") or {}).get("verified") is True,"app_unverified")
    user=identities.get("user") or {}
    signed=user.get("verified") is True
    uid=""
    if signed:
        me=read("api","GET","/open-apis/authen/v1/user_info","--as","user")["data"]
        uid=me["open_id"]
        check(uid and uid==user.get("openId") and cli_path.match(status),"identity_mismatch")
        tenant=hashlib.sha256(me["tenant_key"].encode()).hexdigest()
        check(company_policy.fingerprint(tenant.encode())==company_policy.TENANT_PIN,"tenant_mismatch")
    session=hashlib.sha256((app+"|"+uid).encode()).hexdigest()[:24]
    check(not expected or expected==session,"app_changed")
    result=dict(session=session,company_verified=signed)
    if denied:
        check(signed and mode!="history" and denied in OPERATIONS,"verify_identity")
        check(cli_path.current(),"app_changed")
        result["legacy_app"]=company_policy.read(app_hint=cli_path.binding()) or "unknown"
        if bot_scope not in BOT_SCOPES[denied]:
            return dict(result,action="owner_review",operation=denied,code=99991672,
                        request=f"当前飞书应用{OPERATIONS[denied]}被拒（99991672）。请核实该应用的应用身份权限和已发布版本，按接口实际缺项处理。")
        result["operation"]=denied
        missing=[bot_scope]
        kind="tenant"
        reason=OPERATIONS[denied]
    else:
        if signed:
            auth=read("auth","check","--scope"," ".join(required))
            if auth.get("ok") is True and set(required).issubset(auth.get("granted") or []):
                return dict(result,action="continue_checks")
        info=read("auth","scopes")
        check(info.get("appId")==app and info.get("brand")=="feishu","app_changed")
        enabled=info.get("userScopes")
        check(info.get("tokenType")=="user" and isinstance(enabled,list) and
              all(isinstance(x,str) for x in enabled) and info.get("count")==len(enabled),
              "scope_list_unverified")
        missing=[scope for scope in required if scope not in enabled]
        if not missing:
            return dict(result,action="personal_login",scopes=list(required))
        kind="user"
        reason="查询本人报销记录" if mode=="history" else "本人报销查重、预览及确认后提交"
    latest=read("auth","status","--verify")
    now=latest["identities"].get("user") or {}
    check(latest.get("appId")==app and latest.get("brand")=="feishu" and
          (now.get("verified") is True)==signed and (not signed or now.get("openId")==uid),
          "app_changed")
    result.update(action="prepare_console",identity=kind,missing=missing,reason=reason,
                  request=f"请为本应用补齐{'用户' if kind=='user' else '应用'}身份权限 {'、'.join(missing)}，用于{reason}。请仅发布本次所需的权限变更。")
    if console:
        # Internal browser target only. Never copy response URLs or arbitrary scopes.
        result["target"]="https://open.feishu.cn/app/"+app+"/auth?q="+missing[0]+"&op_from=openapi"
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=("history","apply","preview"),default="apply")
    p.add_argument("--console",action="store_true")
    p.add_argument("--expected",help="previous session fingerprint")
    p.add_argument("--denied",choices=OPERATIONS)
    p.add_argument("--bot-scope",choices=[BOT_READ,BOT_FILE])
    args=p.parse_args()
    try:
        cli_path.bind()
        result=inspect(**vars(args))
    except (doctor.Issue,cli_path.ProfileMismatch) as e:
        result=dict(action="stop",issue=str(e))
    except (KeyError,TypeError,ValueError,AttributeError,OSError,subprocess.SubprocessError):
        result=dict(action="stop",issue="unverified")
    print(json.dumps(result,ensure_ascii=False))
    return 2 if result["action"]=="stop" else 0


if __name__=="__main__":
    raise SystemExit(main())
