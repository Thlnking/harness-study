#!/usr/bin/env python3

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


DEFAULT_BRANCH = "main"
MAIN_DIR = "main"
LAYOUT_VERSION = 1
REMOVE_BRANCH_FLAG = "--delete-branch"
ROOT_GITIGNORE = """# Management shell: keep the root focused on repo controls and metadata.
*
!.bare/
!.repo-layout.json
!.gitignore
!README.md
!repo
!tools/
"""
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
ROOT_WRAPPER = ROOT / "repo"
TRACKED_WRAPPER = ROOT / MAIN_DIR / "repo"
ROOT_README = ROOT / "README.md"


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
    file_mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp = Path(temp_name)
    with os.fdopen(fd, "w") as handle:
        handle.write(content)
    temp.chmod(file_mode)
    temp.replace(path)


def copy_if_changed(source: Path, target: Path, *, force=False, mode: Optional[int] = None) -> None:
    if not source.exists():
        return
    payload = source.read_bytes()
    current = target.read_bytes() if target.exists() else None
    if force or current != payload:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    if mode is not None:
        target.chmod(mode)


def root_readme_content() -> str:
    return f"""# {ROOT.name}

This root directory is a management shell for a custom multi-workspace Git layout.

## Repository Constraints

- The root directory keeps Git metadata and management entrypoints only. Product code is checked out into branch-specific subdirectories instead of living at the root.
- The repository source of truth lives in `.bare/`.
- Each managed branch maps to a deterministic checkout directory under the root.
- `main` is always checked out to `main/`.
- A branch like `feature/project_01` is always mapped to `feature_project_01/`.
- If a branch does not exist yet, `./repo checkout <branch>` creates it from `main` automatically.
- This is a custom management model built around one bare repository and multiple checkout directories inside the current root.

## Management Interface

Use `./repo` as the single entrypoint. You do not need to set `GIT_DIR` or `GIT_WORK_TREE` manually.

```bash
./repo init
./repo checkout <branch>
./repo status [branch|dir]
./repo list
./repo remove [--delete-branch] <branch|dir>
./repo path <branch>
```

## `./repo init` Semantics

1. Verifies the current repository is clean and stops if there are uncommitted changes.
2. Creates `.bare/` in the root.
3. Moves the original `.git` metadata into `.bare/`.
4. Converts the root directory into a management shell.
5. Creates `main/` and checks out the `main` branch there.
6. Generates the management script, root documentation, and ignore rules.
7. Writes `.repo-layout.json` as the branch-to-directory manifest.

## Layout Manifest

`.repo-layout.json` stores:

- `branch`
- `dir`
- `created_at`
- `base_branch`
"""


def sync_management_shell_files(force=False):
    copy_if_changed(TRACKED_WRAPPER, ROOT_WRAPPER, force=force, mode=0o755)
    copy_if_changed(TRACKED_TOOL, ROOT_TOOL, force=force, mode=0o755)
    atomic_write(ROOT_README, root_readme_content())
    atomic_write(ROOT / ".gitignore", ROOT_GITIGNORE)
    ROOT_README.chmod(0o644)
    (ROOT / ".gitignore").chmod(0o644)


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
    sync_management_shell_files()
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
    return relative.parts[0] in {"repo", "tools", ".repo-layout.json"}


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
        sync_management_shell_files(force=True)
        save_layout(create_initial_layout())
    except Exception as exc:
        die(f"Init stopped after partial migration: {exc}")

    print(f"Initialized bare root at {BARE_DIR}")
    print(f"Main checkout directory is available at {main_dir}")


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
        die(f"Managed checkout directory is missing: {path}")
    worktrees = current_worktree_map()
    current = worktrees.get(entry["branch"])
    if not current:
        die(f"Manifest entry exists for `{entry['branch']}`, but no checkout is registered.")
    if current["path"] != path:
        die(
            "Manifest and Git checkout disagree for "
            f"`{entry['branch']}`: manifest={path} git={current['path']}"
        )
    return path


def branch_dir_name(branch: str) -> str:
    if branch == DEFAULT_BRANCH:
        return MAIN_DIR
    slug = branch.replace("/", "_")
    slug = re.sub(r"[^A-Za-z0-9._-]", "_", slug)
    slug = re.sub(r"_+", "_", slug).strip("._-")
    if not slug:
        die(f"Cannot derive a directory name from branch `{branch}`.")
    return slug


def ensure_dir_mapping_available(layout: dict, branch: str, dir_name: str) -> None:
    existing = find_entry_by_dir(layout, dir_name)
    if existing and existing["branch"] != branch:
        die(
            f"Directory mapping collision: `{branch}` and `{existing['branch']}` "
            f"both resolve to `{dir_name}`."
        )


def register_entry(layout: dict, branch: str, *, base_branch: Optional[str], created_at: Optional[str] = None):
    dir_name = branch_dir_name(branch)
    ensure_dir_mapping_available(layout, branch, dir_name)
    entry = find_entry_by_branch(layout, branch)
    if entry:
        entry["dir"] = dir_name
        entry["base_branch"] = base_branch
        entry["created_at"] = entry.get("created_at") or created_at or utc_now()
        return entry

    entry = {
        "branch": branch,
        "dir": dir_name,
        "created_at": created_at or utc_now(),
        "base_branch": base_branch,
    }
    layout["entries"].append(entry)
    return entry


def ensure_expected_mapping(entry: dict) -> None:
    expected = branch_dir_name(entry["branch"])
    if entry["dir"] != expected:
        die(
            f"Manifest entry for `{entry['branch']}` points to `{entry['dir']}`, "
            f"but the required directory is `{expected}`."
        )


def add_checkout_for_entry(entry: dict, *, create_branch=False) -> Path:
    target_dir = ROOT / entry["dir"]
    if target_dir.exists():
        die(f"Target checkout directory already exists: {target_dir}")
    if create_branch:
        base_branch = entry["base_branch"] or DEFAULT_BRANCH
        run_git(["worktree", "add", "-b", entry["branch"], relative_path(target_dir), base_branch])
    else:
        run_git(["worktree", "add", relative_path(target_dir), entry["branch"]])
    return target_dir.resolve()


def checkout_branch(branch: str):
    layout = ensure_initialized()
    entry = find_entry_by_branch(layout, branch)
    if entry:
        ensure_expected_mapping(entry)
        path = worktree_path(entry)
        current = current_worktree_map().get(branch)
        if current:
            if current["path"] != path:
                die(
                    f"Checkout for `{branch}` is registered at `{current['path']}`, "
                    f"but manifest expects `{path}`."
                )
            print(path)
            return
        recreated = add_checkout_for_entry(entry, create_branch=not local_branch_exists(branch))
        print(recreated)
        return

    base_branch = layout["default_branch"]
    entry = register_entry(layout, branch, base_branch=None if branch == base_branch else base_branch)
    create_branch = not local_branch_exists(branch)
    created_new_entry = True
    try:
        path = add_checkout_for_entry(entry, create_branch=create_branch)
        save_layout(layout)
    except Exception:
        if worktree_path(entry).exists():
            run_git(["worktree", "remove", str(worktree_path(entry))], check=False)
        if created_new_entry:
            layout["entries"] = [item for item in layout["entries"] if item["branch"] != branch]
        raise
    print(path)


def list_worktrees():
    layout = ensure_initialized()
    for entry in sorted(layout["entries"], key=lambda item: (item["branch"] != layout["default_branch"], item["branch"])):
        path = worktree_path(entry)
        marker = "active" if path.exists() else "missing"
        print(f"{entry['branch']}\t{entry['dir']}\t{marker}")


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
        die("Refusing to remove the main checkout directory.")
    path = ensure_registered_worktree(entry)
    run_git(["worktree", "remove", str(path)])

    if delete_branch:
        run_git(["branch", "-D", entry["branch"]])
        layout["entries"] = [item for item in layout["entries"] if item["branch"] != entry["branch"]]
    try:
        save_layout(layout)
    except Exception as exc:
        die(
            "Checkout directory removed but manifest update failed. "
            f"Please repair {META_FILE} manually: {exc}"
        )
    if delete_branch:
        print(f"Removed checkout directory and deleted branch: {path}")
    else:
        print(f"Removed checkout directory: {path}")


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
