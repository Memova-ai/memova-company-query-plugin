#!/usr/bin/env bash
# Upgrade only this marketplace. Do not change existing OAuth storage or logins.
set -euo pipefail
market=memova-company-query-plugin
repo=Memova-ai/memova-company-query-plugin
command -v codex >/dev/null || { echo '请先安装 Codex 命令行组件。'; exit 1; }
command -v python3 >/dev/null || { echo '需要 Python 3.9 或更新版本。'; exit 1; }
state="$(codex plugin marketplace list --json | python3 -c '
import json,sys,os,re
from pathlib import Path
rows=[i for i in json.load(sys.stdin)["marketplaces"] if i["name"]==sys.argv[1]]
if not rows: print("new")
else:
    src=rows[0]["marketplaceSource"]
    cfg=(Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).expanduser()/"config.toml").read_text(encoding="utf-8")
    section=re.search(r"(?ms)^\[marketplaces\."+re.escape(sys.argv[1])+r"\]\s*(.*?)(?=^\[|\Z)",cfg)
    if len(rows)!=1 or src["sourceType"]!="git" or src["source"].removesuffix(".git")!="https://github.com/"+sys.argv[2] or not section:
        sys.exit("已有其他来源的同名市场，保留原设置。")
    if re.search(r"(?m)^ref\s*=",section.group(1)) and not re.search(r"(?m)^ref\s*=\s*\"main\"\s*$",section.group(1)):
        sys.exit("当前市场固定到其他版本，保留原设置。")
    print("known")
' "$market" "$repo")"
if [ "$state" = new ]; then
  codex plugin marketplace add "$repo"
else
  codex plugin marketplace upgrade "$market"
fi
codex plugin add "company-query@$market"
codex plugin list --marketplace "$market" --json | python3 -c '
import json,sys
rows=json.load(sys.stdin)["installed"]
if not any(r["pluginId"]=="company-query@memova-company-query-plugin" and r["enabled"] and r["version"]=="2.0.0" for r in rows):
    sys.exit("未检测到预期正式版本，请检查安装结果。")
'
echo '请新开对话，选择「公司查询」。产品查询和飞书报销分别按需登录。'
