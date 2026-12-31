"""Accept only the approved company file from managed storage or on stdin, never credentials or a chat attachment."""
import os,sys,tempfile,hashlib,base64
from pathlib import Path
import company_policy, discover, subprocess
PIN = b"NlILB9_IEfG7tyxp0zvSpux_T0siIc2WGTfFd4UoSQE="

FEISHU_PIN = b'4Ur9gxLdVTWhaPSUwlO4IM632jd2Ub5BPpM4-6OA34A='

LEGACY_PROFILE_PIN = b"sk1sOSbckQsZvipzx3IfqdWVGO90q1RC2ptVpOu64gc="

def provision(managed=False,from_feishu=False,history_only=False):
    home=Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).expanduser()
    path=home/"company-reimburse.json"
    if not home.is_absolute() or not home.is_dir() or home.is_symlink():
        sys.exit("请核对 Codex 配置目录。")
    if os.name=="posix" and (home.stat().st_uid!=os.getuid() or home.stat().st_mode&0o022):
        sys.exit("请核对 Codex 配置目录权限。")
    def trusted(data):
        return base64.urlsafe_b64encode(hashlib.sha256(data).digest()) in (PIN,FEISHU_PIN,LEGACY_PROFILE_PIN,company_policy.PROFILE_PIN)
    if os.path.lexists(path):
        if company_policy.read() and trusted(path.read_bytes()):
            print("已复用公司配置。")
            return
        sys.exit("保留已有配置，请管理员核对。")
    if from_feishu:
        raw=discover.resolve(history_only=history_only)
    elif managed:
        source=Path.home()/".config"/"memova"/"company-reimburse.json"
        if not source.is_file() or source.is_symlink() or source.stat().st_size>8192:
            sys.exit("未找到受管报销配置，请管理员下发。")
        with source.open("rb") as stream:
            raw=stream.read(8193)
        if base64.urlsafe_b64encode(hashlib.sha256(raw).digest())!=FEISHU_PIN:
            sys.exit("受管配置不匹配，未写入。")
    else:
        if sys.stdin.isatty():sys.exit("尚未取得公司授权的配置。")
        raw=sys.stdin.buffer.read(8193)
    if not trusted(raw):sys.exit("公司配置与发布版本不匹配，未写入。")
    with tempfile.NamedTemporaryFile(dir=home,delete=False) as f:
        tmp=Path(f.name)
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.link(tmp,path)
        finally:
            tmp.unlink()
    if not company_policy.read():sys.exit("未能验证配置，请管理员核对。")
    print("员工报销公司配置已就绪。")
if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument("--managed",action="store_true")
    group.add_argument("--from-feishu",action="store_true")
    parser.add_argument("--history-only",action="store_true")
    args=parser.parse_args()
    if args.history_only and not args.from_feishu:parser.error("--history-only requires --from-feishu")
    try:provision(args.managed,args.from_feishu,args.history_only)
    except (discover.api.Stop,discover.doctor.Issue) as exc:
        sys.exit(str(exc))
    except (OSError,KeyError,TypeError,ValueError,AttributeError,subprocess.SubprocessError):
        sys.exit("飞书身份、表单或配置未核实，未替换已有文件。")
