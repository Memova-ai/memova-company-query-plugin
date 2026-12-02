# Memova 公司查询 · Codex 插件

Memova 内部使用的 Codex 插件。用公司 Microsoft 账号登录后，可以在 Codex 里直接问：

- 某个功能的代码在哪里、怎么实现的
- 谁、什么时候改了什么
- 某个 Prompt 生产用的是哪版、最近改了什么
- 生产环境现在跑的是哪个版本，某个改动上线了没有

回答都会附上可以点开核对的依据。所有查询都是只读的。

本仓库只包含插件配置和查询方法说明，不含任何内部信息或凭证。数据访问由公司部署的 MCP 服务负责，登录后才能使用。

> 使用本插件时，你的提问和回答会被记录，用于改进查询效果。你在 Codex 里的其他对话不会被记录。

## 安装

```bash
codex plugin marketplace add Memova-ai/memova-company-query-plugin
codex plugin add company-query@memova-company-query-plugin
```

然后登录（会打开系统浏览器，用公司 Microsoft 账号登录；只有试用名单里的账号可以使用）：

```bash
codex mcp login company-query
```

**建议在自己的终端里运行这三条命令**，不要让 Codex 代你执行。Codex 代执行时会尝试用内置浏览器完成登录，容易出现 `js execution timed out` 超时，或者把登录链接复制错。

安装时可能看到两条警告，都可以忽略：`Operation not permitted`（Codex 沙盒不允许创建命令别名）和远程插件目录读取失败（ChatGPT 官方插件目录，和本插件无关）。确认安装成功：`codex mcp list` 里 `company-query` 显示已登录即可。装好后新开一个 Codex 对话再提问。
