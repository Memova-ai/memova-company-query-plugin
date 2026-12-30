"""First-use simulation: distinct employee / developer / admin actions, no live grants."""
import json
import subprocess
from unittest.mock import patch
import unittest
import test_multi_app as base
import permissions as perm
import console_step
import cli_path
import doctor
import approval_api as api


class Employee:
    def start(self):
        self.app="cli_demo204"
        self.granted=list(doctor.SCOPES[:2])
        self.enabled=list(doctor.SCOPES[:2])
        self.signed=True
        self.requests=0

    def cli(self,cmd,**kw):
        def result(data):
            return subprocess.CompletedProcess(cmd,0,json.dumps(data).encode(),b"")
        if "auth" in cmd and "scopes" in cmd:
            return result(dict(appId=self.app,brand="feishu",tokenType="user",
                               count=len(self.enabled),userScopes=self.enabled))
        if "auth" in cmd and "check" in cmd:
            missing=sorted(set(cmd[cmd.index("--scope")+1].split())-set(self.granted))
            return result(dict(ok=not missing,granted=self.granted,missing=missing))
        if "auth" in cmd and "status" in cmd and not self.signed:
            return result(dict(appId=self.app,brand="feishu",identities=dict(
                user=dict(verified=False),bot=dict(verified=True))))
        if "--file" in cmd and "--dry-run" not in cmd:
            self.requests+=1
            if self.fault=="second" and self.requests==2:
                return result(dict(ok=False,error=dict(code=99991672,
                    permission_violations=[dict(subject=perm.BOT_READ)])))
        return base.MultiApp.cli(self,cmd,**kw)

    def plan(self,**kw):
        cli_path.bind()
        return perm.inspect(console=True,**kw)

    def page(self,plan,**kw):
        state=dict(url=plan["target"],manager=True,company_and_user_match=True,pending=False,
                   session=plan["session"],identity="user",other_changes=False,
                   selected=[],enabled=self.enabled)
        state.update(kw)
        return console_step.next_step(plan,state)


class FirstRun(Employee,unittest.TestCase):
    setUpBase=base.MultiApp.setUp
    connection=base.MultiApp.connection
    preview=base.MultiApp.preview

    def setUp(self):
        self.setUpBase()
        self.start()

    def test_personal_login_after_real_scope_check(self):
        self.enabled=list(doctor.SCOPES)
        self.assertEqual(self.plan()["action"],"personal_login")
        self.assertEqual(self.plan(mode="history")["action"],"continue_checks")
        self.granted=list(doctor.SCOPES)
        self.assertEqual(self.plan()["action"],"continue_checks")

    def test_first_use_missing_scope_to_preview(self):
        self.signed=False
        plan=self.plan()
        self.assertFalse(self.store)
        self.assertFalse(plan["company_verified"])
        self.assertEqual(plan["missing"],["approval:instance:write"])
        self.assertEqual(self.page(plan),"select_missing")
        self.assertEqual(self.page(plan,selected=plan["missing"]),"request_final_confirmation")
        self.assertEqual(self.page(plan,pending=True),"wait_for_review")
        self.assertEqual(self.plan()["action"],"prepare_console")
        self.enabled+=plan["missing"]  # simulated admin approval
        self.assertEqual(self.page(plan),"recheck")
        self.assertEqual(self.plan()["action"],"personal_login")
        self.signed=True
        self.granted=list(doctor.SCOPES)  # simulated employee consent
        self.assertEqual(self.plan()["action"],"continue_checks")
        self.assertEqual(self.preview()["attachments"],3)
        self.assertEqual(self.routes,[self.app])
        self.assertFalse(list(self.home.rglob("*.attempt")))

    def test_without_management_rights(self):
        plan=self.plan()
        self.assertEqual(self.page(plan,manager=False),"owner_handoff")
        self.assertNotIn(self.app,plan["request"])
        self.assertFalse(self.store)

    def test_foreign_tenant(self):
        self.tenant_key="outside"
        with self.assertRaisesRegex(doctor.Issue,"tenant_mismatch"):
            self.plan()

    def test_wrong_app_or_page(self):
        plan=self.plan()
        for bad in (dict(url="https://open.feishu.cn.invalid/"),dict(company_and_user_match=False),
                    dict(other_changes=True),dict(selected=["other"]),dict(session="new"),
                    dict(url=plan["target"].replace(self.app,"cli_others"))):
            self.assertEqual(self.page(plan,**bad),"stop")
        self.app="cli_changed"
        with self.assertRaisesRegex(doctor.Issue,"app_changed"):
            self.plan(expected=plan["session"])

    def test_no_broad_bot_grant(self):
        for scope in (None,"approval:approval","contact:read"):
            result=self.plan(denied="upload",bot_scope=scope)
            self.assertEqual(result["action"],"owner_review")
            self.assertNotIn("target",result)
        scoped=self.plan(denied="preview",bot_scope=perm.BOT_READ)
        self.assertEqual(self.page(scoped),"select_identity")
        self.assertEqual(self.page(scoped,identity="tenant"),"select_missing")

    def test_partial_upload_denied_then_resume(self):
        self.granted=list(doctor.SCOPES)
        self.fault="second"
        with self.assertRaisesRegex(api.Stop,"bot_permission upload approval:approval:readonly"):
            self.preview()
        self.assertEqual(len(self.store),1)
        plan=self.plan(denied="upload",bot_scope=perm.BOT_READ)
        self.assertEqual(plan["identity"],"tenant")
        self.assertEqual(self.page(plan,identity="tenant",selected=[perm.BOT_READ]),"request_final_confirmation")
        self.fault=""
        with self.assertRaisesRegex(api.Stop,"禁止批量重传"):
            self.preview()
        self.assertEqual(self.preview("--after-permission")["attachments"],3)
        self.assertEqual((len(self.store),self.requests),(3,4))

    def test_retry_bounded(self):
        self.granted=list(doctor.SCOPES)
        self.fault="upload"
        with self.assertRaisesRegex(api.Stop,"bot_permission"):
            self.preview()
        with self.assertRaisesRegex(api.Stop,"已重试仍被拒"):
            self.preview("--after-permission")
        with self.assertRaisesRegex(api.Stop,"已重试"):
            self.preview("--after-permission")
        self.assertEqual(self.requests,2)

    def test_preview_denied_no_reupload(self):
        self.granted=list(doctor.SCOPES)
        self.fault="preview"
        with self.assertRaisesRegex(api.Stop,"bot_permission preview"):
            self.preview()
        self.assertEqual(self.requests,3)
        self.fault=""
        self.assertEqual(self.preview()["nodes"],1)
        self.assertEqual(self.requests,3)

    def test_unknown_result_stays_blocked(self):
        self.granted=list(doctor.SCOPES)
        self.fault="bad_download"
        with self.assertRaisesRegex(api.Stop,"回验未通过"):
            self.preview()
        with self.assertRaisesRegex(api.Stop,"禁止批量重传"):
            self.preview("--after-permission")
        self.assertEqual(self.requests,1)

    def test_attachment_permission_is_preferred_then_resume(self):
        self.granted=list(doctor.SCOPES)
        old=self.cli
        def denied(cmd,**kw):
            if "--file" in cmd and "--dry-run" not in cmd:
                error=dict(code=99991672,permission_violations=[
                    dict(type="action_scope_required",subject=x)
                    for x in ("approval:approval","approval:instance.file")])
                return subprocess.CompletedProcess(cmd,1,b"",json.dumps(dict(ok=False,error=error)).encode())
            return old(cmd,**kw)
        with patch.object(subprocess,"run",side_effect=denied):
            with self.assertRaisesRegex(api.Stop,"99991672 bot_permission upload approval:instance.file") as exc:
                self.preview()
        self.assertNotIn("approval:approval",str(exc.exception))
        self.assertFalse(self.store)
        plan=self.plan(denied="upload",bot_scope=perm.BOT_FILE)
        self.assertEqual(plan["missing"],["approval:instance.file"])
        self.assertEqual(plan["identity"],"tenant")
        self.assertEqual(self.page(plan,identity="tenant",selected=plan["missing"]),"request_final_confirmation")
        self.assertEqual(self.page(plan,identity="tenant",selected=["approval:approval"]),"stop")
        self.assertEqual(self.page(plan,identity="tenant",manager=False),"owner_handoff")
        self.assertEqual(self.preview("--after-permission")["attachments"],3)
        self.assertEqual(self.requests,3)
        self.assertFalse(list(self.home.rglob("*.attempt")))

    def test_attachment_scope_is_not_a_preview_grant(self):
        self.assertEqual(self.plan(denied="preview",bot_scope=perm.BOT_FILE)["action"],"owner_review")
        plan=self.plan(denied="upload",bot_scope=perm.BOT_FILE)
        self.assertEqual(self.page(dict(plan,operation="preview"),identity="tenant"),"stop")
        self.assertEqual(self.page(dict(plan,company_verified=False),identity="tenant"),"stop")

    def test_exact_attachment_hint_only(self):
        msg="One of the following scopes is required: [approval:instance.file, approval:approval]"
        self.assertEqual(api.scope_hint(dict(msg=msg),"upload")," "+perm.BOT_FILE)
        self.assertEqual(api.scope_hint(dict(error=dict(message=msg)),"preview"),"")
        for value in ("approval:approval","approval:instance.file:write","approval:instance.files",
                      "approval:instance.file_other","?q=approval:instance.file"):
            self.assertEqual(api.scope_hint(dict(msg=value),"upload"),"")
        self.assertEqual(api.scope_hint(dict(error=dict(helps=[dict(url=msg)])),"upload"),"")
        self.assertEqual(api.scope_hint(dict(msg=msg,error=dict(permission_violations=[
            dict(subject="approval:approval")])),"upload"),"")

    def test_upgrade_existing_app_stays_ready_without_grant(self):
        import company_policy as policy
        import provision
        self.granted=list(doctor.SCOPES)
        original=policy.encode(dict(json.loads(self.config),allowed_apps=[base.digest(self.app.encode())]))
        self.path.write_bytes(original)
        with patch.object(provision,"LEGACY_PROFILE_PIN",policy.fingerprint(original)), \
             patch.object(perm,"inspect",side_effect=AssertionError("no application needed")):
            self.assertEqual(self.preview()["attachments"],3)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(self.routes,[self.app])
        self.assertEqual(policy.read(app_hint=cli_path.binding()),"listed")
        self.assertNotIn("allowed_apps",policy.read())

    def test_default_and_bound_app_disagree_before_upload(self):
        self.granted=list(doctor.SCOPES)
        self.default_app="cli_another"
        with self.assertRaisesRegex(api.Stop,"profile_mismatch"):
            self.preview()
        self.assertEqual(self.requests,0)
        self.assertFalse(self.store)

    def test_explicit_profile_is_another_employee(self):
        self.granted=list(doctor.SCOPES)
        self.default_uid="ou_stranger"
        with self.assertRaisesRegex(api.Stop,"app_changed"):
            self.preview()
        self.assertEqual(self.requests,0)

    def test_default_changed_after_first_upload(self):
        self.granted=list(doctor.SCOPES)
        original=self.cli
        def change(cmd,**kw):
            response=original(cmd,**kw)
            if self.store:
                self.default_app="cli_other"
            return response
        with patch.object(subprocess,"run",side_effect=change):
            with self.assertRaisesRegex(api.Stop,"app_changed"):
                self.preview()
        self.assertEqual(len(self.store),1)

    def test_raw_denial_opens_only_minimum_plan_then_reuses_batch(self):
        self.granted=list(doctor.SCOPES)
        original=self.cli
        def deny(cmd,**kw):
            if "--file" in cmd and "--dry-run" not in cmd and len(self.store)==1:
                out=dict(code=99991672,msg="requires [approval:approval, approval:instance.file]",
                         error={"log_id":"SENSITIVE_TEST_LOG"})
                return subprocess.CompletedProcess(cmd,0,json.dumps(out).encode(),b"")
            return original(cmd,**kw)
        with patch.object(subprocess,"run",side_effect=deny):
            with self.assertRaises(api.PermissionDenied) as exc:
                self.preview()
        plan=exc.exception.plan
        self.assertEqual(plan["action"],"prepare_console")
        self.assertEqual(plan["missing"],[perm.BOT_FILE])
        self.assertEqual(plan["legacy_app"],"unknown")
        self.assertNotIn("SENSITIVE_TEST_LOG",str(plan))
        self.assertNotIn("approval:approval",str(plan))
        self.assertEqual(self.page(plan,identity="tenant",pending=True),"wait_for_review")
        self.assertEqual(self.page(plan,identity="tenant",enabled=[perm.BOT_FILE]),"recheck")
        self.assertEqual(len(self.store),1)
        self.assertEqual(self.preview("--after-permission")["attachments"],3)
        self.assertEqual(len(self.store),3)
        self.assertFalse(list(self.home.rglob("*.attempt")))

    def test_denial_cannot_apply_for_changed_profile(self):
        self.granted=list(doctor.SCOPES)
        self.fault="upload"
        original=self.cli
        def change(cmd,**kw):
            response=original(cmd,**kw)
            if self.requests:
                self.default_app="cli_other"
            return response
        with patch.object(subprocess,"run",side_effect=change):
            with self.assertRaises(api.PermissionDenied) as exc:
                self.preview()
        self.assertEqual(exc.exception.plan,dict(action="stop",issue="app_changed"))

    def test_do_not_reapply_for_unknown_or_broad_scope(self):
        self.granted=list(doctor.SCOPES)
        self.fault="upload"
        with self.assertRaises(api.PermissionDenied) as exc:
            self.preview()
        self.assertEqual(exc.exception.plan["action"],"owner_review")
        self.assertNotIn("target",exc.exception.plan)
        self.assertFalse(self.store)

    def test_conflicting_success_is_not_safe_to_retry(self):
        self.granted=list(doctor.SCOPES)
        original=self.cli
        def inconsistent(cmd,**kw):
            if "--file" in cmd and "--dry-run" not in cmd:
                out=dict(ok=True,code=99991672,msg="approval:instance.file")
                return subprocess.CompletedProcess(cmd,0,json.dumps(out).encode(),b"")
            return original(cmd,**kw)
        with patch.object(subprocess,"run",side_effect=inconsistent):
            with self.assertRaises(api.Stop) as exc:
                self.preview()
        self.assertNotIsInstance(exc.exception,api.PermissionDenied)
        self.assertFalse(list(self.home.rglob("*.denied")))
        with self.assertRaisesRegex(api.Stop,"禁止批量重传"):
            self.preview("--after-permission")

    def test_existing_grant_investigate_release_instead_of_reapplying(self):
        plan=self.plan(denied="upload",bot_scope=perm.BOT_FILE)
        self.assertEqual(self.page(plan,identity="tenant",enabled=["approval:approval"]),"verify_release")
        self.assertEqual(self.page(plan,identity="tenant",enabled=["approval:approval"],
                                   selected=[perm.BOT_FILE]),"stop")

    def test_resume_flag_does_not_upload_a_fresh_batch(self):
        self.granted=list(doctor.SCOPES)
        with self.assertRaisesRegex(api.Stop,"没有原单明确拒绝记录"):
            self.preview("--after-permission")
        self.assertEqual(self.requests,0)
