"""Safe pre-push gate and Git push wrapper for Life Hub OS.

Runs static asset/JS checks and the isolated unit test suite before pushing
directly from the repository root (no deprecated `update/` or `.git_mirror/`).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))


def _isolated_test_env() -> dict[str, str]:
    env = os.environ.copy()
    env["SKIP_INITIAL_SEED"] = "1"
    env["TURSO_DATABASE_URL"] = ""
    env["TURSO_AUTH_TOKEN"] = ""
    return env


def run_pre_push_gates() -> int:
    print("[Pre-push Gate 1/2] Running scripts/check_assets.py ...")
    assets_res = subprocess.run(
        [sys.executable, os.path.join(ROOT_DIR, "scripts", "check_assets.py")],
        cwd=ROOT_DIR,
    )
    if assets_res.returncode != 0:
        print("[BLOCKED] Asset integrity gate failed.")
        return assets_res.returncode

    print("[Pre-push Gate 2/2] Running isolated unittest suite ...")
    test_res = subprocess.run(
        [
            sys.executable,
            "-m",
            "unittest",
            "discover",
            "-s",
            os.path.join(ROOT_DIR, "tests"),
            "-p",
            "test_*.py",
            "-v",
        ],
        cwd=ROOT_DIR,
        env=_isolated_test_env(),
    )
    if test_res.returncode != 0:
        print("[BLOCKED] Unit test gate failed! Fix failing tests before pushing.")
        return test_res.returncode
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run pre-push gates and push Life Hub OS directly from the root Git repo."
    )
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
    parser.add_argument("--branch", default="main", help="Target branch to push (default: main)")
    parser.add_argument("--version", default="", help="Optional SemVer tag to create & push without force (e.g. 3.6.0)")
    parser.add_argument("--dry-run", action="store_true", help="Run gates and print git status without pushing")
    args = parser.parse_args()

    gate_rc = run_pre_push_gates()
    if gate_rc != 0:
        return gate_rc

    git_exe = os.environ.get("GIT_EXE", "").strip() or shutil.which("git")
    if not git_exe:
        print("[ERROR] git executable not found in PATH.")
        return 1

    status = subprocess.run(
        [git_exe, "-C", ROOT_DIR, "status", "--short"],
        capture_output=True,
        text=True,
        check=True,
    )
    if status.stdout.strip():
        print("[INFO] Uncommitted changes detected in working tree:")
        print(status.stdout.rstrip())
        if not args.dry_run:
            print("[BLOCKED] Commit or stash local changes cleanly before pushing.")
            return 1

    if args.dry_run:
        print("[OK] Dry-run gates passed. No git push performed.")
        return 0

    push_res = subprocess.run([git_exe, "-C", ROOT_DIR, "push", args.remote, args.branch])
    if push_res.returncode != 0:
        return push_res.returncode

    if args.version.strip():
        tag_name = f"v{args.version.strip().lstrip('v')}"
        exists = subprocess.run(
            [git_exe, "-C", ROOT_DIR, "rev-parse", "-q", "--verify", f"refs/tags/{tag_name}"],
            capture_output=True,
            text=True,
        )
        if exists.returncode == 0:
            print(f"[BLOCKED] Tag {tag_name} already exists (force-pushing tags is disabled).")
            return 1
        subprocess.run(
            [git_exe, "-C", ROOT_DIR, "tag", "-a", tag_name, "-m", f"Release {tag_name}"],
            check=True,
        )
        subprocess.run([git_exe, "-C", ROOT_DIR, "push", args.remote, tag_name], check=True)
        print(f"[OK] Created and pushed tag {tag_name}.")

    print(f"[OK] Pushed {args.branch} to {args.remote} successfully.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
