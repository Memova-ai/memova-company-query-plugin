"""Select one next browser step using verified observations. No network or UI writes."""
import json
import sys
from urllib.parse import urlsplit

from doctor import SCOPES
from permissions import BOT_SCOPES


def next_step(plan, page):
    if not isinstance(plan,dict) or plan.get("action")!="prepare_console":
        return "stop"
    identity=plan.get("identity")
    needed=plan.get("missing")
    allowed={"tenant":BOT_SCOPES.get(plan.get("operation"),()), "user":SCOPES}.get(identity,())
    if identity=="tenant" and (plan.get("company_verified") is not True or
                                not isinstance(needed,list) or len(needed)!=1):
        return "stop"
    if not needed or not isinstance(needed,list) or any(x not in allowed for x in needed):
        return "stop"
    target=urlsplit(plan["target"])
    current=urlsplit(page["url"])
    if (target.scheme!="https" or target.netloc!="open.feishu.cn" or
        (current.scheme,current.netloc,current.path)!=(target.scheme,target.netloc,target.path)
        or page.get("session")!=plan["session"] or page.get("company_and_user_match") is not True):
        return "stop"
    if page.get("pending") is True:
        return "wait_for_review"
    if page.get("manager") is not True:
        return "owner_handoff"
    if page.get("identity")!=identity:
        return "select_identity"
    if page.get("pending") is not False or page.get("other_changes") is not False:
        return "stop"
    enabled=page.get("enabled")
    chosen=page.get("selected")
    if not isinstance(enabled,list) or not isinstance(chosen,list):
        return "stop"
    # A denial despite existing coverage needs a version / identity check.
    # Do not ask for a second grant, even if a narrower option exists.
    if identity=="tenant" and "approval:approval" in enabled:
        return "verify_release" if not chosen else "stop"
    left=set(needed)-set(enabled)
    if not set(chosen)<=left:
        return "stop"
    if not left:
        return "recheck"
    if set(chosen)!=left:
        return "select_missing"
    return "request_final_confirmation"


if __name__=="__main__":
    try:
        data=json.load(sys.stdin)
        print(next_step(data["plan"],data["page"]))
    except (TypeError,ValueError,KeyError,AttributeError):
        print("stop")
