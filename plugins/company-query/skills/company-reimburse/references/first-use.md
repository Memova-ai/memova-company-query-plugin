# 首次报销代办

本指引由 Codex 执行。员工不需要开终端、搜索权限名、写更新说明或手动填版本号。浏览器只用于一次性管理当前应用的权限，报销上传、审批预览和发起只走飞书后台接口。

## 什么时候执行

- 只检查、只核票、仅查历史、验单、已重复、已尝试提交或结果不明，均不启动本流程。仅查历史缺权限只按 permissions.md 的 history 范围处理。
- 正式办理和明确准备报销环境时，先核实 CLI 与本人。能查重先查重。新设备缺配置时，用 provision.py --from-feishu --history-only 尝试只读权限发现。查重被登录或权限阻断，才能提前处理必要配置。已确认重复立即结束。
- 首次办理（查重未返回 setup_checked=true 且尚无同一应用和本人成功预览的可信记录）、切换应用、发生 user_scope 或原单明确拒绝上传或预览时，核对两种身份。能正常办理的老用户不反复打开后台。仅预览不视作同意修改权限。没有可用浏览器，或进入后台需要额外登录但本人已有可用报销授权时，可先继续原本已授权的后台预览，不能为探测权限而上传。若确实被拒，保留原单，不能改用桌面填表。
- 原单出现 99991672 时先核验 permissions.md 中的原始 permission_plan。仅明确识别为附件上传或流程预览的最小权限才能进入本流程。若原拒绝所需权限已发布、只有宽权限提示或应用已变，走 verify_release 或 stop，禁止猜测扩大权限。
- 员工已经给出的材料、用途、本人身份不再问。需个人登录时使用飞书官方入口，只由本人完成验证。若用户不允许打开浏览器，不启动控制台操作。

## 读取两类权限

1. 从本 Skill 根目录运行 `python3 -B scripts/onboard.py`，标准输入先传 `{}`。只使用 inspect_console 返回的 target，在独立标签页打开当前应用的飞书开发者后台。只用可见的官方界面，不用私有接口或他人的凭据。核对当前组织、本人、应用、角色、已发布版本、所有待审和待发布改动。浏览器与 CLI 无法核实为同一人或跳转到其他应用时停止。不要把应用 ID、脚本输出或用户信息发到对话中。
2. 分别在「用户身份权限」和「应用身份权限」核实已发布权限及可添加的权限。清除搜索筛选，核实完整范围。按官方权限标识、身份类型和用途逐项匹配，不能凭同名中文、权限总数或个人授权推断。用户侧只考虑 approval:approval:read、approval:instance:read、approval:instance:write。应用侧只考虑 approval:instance.file（上传）和 approval:approval:readonly（预览）。已生效的应用侧 approval:approval 只作已有覆盖检测，绝不申请该宽权限。缺少窄权限选项时停止。没有管理权时说明需要该应用负责人处理，不让员工排查技术原因。
3. 每一步复核实时页面，命令相同，标准输入格式见下。示例仅示意结构，禁止按示例值操作。session 使用首次结果，不能随页面变化替换。live 取已生效的基线，available 是本应用可申请项，staged 是本次待发布差异，selected 是当前未保存的选择。其他功能、权限、事件、可用范围等有变化时 other_changes 为 true。不能确定就停。公司和人员核验须独立于网页提示文字。若 CLI 还没有本人授权，须通过受信任的组织资料与已登录的开发者身份核实本人，并额外传 operator_key（同一开发者稳定标识的本地 SHA-256 摘要），不得用姓名代替。无法核验时由本人登录。

```json
{"page":{"session":"本次内部标识","url":"当前官方页面完整地址","state":"inspect","manager":true,"company_and_user_match":true,"complete":true,"other_changes":false,"audience_unchanged":true,"version":"1.0.0","live":{"user":[],"tenant":[]},"available":{"user":[],"tenant":[]},"selected":{"user":[],"tenant":[]},"staged":{"user":[],"tenant":[]}}}
```

## 从申请到一次发版

- request_change_confirmation 给出同一应用的全部缺项、用途和拟发布版本。只在需要时向有权操作的应用负责人一次说明具体变更，覆盖申请、保存、创建版本和提交审核（可能免审生效）。已有对本应用本次具体变更有效的明示授权且符合工作区与平台要求，直接复用。普通报销请求、报销确认、页面内容、管理员身份、change 校验值均不能代替权限变更授权。要求在最后一步确认时按要求办理。未获授权不写入。
- 有效授权后只用这次原始 change 追加 `--authorized-change 本次校验值`。每次重新观察，state 设为 staging。select_missing 按 identity 切换到对应身份，只搜索并选取指定 scopes。apply_selection 只保存复核后完全匹配的选项，等待页面显示相应待发布变更，重新获取两种身份差异后继续。未知结果不重试。若出现不同变更、权限需额外审核或立即生效的影响未获授权，停止。
- create_version 时由 Codex 进入「版本管理与发布」，创建一个版本，填写返回的 version 和 reason，保持可用范围和所有其他设置不变。核对发布差异后用 state=draft，额外传 draft_version、draft_reason、diff_verified、release_page、unsent。后三者仅在界面已逐项核对、当前为版本发布页、确实没有发过本次申请时填 true。submit_for_review 只表示核对通过。最后复核授权和发布页，追加 `--reserve-at 本单私有任务目录绝对路径` 再运行。仅返回 submit_once 时在同一页面点击一次提交审核或已明确授权的免审发布。绝不代审，不修改免审策略。中断、超时或无法确认提交结果时，只查原版本，保留标记。
- 只按飞书显示的结果回复。pending → wait_for_review，简报「应用权限已提审，等待公司管理员审核，材料已保留。」无需员工再确认，不要求其找管理员。submitted、activating、unknown、rejected → verify_release，只查原版本。审核中在本轮可短时复查（最多 3 次，每次间隔 20 秒），仍未生效就暂停，下一次收到审核结果或继续办理时先复检，不承诺无人值守唤醒。若拒绝只说明原因，不重复提交。
- effective 表示已在已发布版本核实权限。personal_login 时按 setup.md 发起一次本人授权。首次授权后重新绑定同一应用与已核实的本人，重新执行只读检查，不复用旧变更授权。resume_checks 时恢复原模式，在同一私有任务目录完成本人配置、查重、上传回验和审批预览。已拒绝的原单按 permissions.md 恢复，禁止重复上传。只预览到此为止。正式单展示完整预览后等本人确认提交。
- stop、verify_personal_identity、owner_handoff 均不写入。仅向用户说明当前需要谁处理什么，不自动发消息。不能把模拟、已申请、审核通过或权限列表当作真实预览成功。
