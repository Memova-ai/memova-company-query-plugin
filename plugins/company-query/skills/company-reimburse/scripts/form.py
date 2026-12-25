"""Inspect a live Feishu definition once, without opening the app or creating an instance."""
import json
import subprocess
import cli_path
import sys

from company_policy import POLICY
CODE = POLICY.get("approval_code","")
NAME = "报销申请"
FIELDS = {"报销类别":"radioV2", "报销事由":"textarea", "报销明细":"fieldList",
          "收款人":"contact","附件（相关发票必须上传）":"attachmentV2"}
DETAIL = {"报销内容":"input","费用发生日期":"date","报销金额":"amount"}

def read():
    if not CODE: raise ValueError("公司配置未就绪")
    cmd = [cli_path.executable(),"approval","approvals","get","--as","user","--approval-code",CODE,"--json"]
    result = subprocess.run(cmd, capture_output=True, timeout=25, check=True)
    return json.loads(result.stdout)["data"]

def inspect(data):
    if data["approval_name"] != NAME:
        raise ValueError("表单名称不符")
    fields = json.loads(data["form"]) if isinstance(data["form"], str) else data["form"]
    def verify(items, expected):
        current = {x["name"]: x for x in items}
        if len(current) != len(items) or any(x.get("required") and x["name"] not in expected for x in items):
            raise ValueError("重名或新增必填字段")
        for k, kind in expected.items():
            if current[k].get("required") is not True:
                raise ValueError("必填规则变化")
            if current[k]["type"] != kind or current[k].get("visible") is False:
                raise ValueError("字段类型或可见性变化")
            if kind == "fieldList":
                verify(current[k]["children"], DETAIL)
        return current
    byname = verify(fields,FIELDS)
    if (byname["收款人"].get("option") or {}).get("multi") is not False or any(x["type"]=="account" for x in fields):
        raise ValueError("需要单人联系人表单")
    if any(n.get("need_approver") for n in data.get("node_list",[])):
        raise ValueError("需要指定审批人")
    choices = {}
    for key, entry in byname.items():
        if entry["type"] == "radioV2":
            opts = entry["option"]
            choices[key] = [o["text"] for o in opts if o.get("value")]
            if not opts or len(set(choices[key])) != len(opts):
                raise ValueError("选项缺失或重名")
    return {"form":NAME, "required":[x["name"] for x in fields if x.get("required")],
            "options": choices, "contact_count":1,
            "api_preview":True, "requires_final_confirmation":True, "stage":"只读，尚未填表"}

if __name__ == "__main__":
    try:
        print(json.dumps(inspect(read()),ensure_ascii=False))
    except (KeyError,TypeError,ValueError,OSError,subprocess.SubprocessError):
        sys.exit("无法核实表单或字段已变更。检查本人登录、组织、审批读取权限和表单定义，保留本地草稿。")
