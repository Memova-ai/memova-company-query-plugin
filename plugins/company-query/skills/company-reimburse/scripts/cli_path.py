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
