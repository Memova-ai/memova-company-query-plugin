"""Read-only first-run checks. No login, file upload, approval creation or desktop access."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import cli_path
import sys
import form
import compat

SCOPES=("approval:approval:read","approval:instance:read","approval:instance:write")
import company_policy
from company_policy import POLICY
FILES=("scripts/install_setup.py","references/first-use.md","scripts/onboard.py","scripts/console_step.py","scripts/permissions.py","references/permissions.md","scripts/company_policy.py","scripts/discover.py","scripts/dedup.py","scripts/attachments.py","scripts/readback.py","scripts/cli_path.py","scripts/install_cli.py","scripts/cli-sha256.txt","scripts/provision.py","scripts/compat.py","scripts/form.py","scripts/workflow.py","scripts/verify.py","scripts/preflight.py",
       "scripts/approval_api.py","scripts/history.py","references/submit.md",
       "references/check.md","references/evidence.md","references/setup.md")
class Issue(Exception):
    pass

def run(*args):
    p=subprocess.run([*cli_path.command(),*args,"--json"],timeout=25,capture_output=True)
    try:
        obj=json.loads(p.stdout or p.stderr)
    except ValueError:
        raise Issue("cli_error") from None
    if not isinstance(obj,dict):
        raise Issue("cli_error")
    if args[:2]==("auth","check") and isinstance(obj.get("missing"),list):
        return obj
    if p.returncode or obj.get("error") or obj.get("ok") is False:
        if args[:2]==("auth","status"):
            if isinstance(obj.get("error"),dict) and obj["error"].get("type")=="config":
                raise Issue("app_config_required")
            raise Issue("auth_unavailable")
        raise Issue("access")
    return obj

def check(mode="apply",read=run,locate=None,*,fresh=False):
    policy=company_policy.read() if fresh else POLICY
    code=policy.get("approval_code") if fresh else form.CODE
    if locate is None:
        locate=cli_path.locate
    if mode not in ("history","preview","apply"):
        raise ValueError
    report={"mode":mode,"issues":[],"verified":[],"untested":[]}
    fail=report["issues"].append
    good=report["verified"].append
    if mode!="history":
        report["untested"].append("实际上传和服务端预览")
    if mode=="apply":
        report["untested"].append("正式提交及验单")
    if sys.version_info<(3,9):
        fail("runtime")
    if not all((Path(__file__).resolve().parent.parent/name).is_file() for name in FILES):
        fail("skill_incomplete")
    if not policy: fail("company_policy_missing")
    elif not company_policy.matches(policy["tenant_sha256"],code): fail("approval_mismatch")
    if not locate("lark-cli"):
        fail("cli_missing")
    if report["issues"]:
        if report["issues"]==["company_policy_missing"]:
            # Group administrator actions. Never verify or log in to an untrusted app.
            try:
                info=read("auth","status")
                if not info.get("appId"):
                    fail("app_config_required")
            except Issue as exc:
                fail(str(exc))
            except (OSError,subprocess.SubprocessError,AttributeError,TypeError,ValueError):
                fail("auth_unavailable")
        return report
    good("本地组件")
    try:
        status=read("auth","status","--verify")
        if not status.get("appId"):
            fail("app_missing")
            return report
        if status.get("brand")!="feishu":
            fail("brand_mismatch")
            return report
        good("当前飞书应用已配置")
        identities=status["identities"]
        if mode!="history" and (identities.get("bot") or {}).get("verified") is not True:
            fail("app_unverified")
            return report
        user=identities.get("user") or {}
        if user.get("verified") is not True:
            fail("login")
            return report
        if not cli_path.match(status):
            fail("app_changed")
            return report
        good("本人登录有效")
        required=SCOPES[:2] if mode=="history" else SCOPES
        scopes=read("auth","check","--scope"," ".join(required))
        missing=sorted(set(required)-set(scopes.get("granted") or []))
        if missing or scopes.get("ok") is not True:
            report["missing"]=missing
            fail("user_scope")
            return report
        good("所需用户权限")
        me=read("api","GET","/open-apis/authen/v1/user_info","--as","user")["data"]
        if not me.get("open_id") or me["open_id"]!=user.get("openId") or not me.get("tenant_key") or not me.get("name"):
            fail("identity_mismatch")
            return report
        if hashlib.sha256(me["tenant_key"].encode()).hexdigest()!=policy["tenant_sha256"]:
            fail("tenant_mismatch")
            return report
        good("飞书 CLI 与飞书本人身份一致")
        definition=read("approval","approvals","get","--as","user","--approval-code",code)["data"]
        try:
            form.inspect(definition)
        except (TypeError,ValueError,KeyError,AttributeError):
            fail("schema")
            return report
        good("报销申请与单人收款人")
        data=read("approval","instances","initiated","--as","user","--definition-code",code,"--page-size","1")["data"]
        if not isinstance(data.get("instances"),list) or not isinstance(data.get("has_more"),bool):
            fail("history")
        else:
            good("本人已发起列表可读")
    except Issue as ex:
        fail(str(ex))
    except (OSError,subprocess.SubprocessError,KeyError,TypeError,AttributeError,ValueError):
        fail("unverified")
    return report

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode",choices=["history","preview","apply"],default="apply")
    parser.add_argument("--workspace",type=Path,default=Path.cwd())
    args=parser.parse_args()
    inventory=compat.inventory(args.workspace)
    try:
        if POLICY and cli_path.locate():
            cli_path.bind()
        report=check(args.mode)
        if cli_path.binding() and not report["issues"]:
            report["legacy_app"]=company_policy.read(app_hint=cli_path.binding()) or "unknown"
    except cli_path.ProfileMismatch as exc:
        report=dict(mode=args.mode,issues=[str(exc)],verified=[],untested=[])
    except (ValueError,KeyError,AttributeError,TypeError,OSError,subprocess.SubprocessError):
        report=dict(mode=args.mode,issues=["profile_unverified"],verified=[],untested=[])
    report["compatibility"]=inventory
    print(json.dumps(report,ensure_ascii=False))
    sys.exit(2 if report["issues"] else 0)
