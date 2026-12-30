"""Local inventory. Do not execute other skills or infer enablement from cache alone."""
import argparse
import json
import os
from pathlib import Path
import re
try:
    import tomllib
except ImportError:
    tomllib = None

OLD = "feishu-reimbursement@memova-automation-skills"
NEW = "company-query-preview@memova-company-query-preview"
NAMES = {"feishu-reimburse-from-files","process-feishu-reimbursements",
         "employee-reimbursement","company-reimburse"}
KEYWORDS = re.compile(r"reimburs|报销|expense.claim",re.I)
SAFE = re.compile(r"[a-z0-9_-]{1,80}",re.I)

def config(path):
    if not path.is_file():
        return {},{},True
    try:
        raw=path.read_text(encoding="utf-8")
        if tomllib:
            data=tomllib.loads(raw)
            plugins={k:v.get("enabled") for k,v in data.get("plugins",{}).items()}
            rules=data.get("skills",{}).get("config",[])
        else:
            # Read simple Codex-generated sections on Python 3.9/3.10.
            plugins,rules={},[]
            for section,body in re.findall(r'(?ms)^\s*(\[+[^\n]+?\]+)\s*?\n(.*?)(?=^\s*\[|\Z)',raw):
                enabled=re.search(r'(?m)^\s*enabled\s*=\s*(true|false)\s*(?:#.*)?$',body)
                state=enabled[1]=="true" if enabled else None
                if section=="[[skills.config]]":
                    item=re.search(r'(?m)^\s*path\s*=\s*"([^"]+)"',body)
                    if item: rules.append({"path":item[1],"enabled":state})
                else:
                    match=re.fullmatch(r'\[plugins\."([^"]+)"\]',section)
                    if match: plugins[match[1]]=state
        disabled={Path(i["path"]).expanduser().resolve() for i in rules if i.get("path") and i.get("enabled") is False}
        return plugins,disabled,True
    except (OSError,ValueError,AttributeError,TypeError,RuntimeError):
        return {},set(),False

def inventory(workspace,home=None,codex=None,current=None):
    home=home or Path.home()
    codex=codex or Path(os.environ.get("CODEX_HOME",home/".codex")).expanduser()
    current=(current or Path(__file__).resolve().parents[1]).resolve()
    plugins,disabled,ok=config(codex/"config.toml")
    findings=[]
    incomplete=[] if ok else ["config"]
    seen=set()
    def add(folder,source,configured=None,version=None):
        try:
            md=folder/"SKILL.md"
            if not md.is_file(): return
            actual=md.resolve(strict=True)
            if actual in seen or actual.parent==current: return
            with md.open("rb") as stream:
                head=stream.read(4096).decode("utf-8","ignore").split("\n---",1)[0]
            match=re.search(r'(?m)^name:\s*["\x27]?([\w-]+)',head)
            name=match[1] if match else folder.name
            if name not in NAMES and not KEYWORDS.search(folder.name+" "+head): return
            # Adjacent reporting/financial skills are not employee submission entries.
            if name not in NAMES and not (re.search("提交|申请|submit|claim",head,re.I) or KEYWORDS.search(folder.name)): return
            if name not in NAMES and re.search("月度|台账|代办|薪资|monthly|payroll|finance",head+" "+folder.name,re.I) and not re.search(r"本人垫付|提交报销|employee reimbursement",head,re.I):
                return
            seen.add(actual)
            if actual in disabled or actual.parent in disabled or configured is False:
                status="disabled"
            elif source=="plugin":
                status="enabled" if configured is True else "cache_unconfirmed"
            else:
                status="present" if ok else "unconfirmed"
            findings.append(dict(source=source,name=name if SAFE.fullmatch(name) else "custom",
                                 status=status,version=version))
        except (OSError,RuntimeError):
            incomplete.append("manifest")
    roots=[(codex/"skills","user"),(home/".agents/skills","user")]
    if home==Path.home(): roots.append((Path("/etc/codex/skills"),"admin"))
    for base in (workspace.resolve(),*workspace.resolve().parents):
        if base in (home,home.parent,Path(base.anchor)): break
        roots.extend([(base/".agents/skills","project"),(base/".codex/skills","project")])
        if (base/".git").exists(): break
    for root,source in roots:
        if not root.is_dir(): continue
        try:
            for folder in root.iterdir():
                if not folder.name.startswith("."): add(folder,source)
        except OSError: incomplete.append(source)
    cache=codex/"plugins/cache"
    # Other installable plugins may expose a reimbursement skill under a neutral package name.
    for pid in set([OLD,NEW]+[i for i in plugins if "@" in i]):
        name,sep,market=pid.partition("@")
        if not sep or not SAFE.fullmatch(name) or not SAFE.fullmatch(market): continue
        root=cache/market/name
        try:
            dirs=[p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"[0-9][\w.+-]*",p.name)] if root.is_dir() else []
            if not dirs and plugins.get(pid) is True and (pid in (OLD,NEW) or KEYWORDS.search(pid)):
                incomplete.append("plugin_files")
            for version in dirs:
                active=plugins.get(pid)
                if len(dirs)>1 and active is True: active=None
                for skill in (version/"skills").glob("*"):
                    # Policy Q&A and product lookup mention expenses but do not process claims.
                    if pid==NEW and skill.name in {"company-query","company-guides","company-query-setup"}: continue
                    if pid in (OLD,NEW) or KEYWORDS.search(pid) or KEYWORDS.search(skill.name) or skill.name in NAMES:
                        add(skill,"plugin",active,version.name)
        except OSError: incomplete.append("plugin")
    conflict=any(x["status"] not in ("disabled",) for x in findings)
    return {"entries":sorted(findings,key=lambda i:(i["source"],i["name"],str(i["version"]))),
            "incomplete":sorted(set(incomplete)),
            "use_explicit_entry":bool(conflict or incomplete),
            "action":"keep_existing","advice":"只使用本次选定的新版入口，先核实未完成单据" if conflict or incomplete else "继续当前流程"}

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace",type=Path,default=Path.cwd())
    print(json.dumps(inventory(parser.parse_args().workspace),ensure_ascii=False))
