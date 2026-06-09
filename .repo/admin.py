#!/usr/bin/env python3

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional


ROOT = Path(__file__).resolve().parents[2]
BARE_DIR = ROOT / ".bare"
META_FILE = ROOT / ".repo-layout.json"
DEFAULT_LAYOUT = {
    "version": 1,
    "default_branch": "main",
    "main_dir": "main",
    "branch_dir_rule": "slash_to_underscore",
}
INIT_WHITELIST = {"repo", ".repo-layout.json", ".gitignore"}
ROOT_LAUNCHER = """#!/usr/bin/env python3

import runpy
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent / "main" / ".repo" / "admin.py"
if not SCRIPT.exists():
    print(f"Missing tracked repo admin script: {SCRIPT}", file=sys.stderr)
    raise SystemExit(1)

runpy.run_path(str(SCRIPT), run_name="__main__")
"""


def die(message: str, code: int = 1) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(code)


def run(cmd, *, cwd=None, check=True, capture=True):
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            check=check,
            text=True,
            capture_output=capture,
        )
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        stdout = (exc.stdout or "").strip()
        message = stderr or stdout or str(exc)
        die(message, exc.returncode or 1)


def run_git(args, *, check=True):
    return run(["git", "--git-dir", str(BARE_DIR), *args], check=check)


def load_layout():
    if not META_FILE.exists():
        return DEFAULT_LAYOUT.copy()
    return json.loads(META_FILE.read_text())


def save_layout(layout):
    META_FILE.write_text(json.dumps(layout, indent=2) + "\n")


def branch_to_dir(branch: str) -> str:
    layout = load_layout()
    if branch == layout["default_branch"]:
        return layout["main_dir"]
    return branch.replace("/", "_")


def relative_path(path: Path) -> str:
    return os.path.relpath(path, ROOT)


def parse_worktrees():
    if not BARE_DIR.exists():
        return []
    result = run_git(["worktree", "list", "--porcelain"])
    entries = []
    entry = {}
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            if entry:
                if entry.get("path") != BARE_DIR.resolve():
                    entries.append(entry)
                entry = {}
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            entry["path"] = Path(value).resolve()
        elif key == "branch":
            entry["branch"] = value.removeprefix("refs/heads/")
        elif key == "HEAD":
            entry["head"] = value
        elif key == "detached":
            entry["detached"] = True
    if entry and entry.get("path") != BARE_DIR.resolve():
        entries.append(entry)
    return entries


def worktree_by_branch(branch: str):
    for entry in parse_worktrees():
        if entry.get("branch") == branch:
            return entry
    return None


def worktree_by_dir_name(dir_name: str):
    target = (ROOT / dir_name).resolve()
    for entry in parse_worktrees():
        if entry["path"] == target:
            return entry
    return None


def branch_exists(branch: str) -> bool:
    result = run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], check=False)
    return result.returncode == 0


def ensure_initialized():
    if not BARE_DIR.exists():
        die("Repository is not initialized. Run `./repo init` first.")


def ensure_init_clean():
    result = run(["git", "status", "--porcelain=v1", "--untracked-files=all"], cwd=ROOT)
    disallowed = []
    for line in result.stdout.splitlines():
        path = line[3:]
        if path not in INIT_WHITELIST:
            disallowed.append(line)
    if disallowed:
        die(
            "Repository must be clean before init. Non-management changes found:\n"
            + "\n".join(disallowed)
        )


def tracked_paths():
    result = run(["git", "ls-files", "-z"], cwd=ROOT)
    items = [p for p in result.stdout.split("\0") if p]
    return [ROOT / item for item in items]


def prune_empty_parents(path: Path):
    current = path.parent
    while current != ROOT:
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent


def cleanup_old_root_paths(paths):
    for path in sorted(paths, key=lambda item: len(item.parts), reverse=True):
        if not path.exists() and not path.is_symlink():
            continue
        if path.name in INIT_WHITELIST:
            continue
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        prune_empty_parents(path)


def write_git_pointer():
    (ROOT / ".git").write_text("gitdir: ./.bare\n")


def write_root_launcher():
    launcher = ROOT / "repo"
    launcher.write_text(ROOT_LAUNCHER)
    launcher.chmod(0o755)


def create_main_worktree():
    layout = load_layout()
    main_dir = ROOT / layout["main_dir"]
    if main_dir.exists():
        return
    run_git(["worktree", "add", relative_path(main_dir), layout["default_branch"]])


def init_repo():
    if BARE_DIR.exists():
        die("Repository is already initialized.")
    git_dir = ROOT / ".git"
    if not git_dir.exists() or not git_dir.is_dir():
        die("Expected a standard .git directory before init.")

    ensure_init_clean()
    paths = tracked_paths()
    shutil.move(str(git_dir), str(BARE_DIR))
    run_git(["config", "core.bare", "true"])
    run_git(["config", "--unset-all", "core.worktree"], check=False)
    write_git_pointer()
    save_layout(DEFAULT_LAYOUT.copy())
    create_main_worktree()
    cleanup_old_root_paths(paths)
    write_root_launcher()
    print(f"Initialized bare root at {BARE_DIR}")
    print(f"Main worktree is available at {ROOT / load_layout()['main_dir']}")


def resolve_target(token: Optional[str]):
    layout = load_layout()
    if token is None:
        branch = layout["default_branch"]
        entry = worktree_by_branch(branch)
        if not entry:
            die(f"No worktree found for {branch}")
        return entry

    entry = worktree_by_branch(token)
    if entry:
        return entry
    entry = worktree_by_dir_name(token)
    if entry:
        return entry

    mapped = branch_to_dir(token)
    entry = worktree_by_dir_name(mapped)
    if entry:
        return entry
    die(f"Unable to resolve target `{token}` to a branch or managed directory.")


def checkout_branch(branch: str):
    ensure_initialized()
    entry = worktree_by_branch(branch)
    if entry:
        print(entry["path"])
        return

    dir_name = branch_to_dir(branch)
    target_dir = ROOT / dir_name
    if target_dir.exists() and not (target_dir / ".git").exists():
        die(f"Target directory already exists and is not a managed worktree: {target_dir}")

    layout = load_layout()
    base_branch = layout["default_branch"]
    existing = worktree_by_dir_name(dir_name)
    if existing and existing.get("branch") != branch:
        die(f"Directory `{dir_name}` is already bound to branch `{existing.get('branch')}`.")

    if branch_exists(branch):
        run_git(["worktree", "add", relative_path(target_dir), branch])
    else:
        run_git(["worktree", "add", "-b", branch, relative_path(target_dir), base_branch])
    print(target_dir)


def list_worktrees():
    ensure_initialized()
    entries = parse_worktrees()
    for entry in sorted(entries, key=lambda item: item["path"].name):
        branch = entry.get("branch", "(detached)")
        print(f"{branch}\t{entry['path'].name}")


def status_target(token: Optional[str]):
    ensure_initialized()
    entry = resolve_target(token)
    result = run(["git", "-C", str(entry["path"]), "status", "--short", "--branch"], check=True)
    sys.stdout.write(result.stdout)


def path_for_branch(branch: str):
    ensure_initialized()
    entry = worktree_by_branch(branch)
    if entry:
        print(entry["path"])
        return
    print(ROOT / branch_to_dir(branch))


def remove_target(token: str):
    ensure_initialized()
    entry = resolve_target(token)
    layout = load_layout()
    if entry.get("branch") == layout["default_branch"]:
        die("Refusing to remove the main worktree.")
    run_git(["worktree", "remove", str(entry["path"])])
    print(f"Removed worktree {entry['path']}")


def usage():
    print(
        "Usage:\n"
        "  ./repo init\n"
        "  ./repo checkout <branch>\n"
        "  ./repo status [branch|dir]\n"
        "  ./repo list\n"
        "  ./repo remove <branch|dir>\n"
        "  ./repo path <branch>\n"
    )


def main():
    if len(sys.argv) < 2:
        usage()
        raise SystemExit(1)

    cmd = sys.argv[1]
    if cmd == "init":
        init_repo()
    elif cmd == "checkout":
        if len(sys.argv) != 3:
            die("Usage: ./repo checkout <branch>")
        checkout_branch(sys.argv[2])
    elif cmd == "status":
        token = sys.argv[2] if len(sys.argv) > 2 else None
        status_target(token)
    elif cmd == "list":
        list_worktrees()
    elif cmd == "remove":
        if len(sys.argv) != 3:
            die("Usage: ./repo remove <branch|dir>")
        remove_target(sys.argv[2])
    elif cmd == "path":
        if len(sys.argv) != 3:
            die("Usage: ./repo path <branch>")
        path_for_branch(sys.argv[2])
    else:
        usage()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
