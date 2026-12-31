"""Offline first-run simulations. No employee data, real browser, or remote actions."""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import test_permissions as existing
import test_multi_app as base
import doctor
import onboard
import install_setup
import permissions
import provision
import approval_api


def groups(users=(), bots=()):
    return {"user": list(users), "tenant": list(bots)}


class Console(existing.Employee, unittest.TestCase):
    connection = base.MultiApp.connection
    preview = base.MultiApp.preview

    def setUp(self):
        base.MultiApp.setUp(self)
        self.start()
        self.enabled = list(doctor.SCOPES)
        self.granted = list(self.enabled)
        self.bot = []
        self.job = self.home / self.app
        self.job.mkdir(mode=0o700)
        self.change = None
        self.writes = []
        self.events = []
        self.page_data = dict(url="https://open.feishu.cn/app/" + self.app + "/auth",
                              manager=True, company_and_user_match=True, state="inspect",
                              complete=True, other_changes=False, audience_unchanged=True,
                              version="1.0.9", available=groups(doctor.SCOPES,
                              [permissions.BOT_FILE, permissions.BOT_READ]),
                              selected=groups(), staged=groups())
        self.page_data["session"] = self.step(initial=True)["session"]

    def cli(self, cmd, **kw):
        if "--dry-run" not in cmd:
            if "--file" in cmd:
                self.assertIn(permissions.BOT_FILE, self.bot)
            if "/open-apis/approval/v4/instances/preview" in cmd:
                self.assertIn(permissions.BOT_READ, self.bot)
            self.assertNotIn("--yes", cmd)
        return super().cli(cmd, **kw)

    def step(self, initial=False, reserve=False, **changes):
        page = dict(self.page_data, live=groups(self.enabled, self.bot))
        page.update(changes)
        argv = ["onboard.py"]
        if self.change:
            argv.extend(["--authorized-change", self.change])
        if reserve:
            argv.extend(["--reserve-at", str(self.job)])
        data = {} if initial else {"page": page}
        with patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO(json.dumps(data))), \
                redirect_stdout(io.StringIO()) as output:
            rc = onboard.main()
        result = json.loads(output.getvalue())
        self.events.append(result["action"])
        self.assertEqual(rc, 2 if result["action"] == "stop" else 0)
        return result

    def draft(self):
        # Simulate the application owner's explicit approval of this specific change.
        proposal = self.step()
        self.assertEqual(proposal["action"], "request_change_confirmation")
        self.assertEqual(proposal["version"], "1.0.10")
        self.assertNotIn(onboard.BROAD, proposal["missing"]["tenant"])
        self.change = proposal["change"]
        self.page_data["state"] = "staging"
        for _ in range(3):
            action = self.step()
            if action["action"] == "create_version":
                break
            self.assertEqual(action["action"], "select_missing")
            kind = action["identity"]
            self.page_data["selected"][kind] = action["scopes"]
            saved = self.step()
            self.assertEqual(saved["action"], "apply_selection")
            self.page_data["staged"][kind] = saved["selection"][kind]
            self.page_data["selected"] = groups()
        self.assertEqual(action["action"], "create_version")
        self.page_data.update(state="draft", release_page=True, diff_verified=True,
                              draft_version=proposal["version"], draft_reason=proposal["reason"],
                              unsent=True, url=self.page_data["url"].replace("/auth", "/version"))
        self.assertEqual(self.step()["action"], "submit_for_review")
        return proposal["missing"]

    def publish(self, review=True):
        changes = self.draft()
        self.assertEqual(self.step(reserve=True)["action"], "submit_once")
        self.writes.append(changes)
        self.assertEqual(self.step(reserve=True)["action"], "verify_release")
        if review:
            self.page_data.update(state="pending", unsent=False)
            for _ in range(2):
                self.assertEqual(self.step()["action"], "wait_for_review")
            self.assertFalse(self.store)
        self.page_data.update(state="effective", version="1.0.10", staged=groups())
        self.assertEqual(self.step()["action"], "verify_release")
        self.enabled += changes["user"]
        self.bot += changes["tenant"]
        self.assertEqual(len(self.writes), 1)
        return changes

    def finish_preview(self):
        self.assertEqual(self.step()["action"], "resume_checks")
        result = self.preview()
        self.assertEqual((result["stage"], result["attachments"], result["nodes"]),
                         ("仅预览，未提交", 3, 1))
        self.assertEqual(len(self.store), 3)
        self.assertEqual(self.routes, [self.app])
        self.assertFalse(list(self.home.rglob("*.attempt")))
        self.assertEqual(len(result["confirmation"]), 64)

    def test_already_configured_employee(self):
        self.bot = [permissions.BOT_FILE, permissions.BOT_READ]
        self.finish_preview()
        self.assertEqual(self.writes, [])

    def test_missing_bot_only_review_and_resume(self):
        changes = self.publish()
        self.assertEqual(changes, groups([], [permissions.BOT_FILE, permissions.BOT_READ]))
        self.finish_preview()
        self.assertNotIn("personal_login", self.events)

    def test_both_missing_one_release_then_one_consent(self):
        self.enabled = list(doctor.SCOPES[1:])
        self.granted = self.enabled.copy()
        self.assertEqual(self.publish(), groups(doctor.SCOPES[:1], onboard.REQUIRED["tenant"]))
        self.assertEqual(self.step()["action"], "personal_login")
        self.granted = list(doctor.SCOPES)
        self.finish_preview()

    def test_initial_cli_login_after_application_enablement(self):
        self.signed = False
        self.enabled, self.granted = [], []
        self.page_data["session"] = self.step(initial=True)["session"]
        self.assertEqual(self.step()["action"], "verify_personal_identity")
        self.page_data.update(operator_key="b"*64)
        self.page_data["session"] = self.step(initial=True)["session"]
        self.assertEqual(self.publish(review=False), groups(doctor.SCOPES, onboard.REQUIRED["tenant"]))
        self.assertEqual(self.step()["action"], "personal_login")
        self.signed = True
        self.granted = list(doctor.SCOPES)
        self.assertEqual(self.step()["action"], "stop")
        self.change = None
        self.page_data["session"] = self.step(initial=True)["session"]
        self.finish_preview()

    def test_history_discovery_without_write_scope(self):
        self.enabled = self.granted = list(doctor.SCOPES[:2])
        with redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(approval_api.Stop, "user_scope"):
                provision.provision(from_feishu=True)
            provision.provision(from_feishu=True, history_only=True)
        self.assertTrue(self.path.is_file())
        self.assertFalse(self.store)

    def test_prior_broader_coverage_and_no_automatic_expansion(self):
        self.bot = [onboard.BROAD]
        self.assertEqual(self.step()["action"], "resume_checks")
        self.bot = [permissions.BOT_READ]
        self.assertEqual(self.step()["missing"], groups([], [permissions.BOT_FILE]))
        self.bot = [permissions.BOT_FILE]
        self.assertEqual(self.step()["missing"], groups([], [permissions.BOT_READ]))
        self.assertEqual(self.step(available=groups([], [onboard.BROAD]))["action"], "stop")

    def test_pending_and_rejected_no_reapply(self):
        self.assertEqual(self.step(state="pending")["action"], "wait_for_review")
        self.assertEqual(self.step(manager=False)["action"], "owner_handoff")
        for state in ("unknown", "rejected", "activating", "submitted"):
            self.assertEqual(self.step(state=state)["action"], "verify_release")
        self.assertFalse(self.store)
        self.assertFalse(self.writes)

    def test_no_implicit_authorization_or_scope_injection(self):
        for changes in [dict(state="staging"), dict(state="draft"), dict(complete=False),
                        dict(company_and_user_match=False), dict(other_changes=True),
                        dict(audience_unchanged=False), dict(version="1.beta"),
                        dict(url="https://open.feishu.cn.invalid/app/cli_demo204/auth"),
                        dict(url="https://open.feishu.cn/app/cli_another/auth"),
                        dict(staged=groups([], [permissions.BOT_FILE])),
                        dict(selected=groups([], [onboard.BROAD]))]:
            self.assertEqual(self.step(**changes)["action"], "stop", changes)
        self.change = self.step()["change"]
        self.assertEqual(self.step(state="staging", selected=groups([], [onboard.BROAD]))["action"], "stop")
        self.assertEqual(self.step(state="staging", version="1.0.8")["action"], "stop")

    def test_release_cannot_include_other_work(self):
        self.draft()
        for change in [dict(staged=groups()), dict(diff_verified=False), dict(unsent=False),
                       dict(draft_version="2.0.0"), dict(draft_reason="其他"),
                       dict(audience_unchanged=False), dict(other_changes=True),
                       dict(staged=groups(["approval:task:write"], onboard.REQUIRED["tenant"]))]:
            self.assertEqual(self.step(reserve=True, **change)["action"], "stop")
        self.assertEqual(list(self.job.iterdir()), [])

    def test_wrong_app_or_tenant_during_release(self):
        self.draft()
        self.app = "cli_demo205"
        self.assertEqual(self.step(reserve=True)["action"], "stop")
        self.app = "cli_demo204"
        self.tenant_key = "another"
        self.assertEqual(self.step(reserve=True)["action"], "stop")
        self.assertEqual(list(self.job.iterdir()), [])

    def test_published_scope_conflicts_with_bound_cli(self):
        action = self.step(live=groups(doctor.SCOPES[:1], []))
        self.assertEqual(action, dict(action="verify_release", state="scope_disagreement"))
        self.assertFalse(self.writes)

    def test_refuse_unrelated_application_permissions(self):
        self.change = self.step()["change"]
        bad = groups([], [permissions.BOT_FILE, "approval:task:write"])
        self.assertEqual(self.step(state="staging", staged=bad)["action"], "stop")
        self.assertEqual(self.step(state="staging", selected=bad)["action"], "stop")

    def installation(self, phase="begin", **data):
        payload = {}
        if phase == "finish":
            page = dict(self.page_data, live=groups(self.enabled, self.bot))
            page.update(data)
            payload["page"] = page
        with patch.object(sys, "argv", ["install_setup.py", phase]), \
                patch.object(sys, "stdin", io.StringIO(json.dumps(payload))), \
                redirect_stdout(io.StringIO()) as stream:
            rc = install_setup.main()
        response = json.loads(stream.getvalue())
        self.assertNotIn(self.app, str(response))
        self.assertEqual(rc, 2 if response["action"] == "stop" else 0)
        return response["action"]

    def test_installation_incomplete_never_marked_ready(self):
        for changes, expected in [
                ({"state": "pending"}, "wait_for_review"),
                ({"state": "rejected"}, "verify_release"),
                ({"state": "effective"}, "verify_release"),
                ({"session": "invalid"}, "stop"),
                ({"manager": False}, "owner_handoff"),
                ({"other_changes": True}, "stop")]:
            self.assertEqual(self.installation("finish", **changes), expected)
        self.assertFalse(install_setup.marker().exists())
        self.assertFalse(self.store)

    def test_installation_recheck_invalidates_for_changed_environment(self):
        self.bot = list(onboard.REQUIRED["tenant"])
        self.assertEqual(self.installation("finish"), "ready")
        self.assertEqual(self.installation(), "ready")
        marker = install_setup.marker()
        self.assertEqual(len(marker.read_text()), 64)
        self.assertNotIn(self.app, marker.read_text())
        self.assertFalse(self.store)
        self.assertEqual(self.requests, 0)
        self.assertEqual(self.routes, [])
        self.app = "cli_demo999"
        self.assertEqual(self.installation(), "inspect_console")
        self.app = "cli_demo204"
        self.granted = self.enabled[:2]
        self.assertEqual(self.installation(), "inspect_console")
        self.granted = self.enabled.copy()
        with patch.object(install_setup.time, "time", return_value=marker.stat().st_mtime+31*86400):
            self.assertEqual(self.installation(), "inspect_console")
        self.tenant_key = "foreign"
        self.assertEqual(self.installation(), "stop")

    def test_installation_live_scope_check_mandatory(self):
        self.bot = list(onboard.REQUIRED["tenant"])
        self.granted = []
        self.assertEqual(self.installation("finish"), "personal_login")
        self.assertFalse(self.path.exists())
        self.granted = self.enabled.copy()
        with patch.object(doctor, "check", return_value={"issues": ["schema"]}):
            self.assertEqual(self.installation("finish"), "stop")
        self.assertFalse(install_setup.marker().exists())

    def test_installation_only_missing_cli(self):
        with patch.object(base.cli_path, "locate", return_value=None), \
                patch.object(install_setup.install_cli, "install") as install:
            self.assertEqual(self.installation(), "inspect_console")
            install.assert_called_once_with()
        with patch.object(base.cli_path, "bind", side_effect=base.cli_path.ProfileMismatch("app_config_required")):
            self.assertEqual(self.installation(), "stop")
        self.assertFalse(self.store)

    def test_first_expense_after_install_and_admin_review(self):
        self.first_expense("review")

    def test_first_expense_after_install_and_personal_oauth(self):
        self.first_expense("oauth")

    def test_first_expense_after_install_existing_scopes(self):
        self.first_expense("existing")

    def test_full_offline_dialog_permission_review_preview_confirm_and_readback(self):
        self.first_expense("deferred")

    def first_expense(self, mode):
        import subprocess
        import time
        import workflow
        import form
        import history

        # No CLI or network is available in this fixture. Intercept the create
        # boundary as well as the response, and let the real verification run.
        commands = []
        operator = "ou_" + self.app
        def isolated(cmd, **kw):
            if (cmd[0] != "offline" or "login" in cmd or "open" in cmd
                    or any(x.startswith(("http:", "https:", "feishu:")) for x in cmd)):
                self.no_ui()
            if "--yes" in cmd:
                self.assertTrue(confirmed)
                self.assertEqual(cmd[-9:], ["approval", "instances", "create", "--as",
                                             "user", "--yes", "--json", "--data", "-"])
                commands.append(json.loads(kw["input"]))
                data = dict(instance_code="TEST-ONLY")
            elif "--instance-code" in cmd:
                rows = json.loads(commands[0]["form"])
                rows[3]["value"] = [operator]
                rows[4]["value"] = ["https://lf1-approval-sign.feishucdn.com/"+code+"?demo"
                                    for code in rows[4]["value"]]
                data = dict(instance_code="TEST-ONLY", definition_code=self.code,
                            definition_name=form.NAME, user_id=operator, reverted=False,
                            status="PENDING", start_time=int(time.time()*1000), form=rows)
            else:
                return self.cli(cmd, **kw)
            return subprocess.CompletedProcess(cmd, 0, json.dumps(dict(data=data)).encode(), b"")

        def run(action, *args):
            argv = ["workflow.py", action, "--job", str(self.job), *args]
            with patch.object(sys, "argv", argv), patch.object(sys, "stdin", io.StringIO(json.dumps(self.m))), \
                    redirect_stdout(io.StringIO()) as output:
                workflow.main()
            return json.loads(output.getvalue())

        self.use(patch.object(subprocess, "run", side_effect=isolated))
        confirmed = False
        self.m = {k:v for k,v in self.m.items() if k != "test_only"}
        if mode == "deferred":
            with redirect_stdout(io.StringIO()):
                provision.provision(from_feishu=True, history_only=True)
        else:
            if mode == "oauth":
                self.signed = False
                self.enabled, self.granted = [], []
                self.page_data.update(operator_key="b"*64)
            if mode == "existing":
                self.bot = list(onboard.REQUIRED["tenant"])
            self.assertEqual(self.installation(), "inspect_console")
            self.page_data["session"] = self.step(initial=True)["session"]
            if mode != "existing":
                self.publish()
            if mode == "oauth":
                self.assertEqual(self.installation("finish"), "personal_login")
                self.signed = True
                self.granted = list(doctor.SCOPES)
                self.change = None
                self.page_data["session"] = self.step(initial=True)["session"]
            self.assertEqual(self.installation("finish"), "ready")
            self.assertEqual((self.requests, self.routes, commands), (0, [], []))
            self.assertEqual(self.installation(), "ready")
            self.job = self.home / "first-expense"
            self.job.mkdir(mode=0o700)
            self.assertEqual(len(self.writes), int(mode != "existing"))
        for module in (workflow, doctor):
            self.use(patch.object(module, "POLICY", base.policy.read()))
        for module in (form, history):
            self.use(patch.object(module, "CODE", self.code))
        self.use(patch.object(workflow, "ORG", base.policy.read()["organization"]))
        check = run("check")
        self.assertEqual(check["checked"], 0)
        self.assertEqual(check["setup_checked"], mode != "deferred")
        if mode == "deferred":
            self.publish()
            self.assertEqual(self.step()["action"], "resume_checks")
            self.assertEqual(run("check")["checked"], 0)
        self.use(patch.object(onboard, "decision", side_effect=AssertionError("repeated setup")))
        self.use(patch.object(provision, "provision", side_effect=AssertionError("repeated setup")))
        result = run("preview")
        self.assertEqual((result["source"], result["channel"]), ("preview", "feishu_api"))
        self.assertEqual(result["nodes"], 1)
        self.assertEqual(result["attachments"], 3)
        self.assertEqual(commands, [])
        with self.assertRaises(approval_api.Stop):
            run("submit-confirmed", "--confirmation", self.change or "0"*64)
        self.assertEqual(commands, [])
        confirmed = True
        submitted = run("submit-confirmed", "--confirmation", result["confirmation"])
        self.assertEqual((submitted["source"], submitted["channel"], submitted["verified"]),
                         ("created", "feishu_api", True))
        self.assertEqual(submitted["instance"], "TEST-ONLY")
        resumed = run("resume")
        self.assertEqual((resumed["source"], resumed["channel"], resumed["verified"]),
                         ("resume", "feishu_api", True))
        self.assertEqual(resumed["instance"], submitted["instance"])
        self.assertEqual(submitted["attachments"], 3)
        self.assertEqual(len(self.store), 3)
        with self.assertRaises(approval_api.Stop):
            run("submit-confirmed", "--confirmation", result["confirmation"])
        self.assertEqual(len(commands), 1)
