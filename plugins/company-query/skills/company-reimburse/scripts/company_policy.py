"""Non-secret settings provisioned separately from the plugin. Never read a file from a chat."""
from pathlib import Path
import os
import json
import re
import sys
import uuid
from urllib.parse import urlparse

def read():
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).expanduser()
    path=home/"company-reimburse.json"
    try:
        if not home.is_absolute() or not path.is_file() or path.is_symlink() or path.stat().st_size>8192:
            return {}
        if os.name=="posix" and (path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o022):
            return {}
        data=json.loads(path.read_text(encoding="utf-8"))
        required={"organization","approval_code","allowed_apps","tenant_sha256"}
        if set(data) not in (required,required|{"site","drive","queue"}):
            return {}
        if not all(isinstance(data[x],str) and data[x].strip() and data[x].isprintable()
                   for x in data if x!="allowed_apps"): return {}
        if str(uuid.UUID(data["approval_code"])).upper()!=data["approval_code"]: return {}
        if "site" in data:  # Validate legacy profiles without using their storage settings.
            site=urlparse(data["site"])
            if site.scheme!="https" or not re.fullmatch(r"[A-Za-z0-9-]+\.sharepoint\.com",site.netloc) or not re.fullmatch(r"/sites/[A-Za-z0-9_-]+",site.path) or site.query or site.fragment: return {}
            if any("/" in data[x] or "\\" in data[x] or data[x].startswith(".") for x in ("drive","queue")):return {}
        apps=data["allowed_apps"]
        if not isinstance(apps,list) or not apps or not all(re.fullmatch("[0-9a-f]{64}",a) for a in apps+[data["tenant_sha256"]]):return {}
        return {k:data[k] for k in required}
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        return {}

POLICY=read()
if __name__=="__main__":
    if not POLICY:sys.exit("缺少有效的公司配置，请由管理员核查。")
    print(json.dumps({"organization":POLICY["organization"]},ensure_ascii=False))
