# 公司查询 2.0 测试版

本分支为 `preview-v2`，版本为 `2.0.0-beta.4`。正式版继续从 [main](https://github.com/Memova-ai/memova-company-query-plugin/tree/main) 安装。两个版本有各自的市场标识和插件名称。

## 把这句话发给 Codex

> 请安装 Memova-ai/memova-company-query-plugin 仓库 preview-v2 分支的「公司查询 2.0 测试版」。只安装 company-query-preview@memova-company-query-preview，保留正式版和已有登录。检查三个入口是否加载，不上传或提交报销。

在新对话中输入 @ 并选「公司查询 2.0 测试版」。未看到新版时重启 Codex 再试。测试时明确选择版本，同一笔单据不要在两个入口重复办理。

首次安装也可由 Codex 运行以下命令。已安装本测试市场时，只更新 memova-company-query-preview。不要刷新或替换正式市场。

```sh
codex plugin marketplace add Memova-ai/memova-company-query-plugin --ref preview-v2
codex plugin add company-query-preview@memova-company-query-preview
codex plugin list --marketplace memova-company-query-preview --json
```

## 本版能测试什么

| 发给测试版的问题 | 预期结果 |
| --- | --- |
| 今天产品更新了什么？ | 沿用原有产品查询，需要本人公司登录，产品问答会记录。 |
| 报销流程是什么？ | 仅从已授权管理知识、本人可用的公司 Space 引用资料，说明来源缺口。 |
| 帮我查 SharePoint 里的文档 | 本人委托查询尚未接通，当前不会调用共享连接或要求换号。 |
| 检查员工报销环境，只检查 | 仅查本地组件及飞书可用性，单独显示归档接入状态，不安装、不上传。 |
| 我要报销 | 准备环境并核对本人凭证。按需上传并预览，财务端就绪且核对无误后，等待本人确认。 |

测试版不读取、切换或断开其他业务的 SharePoint 账号。申请人与收款人取自飞书本人。仅限已接入独立财务端的同机试点，其他设备保留预览模式。确认后先核实暂存副本，发起一次，验单后归档。返回结果未知时只查单，归档中断时只续办。

## 升级和接入

使用本分支的 setup.sh 定向更新测试市场。将来新功能各自放在独立的 Skill 目录，单独声明可用身份、版本和故障行为。新增后台能力需经过权限测试。用户配置、凭证和测试数据不得进入插件。旧版回退前先确认仍符合现行账号隔离要求。

插件指引不等同于后台权限控制。公司文档查询与全员财务服务尚未部署。财务端独立配置，不随公共插件分发。共享会话不可用于个人受限查询。完成服务接入及两位不同权限员工的验收后再考虑正式发布。
