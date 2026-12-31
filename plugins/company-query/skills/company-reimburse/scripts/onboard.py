"""Local planner for Codex driving the official Feishu developer console.

Page observations never provide authority. Only the caller, after checking the
operator's explicit approval, may pass --authorized-change. No browser/API writes.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path
import os
import subprocess
import sys
from urllib.parse import urlsplit

import cli_path
import doctor
import permissions

REQUIRED = {"user": doctor.SCOPES, "tenant": (permissions.BOT_FILE, permissions.BOT_READ)}
BROAD = "approval:approval"
REASON = "员工本人报销查重、附件上传、审批流程预览和本人确认后提交。仅补齐缺失权限，维持原可用范围。"


def require(ok, issue="unverified"):
    if not ok:
        raise doctor.Issue(issue)


def snapshot():
    cli_path.bind()
    status = permissions.inspect(mode="apply")
    app, brand, uid = cli_path.default_status()
    require(brand == "feishu" and cli_path.binding() == hashlib.sha256(app.encode()).hexdigest(),
            "app_changed")
    if status["company_verified"]:
        require(cli_path.bound_to(uid) and cli_path.current(), "app_changed")
    return dict(session=status["session"], signed=status["company_verified"],
                target="https://open.feishu.cn/app/" + app + "/auth",
                personal=status["action"], user_missing=status.get("missing", []))


def scope_pairs(groups):
    require(isinstance(groups, dict) and set(groups) == set(REQUIRED), "incomplete_scopes")
    pairs = set()
    for identity, values in groups.items():
        require(isinstance(values, list) and all(isinstance(v, str) and v for v in values)
                and len(values) == len(set(values)), "incomplete_scopes")
        pairs.update((identity, v) for v in values)
    return pairs


def grouped(pairs):
    return {kind: [s for s in required if (kind, s) in pairs]
            for kind, required in REQUIRED.items()}


def decision(now, page, authorized=None):
    if page is None:
        return dict(action="inspect_console", target=now["target"], session=now["session"])
    require(page["session"] == now["session"], "session_changed")
    u = urlsplit(page["url"])
    root = urlsplit(now["target"]).path.rsplit("/", 1)[0] + "/"
    require(u.scheme == "https" and u.netloc == "open.feishu.cn" and
            u.path.startswith(root) and re.fullmatch(r"[a-zA-Z0-9_/-]+", u.path)
            and page.get("company_and_user_match") is True, "wrong_console")
    state = page["state"]
    # Before initial OAuth a verified console operator is required. Bind the
    # proposed change to that same account, never to a display name alone.
    operator = page.get("operator_key", "")
    if not now["signed"] and not re.fullmatch(r"[0-9a-f]{64}", operator):
        return dict(action="verify_personal_identity")
    if state == "pending":
        return dict(action="wait_for_review")
    if state in ("rejected", "unknown", "submitted", "activating"):
        return dict(action="verify_release", state=state)
    require(state in ("inspect", "staging", "draft", "effective"), "unknown_state")
    require(page.get("complete") is True, "incomplete_scopes")
    enabled = scope_pairs(page["live"])
    required = {(k, s) for k, scopes in REQUIRED.items() for s in scopes}
    if ("tenant", BROAD) in enabled:
        required = {pair for pair in required if pair[0] != "tenant"}
    missing = required - enabled
    if not missing:
        require(state in ("inspect", "effective"), "recheck_live")
        if now["personal"] == "prepare_console":
            return dict(action="verify_release", state="scope_disagreement")
        if now["personal"] == "personal_login":
            return dict(action="personal_login", scopes=list(doctor.SCOPES))
        require(now["signed"] and now["personal"] == "continue_checks")
        return dict(action="resume_checks")
    if state == "effective":
        return dict(action="verify_release", state="incomplete_release")
    if page.get("manager") is not True:
        return dict(action="owner_handoff", missing=grouped(missing))
    require(page.get("other_changes") is False and page.get("audience_unchanged") is True,
            "unrelated_changes")
    if state == "inspect" and set(now["user_missing"]) != set(grouped(missing)["user"]):
        return dict(action="verify_release", state="scope_disagreement")
    require(set(now["user_missing"]) <= set(grouped(missing)["user"]), "scope_disagreement")
    require(missing <= scope_pairs(page["available"]), "scope_not_offered")
    # live is always the published baseline. A draft must never change the baseline.
    version = page["version"]
    require(re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", version),
            "unverified_version")
    prefix, patch = version.rsplit(".", 1)
    require(int(patch) < 999999, "unverified_version")
    release = prefix + "." + str(int(patch) + 1)
    changes = grouped(missing)
    change = hashlib.sha256(json.dumps([now["session"], operator, version, release, changes, REASON],
                                       sort_keys=True).encode()).hexdigest()
    result = dict(change=change, version=release, missing=changes, reason=REASON)
    staged = scope_pairs(page["staged"])
    selected = scope_pairs(page["selected"])
    require(staged.isdisjoint(selected) and (staged | selected) <= missing, "unexpected_scope")
    if state == "inspect":
        require(u.path.rstrip("/") == root + "auth", "wrong_console")
        require(not staged and not selected and authorized is None, "existing_draft")
        return dict(result, action="request_change_confirmation")
    require(authorized == change, "change_not_authorized")
    if state == "staging":
        require(u.path.rstrip("/") == root + "auth", "wrong_console")
        if selected:
            require(len({k for k, _ in selected}) == 1, "mixed_selection")
            return dict(result, action="apply_selection", selection=grouped(selected))
        remaining = grouped(missing - staged)
        for identity, scopes in remaining.items():
            if scopes:
                return dict(result, action="select_missing", identity=identity, scopes=scopes)
        return dict(result, action="create_version")
    require(state == "draft" and not selected and staged == missing and
            page["draft_version"] == release and page["draft_reason"] == REASON and
            page["diff_verified"] is True and page["unsent"] is True and
            page["release_page"] is True and u.path.rstrip("/") != root + "auth", "draft_mismatch")
    return dict(result, action="submit_for_review")


def reserve(result, job):
    """A repeated or ambiguous publish must be checked at Feishu, never clicked twice."""
    require(result["action"] == "submit_for_review", "not_ready")
    require(job and job.is_absolute() and job.resolve() == job and job.is_dir()
            and not job.is_symlink(), "private_job_required")
    if os.name == "posix":
        require(job.stat().st_uid == os.getuid() and not job.stat().st_mode & 0o077,
                "private_job_required")
    path = job / (".permission-" + result["change"] + ".sent")
    try:
        with path.open("xb"):
            pass
    except FileExistsError:
        return dict(action="verify_release", state="already_attempted")
    return dict(result, action="submit_once")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-change")
    parser.add_argument("--reserve-at", type=Path)
    args = parser.parse_args()
    try:
        data = json.load(sys.stdin)
        require(isinstance(data, dict) and set(data) <= {"page"})
        require(not args.authorized_change or re.fullmatch(r"[0-9a-f]{64}", args.authorized_change),
                "change_not_authorized")
        result = decision(snapshot(), data.get("page"), args.authorized_change)
        if args.reserve_at:
            result = reserve(result, args.reserve_at)
    except doctor.Issue as exc:
        result = dict(action="stop", issue=str(exc))
    except (OSError, TypeError, KeyError, ValueError, AttributeError, subprocess.SubprocessError):
        result = dict(action="stop", issue="unverified")
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result["action"] == "stop" else 0


if __name__ == "__main__":
    raise SystemExit(main())
