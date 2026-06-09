# harness-study

This repository uses a custom multi-workspace Git layout built around a single bare repository kept inside the project root.

## Repository Constraints

- The root directory is a management shell. It keeps Git metadata and management entrypoints only, not product code.
- The Git source of truth lives in `.bare/`.
- Every managed branch maps to its own checkout directory directly under the root.
- `main` is always checked out to `main/`.
- A branch like `feature/project_01` is always mapped to `feature_project_01/`.
- If a branch does not exist yet, `./repo checkout <branch>` creates it from `main` automatically.
- This model is intentionally managed through one bare repository plus branch-specific checkout directories inside the current repository root.

## Management Interface

Use `./repo` as the single entrypoint. No manual `GIT_DIR` or `GIT_WORK_TREE` setup is required.

```bash
./repo init
./repo checkout <branch>
./repo status [branch|dir]
./repo list
./repo remove [--delete-branch] <branch|dir>
./repo path <branch>
```

## `./repo init` Semantics

`./repo init` performs a one-time migration:

1. Verifies the current repository is clean and fails if uncommitted changes exist.
2. Creates `.bare/` in the repository root.
3. Moves the original `.git` metadata into `.bare/`.
4. Converts the root directory into a management shell.
5. Creates `main/` and checks out `main` there.
6. Generates the management script and required shell-side documentation/ignore rules.
7. Writes `.repo-layout.json` as the branch-to-directory manifest.

## Layout Manifest

`.repo-layout.json` records:

- `branch`
- `dir`
- `created_at`
- `base_branch`
