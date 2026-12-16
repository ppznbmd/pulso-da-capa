import json, os, subprocess, sys, tempfile, pathlib, shutil

HOOKS = pathlib.Path(__file__).resolve().parent
GUARD = HOOKS / "guard-destructive.py"
DOCS = HOOKS / "docs-reminder.py"

def guard(cmd):
    payload = json.dumps({"tool_name": "Bash", "cwd": "/tmp", "tool_input": {"command": cmd}})
    p = subprocess.run([sys.executable, str(GUARD)], input=payload, capture_output=True, text=True)
    return p.returncode, p.stderr.strip()

cases = [
    ("terraform " + "destroy", 2),
    ("terraform apply " + "-destroy -auto-approve", 2),
    ("terraform plan", 0),
    ("aws s3 rm s3://pulso-da-capa-data-123456789012/raw/g1/x.html", 2),
    ("aws s3 rm s3://pulso-da-capa-data-123456789012 --recursive", 2),
    ("aws s3 sync out/ s3://pulso-da-capa-data-123456789012/silver/x --delete", 2),
    ("aws s3api delete-objects --bucket pulso-da-capa-data-123456789012", 2),
    ("aws s3api delete-bucket --bucket pulso-da-capa-data-123456789012", 2),
    ("aws s3 mb s3://pulso-da-capa-data-123456789012", 0),
    ("aws s3 cp out/x s3://pulso-da-capa-data-123456789012/silver/x", 0),
    ("aws s3 ls s3://pulso-da-capa-data-123456789012/raw/", 0),
    ("aws s3 rm s3://other/tmp/x", 0),
    ("uv run python readers/status.py 24", 0),
]
fails = 0
for cmd, want in cases:
    code, err = guard(cmd)
    ok = code == want
    fails += not ok
    print(f"{'ok  ' if ok else 'FAIL'} exit={code} {cmd}")

repo = pathlib.Path(tempfile.mkdtemp())
subprocess.run(["git", "init", "-q"], cwd=repo)
(repo / "infra").mkdir(); (repo / "docs").mkdir(); (repo / "slots").mkdir()
(repo / "infra/main.tf").write_text("x")
(repo / "docs/architecture.html").write_text("x")
(repo / "slots/g1.py").write_text("x")
subprocess.run(["git", "add", "-A"], cwd=repo)
subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a", "commit", "-qm", "init"], cwd=repo)

env = dict(os.environ, XDG_CACHE_HOME=str(repo.parent / "cache"), CLAUDE_PROJECT_DIR=str(repo))
def docs():
    p = subprocess.run([sys.executable, str(DOCS)], input=json.dumps({"cwd": str(repo)}), capture_output=True, text=True, env=env)
    return p.stdout.strip(), p.returncode

(repo / "infra/main.tf").write_text("changed")
out1, _ = docs()
out2, _ = docs()
ok = bool(out1) and not out2
fails += not ok
print(f"{'ok  ' if ok else 'FAIL'} warns once: first={bool(out1)} second={bool(out2)} -> {out1}")

(repo / "docs/architecture.html").write_text("changed too")
out3, _ = docs()
ok = not out3
fails += not ok
print(f"{'ok  ' if ok else 'FAIL'} silent when architecture updated")

subprocess.run(["git", "checkout", "--", "."], cwd=repo)
(repo / "slots/g1.py").write_text("changed")
out4, _ = docs()
ok = not out4
fails += not ok
print(f"{'ok  ' if ok else 'FAIL'} silent for slots/")

shutil.rmtree(repo)
print("ALL PASS" if fails == 0 else f"{fails} FAILURES")
sys.exit(0 if fails == 0 else 1)
