"""Non-secret settings provisioned separately from the plugin. Never read a file from a chat."""
from pathlib import Path
import os, base64, hashlib
import json
import re
import sys
import uuid
from urllib.parse import urlparse

def fingerprint(value):
    return base64.urlsafe_b64encode(hashlib.sha256(value).digest())


def encode(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()


def profile(tenant_hash,code):
    # Internal marker only. The legal entity still comes from each transaction.
    return encode(dict(organization="verified-feishu-tenant",
                       tenant_sha256=tenant_hash,approval_code=code))


TENANT_PIN = b"W13XTT1ALbWzZyL9Irfz_6SsZiuDAmKCMe1SycGUBbI="
PROFILE_PIN = b'iC7yP_FZCwMSPTfQxeDJP9l2cA65HAOu_VTtulNY680='

def matches(tenant_hash,code):
    return (fingerprint(tenant_hash.encode())==TENANT_PIN and
            fingerprint(profile(tenant_hash,code))==PROFILE_PIN)


def read(*,app_hint=None):
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).expanduser()
    path=home/"company-reimburse.json"
    try:
        if not home.is_absolute() or not path.is_file() or path.is_symlink() or path.stat().st_size>8192:
            return {}
        if os.name=="posix" and (path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o022):
            return {}
        data=json.loads(path.read_text(encoding="utf-8"))
        required={"organization","approval_code","tenant_sha256"}
        legacy=required|{"allowed_apps"}
        if set(data) not in (required,legacy,legacy|{"site","drive","queue"}):
            return {}
        if not all(isinstance(data[x],str) and data[x].strip() and data[x].isprintable()
                   for x in data if x!="allowed_apps"): return {}
        if str(uuid.UUID(data["approval_code"])).upper()!=data["approval_code"]: return {}
        if "site" in data:  # Validate legacy profiles without using their storage settings.
            site=urlparse(data["site"])
            if site.scheme!="https" or not re.fullmatch(r"[A-Za-z0-9-]+\.sharepoint\.com",site.netloc) or not re.fullmatch(r"/sites/[A-Za-z0-9_-]+",site.path) or site.query or site.fragment: return {}
            if any("/" in data[x] or "\\" in data[x] or data[x].startswith(".") for x in ("drive","queue")):return {}
        if not matches(data["tenant_sha256"],data["approval_code"]): return {}
        if "allowed_apps" in data:
            # Validate the shape of old files, never use an old app ID for routing.
            apps=data["allowed_apps"]
            if not isinstance(apps,list) or not apps or not all(re.fullmatch("[0-9a-f]{64}",a) for a in apps):return {}
        elif data["organization"]!="verified-feishu-tenant":return {}
        if app_hint is not None:
            # Diagnostic only. An old allowlist is not proof of past use or a
            # reason to switch apps, reject an employee or supply credentials.
            if "allowed_apps" not in data:
                return "unknown"
            return "listed" if app_hint in apps else "not_listed"
        return {k:data[k] for k in required}
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return {}

POLICY=read()
if __name__=="__main__":
    if not POLICY:sys.exit("缺少有效的公司配置，请由管理员核查。")
    print(json.dumps({"organization":POLICY["organization"]},ensure_ascii=False))
