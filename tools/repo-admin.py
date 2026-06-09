#!/usr/bin/env python3

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


DEFAULT_BRANCH = "main"
MAIN_DIR = "main"
LAYOUT_VERSION = 1
REMOVE_BRANCH_FLAG = "--delete-branch"
USAGE = """Usage:
  ./repo init
  ./repo checkout <branch>
  ./repo status [branch|dir]
  ./repo list
  ./repo remove [--delete-branch] <branch|dir>
  ./repo path <branch>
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


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def locate_control_root(start: Path) -> Path:
    for candidate in [start, *start.parents]:
        if (candidate / ".bare").is_dir():
            return candidate
        if (candidate / ".git").is_dir():
            return candidate
    return start


SOURCE_ROOT = Path(__file__).resolve().parents[1]
ROOT = locate_control_root(SOURCE_ROOT)
BARE_DIR = ROOT / ".bare"
META_FILE = ROOT / ".repo-layout.json"
ROOT_TOOL = ROOT / "tools" / "repo-admin.py"
TRACKED_TOOL = ROOT / MAIN_DIR / "tools" / "repo-admin.py"


def is_initialized() -> bool:
    return BARE_DIR.is_dir()


def run_git(args, *, check=True):
    if is_initialized():
        return run(["git", "--git-dir", str(BARE_DIR), *args], check=check)
    return run(["git", "-C", str(ROOT), *args], check=check)


def relative_path(path: Path) -> str:
    return os.path.relpath(path, ROOT)


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(content)
    temp.replace(path)


def parse_worktrees():
    if not is_initialized():
        return []
    result = run_git(["worktree", "list", "--porcelain"])
    entries = []
    entry = {}
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            if entry and entry.get("path") != BARE_DIR.resolve():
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


def current_worktree_map():
    return {entry.get("branch"): entry for entry in parse_worktrees() if entry.get("branch")}

def synthesize_entries(layout_seed: Optional[dict] = None):
    seed = layout_seed or {}
    default_branch = seed.get("default_branch", DEFAULT_BRANCH)
    main_dir = seed.get("main_dir", MAIN_DIR)
    created_at = seed.get("initialized_at") or utc_now()
    entries = []
    for worktree in sorted(parse_worktrees(), key=lambda item: item["path"].name):
        branch = worktree.get("branch")
        if not branch:
            continue
        dir_name = main_dir if branch == default_branch else worktree["path"].name
        entries.append(
            {
                "branch": branch,
                "dir": dir_name,
                "created_at": created_at,
                "base_branch": None if branch == default_branch else default_branch,
            }
        )
    return entries


def normalize_layout(raw: Optional[dict]):
    payload = raw or {}
    changed = raw is None
    layout = {
        "version": LAYOUT_VERSION,
        "default_branch": payload.get("default_branch", DEFAULT_BRANCH),
        "main_dir": payload.get("main_dir", MAIN_DIR),
        "initialized_at": payload.get("initialized_at"),
    }
    if layout["initialized_at"] is None and is_initialized():
        layout["initialized_at"] = utc_now()
        changed = True

    entries = payload.get("entries")
    if not isinstance(entries, list):
        entries = synthesize_entries(layout) if is_initialized() else []
        changed = True

    normalized_entries = []
    for entry in entries:
        if not isinstance(entry, dict):
            changed = True
            continue
        branch = entry.get("branch")
        dir_name = entry.get("dir")
        if not branch or not dir_name:
            changed = True
            continue
        normalized_entries.append(
            {
                "branch": branch,
                "dir": dir_name,
                "created_at": entry.get("created_at") or layout["initialized_at"] or utc_now(),
                "base_branch": entry.get("base_branch"),
            }
        )
    layout["entries"] = normalized_entries
    validate_layout(layout)
    return layout, changed


def load_layout(*, write_back=False):
    raw = None
    if META_FILE.exists():
        raw = json.loads(META_FILE.read_text())
    layout, changed = normalize_layout(raw)
    if write_back and is_initialized() and (changed or not META_FILE.exists()):
        save_layout(layout)
    return layout


def save_layout(layout: dict) -> None:
    validate_layout(layout)
    atomic_write(META_FILE, json.dumps(layout, indent=2) + "\n")


def validate_layout(layout: dict) -> None:
    seen_branches = set()
    seen_dirs = set()
    for entry in layout.get("entries", []):
        branch = entry["branch"]
        dir_name = entry["dir"]
        if branch in seen_branches:
            die(f"Duplicate branch entry in {META_FILE}: {branch}")
        if dir_name in seen_dirs:
            die(f"Duplicate directory entry in {META_FILE}: {dir_name}")
        seen_branches.add(branch)
        seen_dirs.add(dir_name)


def ensure_initialized() -> dict:
    if not is_initialized():
        die("Repository is not initialized. Run `./repo init` first.")
    return load_layout(write_back=True)


def tracked_paths():
    result = run(["git", "-C", str(ROOT), "ls-files", "-z"])
    items = [item for item in result.stdout.split("\0") if item]
    return [ROOT / item for item in items]


def prune_empty_parents(path: Path):
    current = path.parent
    while current != ROOT:
        try:
            current.rmdir()
        except OSError:
            return
        current = current.parent


def is_management_shell_path(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    if not relative.parts:
        return False
    return relative.parts[0] in {"repo", "tools", ".repo-layout.json", ".gitignore"}


def cleanup_old_root_paths(paths):
    for path in sorted(paths, key=lambda item: len(item.parts), reverse=True):
        if is_management_shell_path(path):
            continue
        if not path.exists() and not path.is_symlink():
            continue
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        prune_empty_parents(path)


def ensure_clean_worktree():
    result = run(
        ["git", "-C", str(ROOT), "status", "--porcelain=v1", "--untracked-files=all"],
        check=True,
    )
    if result.stdout.strip():
        die("Repository must be clean before init.")


def local_branch_exists(branch: str) -> bool:
    result = run_git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], check=False)
    return result.returncode == 0


def current_branch() -> str:
    result = run(["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "HEAD"])
    return result.stdout.strip()


def rename_branch_to_main():
    branch = current_branch()
    if branch == DEFAULT_BRANCH:
        return
    if local_branch_exists(DEFAULT_BRANCH):
        die(f"Cannot rename `{branch}` to `{DEFAULT_BRANCH}` because `{DEFAULT_BRANCH}` already exists.")
    run(["git", "-C", str(ROOT), "branch", "-m", DEFAULT_BRANCH])


def create_initial_layout() -> dict:
    timestamp = utc_now()
    return {
        "version": LAYOUT_VERSION,
        "default_branch": DEFAULT_BRANCH,
        "main_dir": MAIN_DIR,
        "initialized_at": timestamp,
        "entries": [
            {
                "branch": DEFAULT_BRANCH,
                "dir": MAIN_DIR,
                "created_at": timestamp,
                "base_branch": None,
            }
        ],
    }


def sync_root_tool_from_main(force=False):
    if not TRACKED_TOOL.exists():
        return
    ROOT_TOOL.parent.mkdir(parents=True, exist_ok=True)
    tracked_bytes = TRACKED_TOOL.read_bytes()
    current_bytes = ROOT_TOOL.read_bytes() if ROOT_TOOL.exists() else None
    if force or current_bytes != tracked_bytes:
        ROOT_TOOL.write_bytes(tracked_bytes)
        ROOT_TOOL.chmod(0o755)


def init_repo():
    if is_initialized():
        die("Repository is already initialized.")
    git_dir = ROOT / ".git"
    if not git_dir.is_dir():
        die("Expected a standard .git directory before init.")
    main_dir = ROOT / MAIN_DIR
    if main_dir.exists():
        die(f"Target directory already exists: {main_dir}")

    ensure_clean_worktree()
    rename_branch_to_main()
    paths = tracked_paths()

    shutil.move(str(git_dir), str(BARE_DIR))
    try:
        run_git(["config", "core.bare", "true"])
        run_git(["config", "--unset-all", "core.worktree"], check=False)
        run_git(["worktree", "add", relative_path(main_dir), DEFAULT_BRANCH])
    except SystemExit:
        if BARE_DIR.exists() and not git_dir.exists():
            shutil.move(str(BARE_DIR), str(git_dir))
        raise

    try:
        cleanup_old_root_paths(paths)
        sync_root_tool_from_main(force=True)
        save_layout(create_initial_layout())
    except Exception as exc:
        die(f"Init stopped after partial migration: {exc}")

    print(f"Initialized bare root at {BARE_DIR}")
    print(f"Main worktree is available at {main_dir}")


def find_entry_by_branch(layout: dict, branch: str):
    for entry in layout["entries"]:
        if entry["branch"] == branch:
            return entry
    return None


def find_entry_by_dir(layout: dict, dir_name: str):
    for entry in layout["entries"]:
        if entry["dir"] == dir_name:
            return entry
    return None


def resolve_entry(layout: dict, token: Optional[str]):
    if token is None:
        token = layout["default_branch"]
    by_branch = find_entry_by_branch(layout, token)
    by_dir = find_entry_by_dir(layout, token)
    if by_branch and by_dir and by_branch != by_dir:
        die(f"Ambiguous target `{token}` matches both a branch and a directory.")
    entry = by_branch or by_dir
    if not entry:
        die(f"No managed entry found for `{token}`.")
    return entry


def worktree_path(entry: dict) -> Path:
    return (ROOT / entry["dir"]).resolve()


def ensure_registered_worktree(entry: dict):
    path = worktree_path(entry)
    if not path.exists():
        die(f"Managed directory is missing: {path}")
    worktrees = current_worktree_map()
    current = worktrees.get(entry["branch"])
    if not current:
        die(f"Manifest entry exists for `{entry['branch']}`, but no Git worktree is registered.")
    if current["path"] != path:
        die(
            "Manifest and Git worktree disagree for "
            f"`{entry['branch']}`: manifest={path} git={current['path']}"
        )
    return path


def dir_name_taken(layout: dict, dir_name: str) -> bool:
    return find_entry_by_dir(layout, dir_name) is not None or (ROOT / dir_name).exists()


def sanitize_branch_name(branch: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip(".-")
    return slug or "branch"


def next_dir_name(branch: str, layout: dict) -> str:
    base = sanitize_branch_name(branch)
    candidate = base
    suffix = 2
    while dir_name_taken(layout, candidate):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def checkout_branch(branch: str):
    layout = ensure_initialized()
    entry = find_entry_by_branch(layout, branch)
    if entry:
        print(ensure_registered_worktree(entry))
        return
    if local_branch_exists(branch):
        die(f"Branch `{branch}` exists in Git but is not registered in {META_FILE}.")

    dir_name = next_dir_name(branch, layout)
    target_dir = ROOT / dir_name
    base_branch = layout["default_branch"]
    run_git(["worktree", "add", "-b", branch, relative_path(target_dir), base_branch])

    new_entry = {
        "branch": branch,
        "dir": dir_name,
        "created_at": utc_now(),
        "base_branch": base_branch,
    }
    layout["entries"].append(new_entry)
    try:
        save_layout(layout)
    except Exception:
        run_git(["worktree", "remove", str(target_dir)], check=False)
        raise
    print(target_dir.resolve())


def list_worktrees():
    layout = ensure_initialized()
    for entry in sorted(layout["entries"], key=lambda item: (item["branch"] != layout["default_branch"], item["branch"])):
        path = worktree_path(entry)
        marker = ""
        if not path.exists():
            marker = "\tmissing"
        print(f"{entry['branch']}\t{entry['dir']}{marker}")


def status_target(token: Optional[str]):
    layout = ensure_initialized()
    entry = resolve_entry(layout, token)
    path = ensure_registered_worktree(entry)
    result = run(["git", "-C", str(path), "status", "--short", "--branch"])
    sys.stdout.write(result.stdout)


def path_for_branch(branch: str):
    layout = ensure_initialized()
    entry = find_entry_by_branch(layout, branch)
    if not entry:
        die(f"No managed entry found for branch `{branch}`.")
    print(worktree_path(entry))


def remove_target(token: str, *, delete_branch: bool):
    layout = ensure_initialized()
    entry = resolve_entry(layout, token)
    if entry["branch"] == layout["default_branch"]:
        die("Refusing to remove the main worktree.")
    path = ensure_registered_worktree(entry)
    run_git(["worktree", "remove", str(path)])

    if delete_branch:
        run_git(["branch", "-D", entry["branch"]])

    layout["entries"] = [item for item in layout["entries"] if item["branch"] != entry["branch"]]
    try:
        save_layout(layout)
    except Exception as exc:
        die(
            "Worktree removed but manifest update failed. "
            f"Please repair {META_FILE} manually: {exc}"
        )
    print(f"Removed worktree {path}")


def usage():
    print(USAGE)


def main():
    if len(sys.argv) < 2:
        usage()
        raise SystemExit(1)

    cmd = sys.argv[1]
    if cmd == "init":
        if len(sys.argv) != 2:
            die("Usage: ./repo init")
        init_repo()
        return
    if cmd == "checkout":
        if len(sys.argv) != 3:
            die("Usage: ./repo checkout <branch>")
        checkout_branch(sys.argv[2])
        return
    if cmd == "status":
        if len(sys.argv) > 3:
            die("Usage: ./repo status [branch|dir]")
        token = sys.argv[2] if len(sys.argv) == 3 else None
        status_target(token)
        return
    if cmd == "list":
        if len(sys.argv) != 2:
            die("Usage: ./repo list")
        list_worktrees()
        return
    if cmd == "remove":
        delete_branch = False
        args = sys.argv[2:]
        if args and args[0] == REMOVE_BRANCH_FLAG:
            delete_branch = True
            args = args[1:]
        if len(args) != 1:
            die("Usage: ./repo remove [--delete-branch] <branch|dir>")
        remove_target(args[0], delete_branch=delete_branch)
        return
    if cmd == "path":
        if len(sys.argv) != 3:
            die("Usage: ./repo path <branch>")
        path_for_branch(sys.argv[2])
        return
    usage()
    raise SystemExit(1)


if __name__ == "__main__":
    main()
