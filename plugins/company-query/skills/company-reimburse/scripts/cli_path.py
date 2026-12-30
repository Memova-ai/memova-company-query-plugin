"""Locate the employee's CLI without modifying a global installation or shell profile."""
import os, shutil, sys, subprocess, re
from pathlib import Path

VERSION = '1.0.101'
HOME = Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')).expanduser()
DIR = HOME/'company-reimburse-tools'/VERSION
NAME = 'lark-cli.exe' if os.name=='nt' else 'lark-cli'
EXE = DIR/NAME

def supported(path):
    try:
        result=subprocess.run([str(path),"--version"],capture_output=True,timeout=10,check=True)
        return bool(re.search(r"(?m)^lark-cli version v?"+re.escape(VERSION)+r"\s*$",
                              (result.stdout+result.stderr).decode("utf-8","replace")))
    except (OSError,subprocess.SubprocessError):
        return False

def locate(_name='lark-cli'):
    if EXE.is_file() and not EXE.is_symlink() and os.access(EXE,os.X_OK):
        private=os.name!="posix" or all(not p.is_symlink() and p.stat().st_uid==os.getuid()
                    and not p.stat().st_mode & 0o022 for p in (EXE,DIR,DIR.parent,HOME))
        if private and supported(EXE):
            return str(EXE)
    existing=shutil.which("lark-cli")
    if (existing and os.path.isabs(existing) and Path(existing).parent.resolve()!=Path.cwd().resolve()
            and supported(existing)):
        return existing
    return None

def executable():
    result=locate()
    if not result: raise FileNotFoundError('cli_missing')
    return result

if __name__=='__main__':
    if not locate():sys.exit('cli_missing')
    print(executable())

# Bind this short-lived workflow process to the effective profile, without changing
# the user's default. Revalidate it immediately before transmitting anything.
_profile = None
_app = None
_user = None

def command():
    return [executable()] + (["--profile",_profile] if _profile else [])

def bind():
    import json
    global _profile, _app, _user
    rows=json.loads(subprocess.run([executable(),"profile","list"],capture_output=True,
                                    timeout=20,check=True).stdout)
    effective=[r for r in rows if r.get("effective") is True]
    if len(effective)!=1 or not effective[0].get("name") or not effective[0].get("appId"):
        raise ValueError("profile_unverified")
    _profile,_app,_user=effective[0]["name"],effective[0]["appId"],None

def match(status):
    global _user
    if _profile is None:
        return True
    uid=((status.get("identities") or {}).get("user") or {}).get("openId")
    if not uid or status.get("appId")!=_app or status.get("brand")!="feishu":
        return False
    if _user is None:
        _user=uid
    return _user==uid

def bound_to(uid):
    return _profile is None or (_user and _user==uid)

def binding():
    import hashlib
    return hashlib.sha256(_app.encode()).hexdigest() if _app else None

def current():
    import json
    if not _profile or not _user:
        return False
    status=subprocess.run([*command(),"auth","status","--json"],capture_output=True,timeout=20,check=True)
    return match(json.loads(status.stdout))
