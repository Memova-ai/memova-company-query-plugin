"""Install a pinned upstream executable on explicit reimbursement setup, no login."""
from pathlib import Path
import argparse,base64,hashlib,os,platform,shutil,subprocess,sys,tarfile,tempfile,zipfile
from cli_path import VERSION,HOME,DIR,EXE,NAME,locate

def check(ok,reason):
    if not ok:raise ValueError(reason)

def artifact():
    system=platform.system().lower()
    machine=platform.machine().lower()
    arch={'x86_64':'amd64','x64':'amd64','aarch64':'arm64'}.get(machine,machine)
    name=f'lark-cli-{VERSION}-{system}-{arch}'+('.zip' if system=='windows' else '.tar.gz')
    hashes={n:base64.b64decode(h,validate=True) for h,n in (row.split() for row in Path(__file__).with_name('cli-sha256.txt').read_text().splitlines())}
    check(name in hashes,'unsupported_platform')
    return name,hashes[name]

def unpack(path,digest,out):
    check(path.stat().st_size<=1024**2*100 and hashlib.sha256(path.read_bytes()).digest()==digest,'checksum_failed')
    windows=path.suffix=='.zip'
    with (zipfile.ZipFile(path) if windows else tarfile.open(path,'r:gz')) as archive:
        if windows:
            entry=archive.getinfo(NAME)
            check(entry.file_size<=200*1024**2,'unexpected_size')
            stream=archive.open(entry)
        else:
            entry=archive.getmember(NAME)
            check(entry.isfile() and entry.size<=200*1024**2,'invalid_archive')
            stream=archive.extractfile(entry)
        with stream,out.open('xb') as dest:
            shutil.copyfileobj(stream,dest)
    out.chmod(0o700)

def install():
    if locate():return 'existing_cli_preserved'
    check(HOME.is_absolute() and HOME.is_dir(),'unsafe_home')
    for folder in (HOME,DIR.parent,DIR):
        folder.mkdir(mode=0o700,exist_ok=True)
        check(not folder.is_symlink() and (os.name!='posix' or (folder.stat().st_uid==os.getuid() and not folder.stat().st_mode&0o022)),'unsafe_directory')
    check(not os.path.lexists(EXE),'existing_file_preserved')
    name,digest=artifact()
    with tempfile.TemporaryDirectory(dir=DIR) as tmp:
        path=Path(tmp)/name
        binary=Path(tmp)/NAME
        curl=shutil.which('curl')
        check(curl and Path(curl).is_absolute(),'missing_curl')
        url=f'https://github.com/larksuite/cli/releases/download/v{VERSION}/{name}'
        subprocess.run([curl,'-q','--fail','--silent','--location','--proto','=https','--proto-redir','=https','--max-redirs','4','--max-time','90','--max-filesize','104857600','--output',str(path),url],timeout=100,capture_output=True,check=True)
        unpack(path,digest,binary)
        result=subprocess.run([str(binary),'--version'],timeout=12,check=True,capture_output=True)
        check(VERSION in (result.stdout+result.stderr).decode(),'wrong_version')
        os.link(binary,EXE)
    check(locate(),'cli_missing')
    return 'private_cli_ready'
if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-missing',action='store_true',required=True)
    parser.parse_args()
    try:print(install())
    except ValueError as exc:sys.exit(str(exc))
    except (OSError,KeyError,tarfile.TarError,zipfile.BadZipFile,subprocess.SubprocessError):
        sys.exit('cli_install_failed')
