"""Locate the employee's CLI without modifying a global installation or shell profile."""
import os, shutil, sys
from pathlib import Path

VERSION = '1.0.59'
HOME = Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')).expanduser()
DIR = HOME/'company-reimburse-tools'/VERSION
NAME = 'lark-cli.exe' if os.name=='nt' else 'lark-cli'
EXE = DIR/NAME

def locate(_name='lark-cli'):
    existing = shutil.which('lark-cli')
    if existing and os.path.isabs(existing) and Path(existing).parent.resolve()!=Path.cwd().resolve():
        return existing
    if EXE.is_file() and not EXE.is_symlink() and os.access(EXE,os.X_OK):
        if os.name=='posix' and any(p.is_symlink() or p.stat().st_uid!=os.getuid() or p.stat().st_mode & 0o022 for p in (EXE,DIR,DIR.parent,HOME)):
            return None
        return str(EXE)
    return None

def executable():
    result=locate()
    if not result: raise FileNotFoundError('cli_missing')
    return result

if __name__=='__main__':
    if not locate():sys.exit('cli_missing')
    print(executable())
