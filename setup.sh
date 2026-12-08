#!/usr/bin/env bash
# Memova 公司查询：一键安装 / 修复。重复运行也安全。
# 用法（在终端里运行，不要让 Codex 代为执行）：
#   bash <(curl -fsSL https://raw.githubusercontent.com/Memova-ai/memova-company-query-plugin/main/setup.sh)
set -uo pipefail

MKT=memova-company-query-plugin
REPO=Memova-ai/memova-company-query-plugin
PLUGIN=company-query
SERVER=company-query

say()  { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
fail() { printf '\n  \033[31m✗ %s\033[0m\n\n' "$*"; exit 1; }

logged_in() {
  # `codex mcp list` 表格里 company-query 这一行的 Auth 列为 OAuth 即已登录
  codex mcp list 2>/dev/null | awk -v s="$SERVER" '$1==s {print}' | grep -q 'OAuth$\|OAuth *$'
}

say "1/4 检查 Codex"
command -v codex >/dev/null 2>&1 || fail "找不到 codex 命令。请先安装 Codex（终端里能运行 codex --version），再重新运行本脚本。"
ok "$(codex --version 2>/dev/null | head -1)"

say "2/4 安装或更新插件"
if codex plugin marketplace list 2>/dev/null | awk '{print $1}' | grep -qx "$MKT"; then
  codex plugin marketplace upgrade >/dev/null 2>&1 || true
  ok "插件来源已更新"
else
  codex plugin marketplace add "$REPO" >/dev/null 2>&1 || fail "添加插件来源失败，请检查网络能否访问 github.com 后重试。"
  ok "插件来源已添加"
fi
codex plugin add "$PLUGIN@$MKT" >/dev/null 2>&1 || fail "安装插件失败，请把这个窗口截图发给管理员。"
ok "插件已安装为最新版"
codex mcp list 2>/dev/null | awk -v s="$SERVER" '$1==s' | grep -q . || fail "插件装好了，但没看到 $SERVER 服务。请把这个窗口截图发给管理员。"

# 登录凭证改存为文件（~/.codex/.credentials.json），不用 macOS 钥匙串。
# 远程操控的 Mac 上，Codex 读不到钥匙串里的凭证，会表现为「登录成功但对话里没有工具」。
CFG="${CODEX_HOME:-$HOME/.codex}/config.toml"
mkdir -p "$(dirname "$CFG")"; touch "$CFG"
if grep -qE '^[[:space:]]*mcp_oauth_credentials_store[[:space:]]*=' "$CFG"; then
  sed -i.bak -E 's/^[[:space:]]*mcp_oauth_credentials_store[[:space:]]*=.*/mcp_oauth_credentials_store = "file"/' "$CFG"
else
  cp "$CFG" "$CFG.bak"
  { printf 'mcp_oauth_credentials_store = "file"\n'; cat "$CFG.bak"; } > "$CFG"
fi
ok "登录凭证改为文件保存（原配置备份在 config.toml.bak）"

say "3/4 公司账号登录"
echo "  马上会打开浏览器：请用你的 @memova.ai 公司邮箱登录，30 分钟内完成。"
echo "  如果弹出「允许读取基本资料」，点「接受」。"
codex mcp login "$SERVER" || true
if logged_in; then
  ok "登录成功"
else
  fail "没有登录成功。常见原因：用了不在试用名单里的邮箱，或者浏览器页面超过 30 分钟才完成。请重新运行本脚本；还不行就截图浏览器页面发给管理员。"
fi

say "4/4 最后一步（必须做）"
cat <<'EOF'
  公司查询的工具只会出现在「登录之后新开」的对话里，之前开着的对话用不了。
  1. 完全退出 Codex App（在 Codex 窗口按 ⌘Q），再重新打开；
  2. 新开一个对话，问一句试试：生产环境现在后端跑的是哪个版本？

  能看到它调用公司查询并给出带链接的回答，就全部完成了。
  以后正常使用不需要再登录；如果哪天又说「没有工具」，重新运行本脚本即可。
EOF
