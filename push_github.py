import argparse, base64, os, shutil, subprocess, ctypes, sys
from ctypes import wintypes

parser = argparse.ArgumentParser(description="Sync Life Hub OS update/ mirror to GitHub")
parser.add_argument("--version", default="", help="Optional SemVer tag to create and push (e.g. 2.84.0)")
parser.add_argument("--message", default="", help="Optional git commit message")
cli_args = parser.parse_args()

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))

# Pre-push Gate: block push if any unit test or Python 3.11 annotation check fails
print("[Pre-push Gate] Running automated unittest suite...")
gate_res = subprocess.run(
    [sys.executable, "-m", "unittest", "discover", "-s", os.path.join(ROOT_DIR, "tests"), "-v"],
    cwd=ROOT_DIR,
)
if gate_res.returncode != 0:
    print("[BLOCKED] Pre-push Gate failed! Fix failing tests before pushing to GitHub.")
    sys.exit(gate_res.returncode)

repo_dir = os.path.join(ROOT_DIR, ".git_mirror")
update_dir = os.path.join(ROOT_DIR, "update")
git_exe = (
    os.environ.get("GIT_EXE", "").strip()
    or shutil.which("git")
    or r"C:\Users\Admin\.gemini\tools\mingit\cmd\git.exe"
)

# Read token from Windows Credential Manager
class CREDENTIAL(ctypes.Structure):
    _fields_ = [
        ('Flags', wintypes.DWORD),
        ('Type', wintypes.DWORD),
        ('TargetName', wintypes.LPWSTR),
        ('Comment', wintypes.LPWSTR),
        ('LastWritten', wintypes.FILETIME),
        ('CredentialBlobSize', wintypes.DWORD),
        ('CredentialBlob', ctypes.POINTER(ctypes.c_byte)),
        ('Persist', wintypes.DWORD),
        ('AttributeCount', wintypes.DWORD),
        ('Attributes', ctypes.c_void_p),
        ('TargetAlias', wintypes.LPWSTR),
        ('UserName', wintypes.LPWSTR),
    ]

Advapi32 = ctypes.WinDLL('Advapi32.dll')
p_cred = ctypes.POINTER(CREDENTIAL)()
res = Advapi32.CredReadW('git:https://alansurgust@github.com', 1, 0, ctypes.byref(p_cred))
if not res:
    print("Cannot read credentials from Windows Credential Manager")
    exit(1)

raw = ctypes.string_at(p_cred.contents.CredentialBlob, p_cred.contents.CredentialBlobSize)
token = raw.decode('utf-16le', errors='ignore').strip() or raw.decode('utf-8', errors='ignore').strip()
Advapi32.CredFree(p_cred)
remote_url = "https://github.com/alansurgust/life-hub.git"

# Pass PAT via git environment http.extraheader (never embed PAT in CLI args or .git/config)
basic_auth = base64.b64encode(f"alansurgust:{token}".encode("utf-8")).decode("ascii")
git_env = os.environ.copy()
git_env["GIT_TERMINAL_PROMPT"] = "0"
git_env["GIT_CONFIG_COUNT"] = "1"
git_env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
git_env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {basic_auth}"


def _is_sensitive_or_excluded(filename: str, rel_root: str) -> bool:
    fl = filename.lower()
    if "__pycache__" in rel_root:
        return True
    return (
        fl.startswith(".env")
        or fl == ".github_token"
        or fl.endswith(".key")
        or fl.endswith(".pem")
        or fl.endswith(".p12")
        or fl.endswith(".pfx")
        or fl.endswith(".db")
        or fl.endswith(".db-wal")
        or fl.endswith(".db-shm")
        or fl.endswith(".bak")
        or ".bak" in fl
    )


if not os.path.exists(os.path.join(repo_dir, ".git")):
    os.makedirs(repo_dir, exist_ok=True)
    subprocess.run([git_exe, "clone", "--branch", "main", remote_url, repo_dir], check=True, env=git_env)
else:
    # Ensure stored origin URL never retains an embedded PAT
    subprocess.run([git_exe, "-C", repo_dir, "remote", "set-url", "origin", remote_url], check=False, env=git_env)

subprocess.run([git_exe, "-C", repo_dir, "config", "user.name", "alansurgust"], check=True, env=git_env)
subprocess.run([git_exe, "-C", repo_dir, "config", "user.email", "nguyentuan23062306@gmail.com"], check=True, env=git_env)

# Pull latest remote changes first
pull_res = subprocess.run([git_exe, "-C", repo_dir, "pull", "--rebase", remote_url, "main"], env=git_env)
if pull_res.returncode != 0:
    subprocess.run([git_exe, "-C", repo_dir, "rebase", "--abort"], check=False, env=git_env)
    print("[ERROR] git pull --rebase failed; aborted rebase cleanly.")
    sys.exit(pull_res.returncode)

# Mirror files and deletions from D:\app\finance\update into scratch repo
for root, dirs, files in os.walk(repo_dir):
    if '.git' in root:
        continue
    rel_root = os.path.relpath(root, repo_dir)
    for f in files:
        if _is_sensitive_or_excluded(f, root):
            try:
                os.remove(os.path.join(root, f))
            except Exception:
                pass
            continue
        rel_f = os.path.join(rel_root, f) if rel_root != "." else f
        src_f = os.path.join(update_dir, rel_f)
        if not os.path.exists(src_f):
            dest_f = os.path.join(root, f)
            try:
                os.remove(dest_f)
                print(f"Removed deleted file from repo: {rel_f}")
            except Exception:
                pass

# Copy all files from D:\app\finance\update into scratch repo
for root, dirs, files in os.walk(update_dir):
    rel_path = os.path.relpath(root, update_dir)
    dest_dir = os.path.join(repo_dir, rel_path) if rel_path != "." else repo_dir
    os.makedirs(dest_dir, exist_ok=True)
    for f in files:
        if _is_sensitive_or_excluded(f, root):
            continue
        src_file = os.path.join(root, f)
        dest_file = os.path.join(dest_dir, f)
        shutil.copy2(src_file, dest_file)

subprocess.run([git_exe, "-C", repo_dir, "add", "-A"], check=True, env=git_env)
status = subprocess.run([git_exe, "-C", repo_dir, "status", "--porcelain"], capture_output=True, text=True, check=True, env=git_env)

commit_msg = cli_args.message.strip() or (
    f"release: v{cli_args.version.lstrip('v')}" if cli_args.version.strip() else "update: sync changes from D:\\life hub"
)
if status.stdout.strip():
    subprocess.run([git_exe, "-C", repo_dir, "commit", "-m", commit_msg], check=True, env=git_env)

# Push to remote
push_res = subprocess.run([git_exe, "-C", repo_dir, "push", remote_url, "main"], env=git_env)
if push_res.returncode == 0:
    print("[OK] Da tu dong dong bo va push len GitHub thanh cong!")
else:
    # Try one pull rebase and push again
    re_pull = subprocess.run([git_exe, "-C", repo_dir, "pull", "--rebase", remote_url, "main"], env=git_env)
    if re_pull.returncode != 0:
        subprocess.run([git_exe, "-C", repo_dir, "rebase", "--abort"], check=False, env=git_env)
        print("[ERROR] Retry pull --rebase failed; aborted rebase cleanly.")
        sys.exit(re_pull.returncode)
    subprocess.run([git_exe, "-C", repo_dir, "push", remote_url, "main"], check=True, env=git_env)
    print("[OK] Da rebase va push len GitHub thanh cong!")

if cli_args.version.strip():
    tag_name = f"v{cli_args.version.strip().lstrip('v')}"
    subprocess.run([git_exe, "-C", repo_dir, "tag", "-f", tag_name], check=True, env=git_env)
    subprocess.run([git_exe, "-C", repo_dir, "push", "-f", remote_url, tag_name], check=True, env=git_env)
    print(f"[OK] Da tao va push git tag {tag_name}!")
