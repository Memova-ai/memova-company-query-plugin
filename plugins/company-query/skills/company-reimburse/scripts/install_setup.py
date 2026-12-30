"""Installation handoff. No receipt input, OAuth consent, API writes or live grants."""
import argparse
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import approval_api
import cli_path
import company_policy
import doctor
import install_cli
import onboard
import provision


def home():
    return Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()


def marker():
    return home() / ".company-query-preview-setup"


def private(path):
    return (path.is_absolute() and not path.is_symlink() and
            (os.name != "posix" or (path.stat().st_uid == os.getuid()
                                    and not path.stat().st_mode & 0o022)))


def key(uid, policy):
    # A hint to skip redundant console visits. Never authorizes a Feishu request.
    if not cli_path.binding() or not uid or not cli_path.bound_to(uid) or not policy:
        raise doctor.Issue("identity_mismatch")
    data = ["setup-v1", cli_path.VERSION, cli_path.binding(), uid,
            policy["tenant_sha256"], policy["approval_code"], onboard.REQUIRED]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def prepared(uid, policy):
    try:
        path = marker()
        return (private(path.parent) and path.is_file() and private(path)
                and path.stat().st_size == 64
                and 0 <= time.time() - path.stat().st_mtime < 30 * 86400
                and path.read_text(encoding="ascii") == key(uid, policy))
    except (OSError, UnicodeError, KeyError, doctor.Issue):
        return False


def save(value):
    path = marker()
    onboard.require(private(path.parent), "unsafe_home")
    if os.path.lexists(path):
        onboard.require(path.is_file() and private(path) and path.stat().st_size == 64
                        and all(c in "abcdef0123456789" for c in path.read_text("ascii")),
                        "existing_file_preserved")
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        temp = Path(folder) / "check"
        temp.write_text(value, encoding="ascii")
        temp.chmod(0o600)
        os.replace(temp, path)


def check_live(policy, expected):
    # Rebind to the original installation identity after any configuration step.
    report = doctor.check("apply", fresh=True)
    if report["issues"]:
        return dict(action="stop", issue=report["issues"][0])
    uid = approval_api.identity()["open_id"]
    current = onboard.snapshot()
    onboard.require(current == expected and current["signed"] and cli_path.bound_to(uid)
                    and company_policy.read() == policy, "app_changed")
    return dict(action="ready", untested=report["untested"])


def begin():
    if not cli_path.locate():
        install_cli.install()
    current = onboard.snapshot()
    if current["signed"] and current["personal"] == "continue_checks":
        policy = company_policy.read()
        if policy and prepared(approval_api.identity()["open_id"], policy):
            return check_live(policy, current)
    # Keep URLs, profile info and the session binding out of installer logs.
    return dict(action="inspect_console", signed=current["signed"])


def finish(page):
    current = onboard.snapshot()
    plan = onboard.decision(current, page)
    if plan["action"] != "resume_checks":
        return dict(action=plan["action"])
    with redirect_stdout(io.StringIO()):
        provision.provision(from_feishu=True)
    policy = company_policy.read()
    onboard.require(policy, "company_policy_missing")
    result = check_live(policy, current)
    if result["action"] == "ready":
        uid = approval_api.identity()["open_id"]
        onboard.require(cli_path.current(), "app_changed")
        save(key(uid, policy))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("begin", "finish"))
    args = parser.parse_args()
    try:
        if args.phase == "begin":
            result = begin()
        else:
            data = json.load(sys.stdin)
            onboard.require(isinstance(data, dict) and set(data) == {"page"}
                            and isinstance(data["page"], dict), "invalid_page")
            result = finish(data["page"])
    except (doctor.Issue, cli_path.ProfileMismatch) as exc:
        result = dict(action="stop", issue=str(exc))
    except (SystemExit, approval_api.Stop, OSError, ValueError, KeyError, TypeError,
            AttributeError, subprocess.SubprocessError):
        result = dict(action="stop", issue="setup_unverified")
    print(json.dumps(result, ensure_ascii=False))
    return 2 if result["action"] == "stop" else 0


if __name__ == "__main__":
    raise SystemExit(main())
