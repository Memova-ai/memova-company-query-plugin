#!/usr/bin/env bash
# Install only the 2.0 preview. Leave the default marketplace and sign-in settings alone.
set -euo pipefail
market=memova-company-query-preview
repo=Memova-ai/memova-company-query-plugin
command -v codex >/dev/null || { echo '请先安装 Codex 命令行组件。'; exit 1; }
command -v python3 >/dev/null || { echo '需要 Python 3.9 或更新版本。'; exit 1; }
state="$(codex plugin marketplace list --json | python3 -c '
import sys,json,os,re
from pathlib import Path
rows=[i for i in json.load(sys.stdin)["marketplaces"] if i["name"]==sys.argv[1]]
if not rows: print("new")
else:
    src=rows[0]["marketplaceSource"]
    cfg=(Path(os.environ.get("CODEX_HOME",Path.home()/".codex")).expanduser()/"config.toml").read_text(encoding="utf-8")
    section=re.search(r"(?ms)^\[marketplaces\."+re.escape(sys.argv[1])+r"\]\s*(.*?)(?=^\[|\Z)",cfg)
    correct_ref=section and re.search(r"(?m)^ref\s*=\s*\"preview-v2\"\s*$",section.group(1))
    if len(rows)!=1 or src["sourceType"]!="git" or src["source"].removesuffix(".git")!="https://github.com/"+sys.argv[2] or not correct_ref:
        sys.exit("已有其他来源的同名测试市场，保留原设置。")
    print("known")
' "$market" "$repo")"
if [ "$state" = new ]; then
  codex plugin marketplace add "$repo" --ref preview-v2
else
  codex plugin marketplace upgrade "$market"
fi
codex plugin add "company-query-preview@$market"
codex plugin list --marketplace "$market" --json | python3 -c '
import json,sys
rows=json.load(sys.stdin)["installed"]
if not any(r["pluginId"]=="company-query-preview@memova-company-query-preview" and r["enabled"] and r["version"]=="2.0.0-beta.6" for r in rows):
    sys.exit("未检测到预期测试版本，请检查安装结果。")
'
echo '请新开对话，选择「公司查询 2.0 测试版」。原版入口保持不变。'
