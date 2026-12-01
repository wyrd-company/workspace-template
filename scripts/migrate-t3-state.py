#!/usr/bin/env python3
"""Migrate a workspace's state/t3 directory to state/t3/{userdata,scratch,worktrees}.

Older versions of workspace-template mounted state/t3 directly at ~/.t3/userdata.
The current template mounts three subdirectories under state/t3:

    state/t3/userdata  -> /home/vscode/.t3/userdata
    state/t3/scratch   -> /home/vscode/.t3/scratch
    state/t3/worktrees -> /home/vscode/.t3/worktrees

Run this script on the host after stopping each workspace container and before
upgrading the workspace in Menagerie (or rebuilding its devcontainer):

    scripts/migrate-t3-state.py /workspaces/my-workspace
    scripts/migrate-t3-state.py --dry-run /workspaces/*

Exit codes:
    0  Every workspace was migrated or already migrated (or dry-run succeeded).
    1  One or more workspaces failed checks or migration.
    2  Invalid command-line arguments.
"""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


SUBDIRS = ("userdata", "scratch", "worktrees")
KEEP_IN_ROOT = frozenset({".gitignore", *SUBDIRS})


class MigrationError(Exception):
    """A preflight or filesystem condition prevented safe migration."""


def strip_jsonc(text):
    """Remove JSONC comments and trailing commas, leaving string literals alone."""
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif c == '"':
                in_string = False
        elif c == '"':
            in_string = True
            out.append(c)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                break
            i = end + 2
            continue
        else:
            out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def container_name_for(workspace):
    """Return the container name declared in devcontainer.json runArgs, or devcontainer-<name>."""
    default = f"devcontainer-{workspace.name}"
    devcontainer_path = workspace / ".devcontainer" / "devcontainer.json"
    if not devcontainer_path.is_file():
        return default
    try:
        data = json.loads(strip_jsonc(devcontainer_path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return default
    run_args = data.get("runArgs")
    if not isinstance(run_args, list):
        return default
    for index, arg in enumerate(run_args):
        if not isinstance(arg, str):
            continue
        if arg == "--name" and index + 1 < len(run_args) and isinstance(run_args[index + 1], str):
            return run_args[index + 1]
        if arg.startswith("--name=") and len(arg) > len("--name="):
            return arg.split("=", 1)[1]
    return default


def run_docker(args):
    try:
        return subprocess.run(
            ["docker", *args],
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
    except FileNotFoundError as error:
        raise MigrationError(
            "docker is not on PATH; run this on the Docker host, or pass --skip-docker-check "
            "only after confirming the workspace container is stopped."
        ) from error
    except (OSError, subprocess.SubprocessError) as error:
        raise MigrationError(
            f"failed to run docker ({error}); pass --skip-docker-check only after confirming "
            "the workspace container is stopped."
        ) from error


def ensure_container_stopped(workspace):
    """Refuse to migrate while a container for this workspace is running."""
    resolved = workspace.resolve()
    name = container_name_for(resolved)

    inspect = run_docker(["inspect", "--format", "{{.State.Running}}", name])
    if inspect.returncode == 0:
        if inspect.stdout.strip().lower() == "true":
            raise MigrationError(
                f"container {name!r} is running; stop the workspace in Menagerie "
                f"(or run 'docker stop {name}') before migrating state/t3."
            )
    else:
        stderr = (inspect.stderr or "").strip()
        if "no such" not in stderr.lower():
            raise MigrationError(
                f"could not check container {name!r} with docker ({stderr or f'exit {inspect.returncode}'}); "
                "ensure Docker is reachable or pass --skip-docker-check only after confirming the container is stopped."
            )

    labeled = run_docker([
        "ps",
        "--filter", f"label=devcontainer.local_folder={resolved}",
        "--filter", "status=running",
        "--format", "{{.Names}}",
    ])
    if labeled.returncode != 0:
        stderr = (labeled.stderr or "").strip()
        raise MigrationError(
            f"could not check running containers for {resolved} ({stderr or f'exit {labeled.returncode}'}); "
            "pass --skip-docker-check only after confirming the container is stopped."
        )
    running = [line.strip() for line in labeled.stdout.splitlines() if line.strip()]
    if running:
        names = ", ".join(running)
        raise MigrationError(
            f"container(s) {names} are still running for {resolved}; stop the workspace before migrating state/t3."
        )


def ensure_subdir(path, mode, uid, gid, dry_run):
    """Create a subdirectory if missing, preserving ownership and mode."""
    if os.path.lexists(path):
        if path.is_symlink() or not path.is_dir():
            raise MigrationError(f"{path} already exists and is not a directory; inspect and fix it manually.")
        return False
    if dry_run:
        return True
    os.mkdir(path, mode)
    os.chmod(path, mode)
    if os.geteuid() == 0:
        os.chown(path, uid, gid)
    return True


def migrate_workspace(workspace_arg, *, dry_run=False, skip_docker_check=False):
    """Validate and migrate one workspace folder. Returns a structured result dict."""
    workspace = Path(workspace_arg)
    if not workspace.exists() or not workspace.is_dir():
        raise MigrationError(f"{workspace} is not an existing directory.")

    t3_dir = workspace / "state" / "t3"
    if not os.path.lexists(t3_dir):
        raise MigrationError(f"{t3_dir} does not exist; pass a workspace folder containing state/t3.")
    if t3_dir.is_symlink() or not t3_dir.is_dir():
        raise MigrationError(f"{t3_dir} is not a real directory.")

    if not skip_docker_check:
        ensure_container_stopped(workspace)

    # Validate target subdirectories before modifying anything.
    for sub in SUBDIRS:
        sub_path = t3_dir / sub
        if os.path.lexists(sub_path) and (sub_path.is_symlink() or not sub_path.is_dir()):
            raise MigrationError(f"{sub_path} already exists and is not a directory; inspect and fix it manually.")

    entries_to_move = sorted(
        entry.name for entry in os.scandir(t3_dir) if entry.name not in KEEP_IN_ROOT
    )
    userdata_dir = t3_dir / "userdata"

    if userdata_dir.is_dir():
        collisions = [
            name for name in entries_to_move if os.path.lexists(userdata_dir / name)
        ]
        if collisions:
            joined = ", ".join(collisions)
            raise MigrationError(
                f"{userdata_dir} already contains conflicting entry/entries ({joined}); "
                "inspect state/t3 and state/t3/userdata and resolve the overlap before re-running."
            )

    t3_stat = os.lstat(t3_dir)
    uid, gid = t3_stat.st_uid, t3_stat.st_gid
    userdata_mode = stat.S_IMODE(t3_stat.st_mode)

    userdata_existed = userdata_dir.is_dir()
    if userdata_existed and entries_to_move:
        userdata_stat = os.lstat(userdata_dir)
        if (userdata_stat.st_uid, userdata_stat.st_gid) != (uid, gid) and os.geteuid() != 0:
            raise MigrationError(
                f"{userdata_dir} is owned by {userdata_stat.st_uid}:{userdata_stat.st_gid}, "
                f"expected {uid}:{gid} to match {t3_dir}; fix ownership or re-run as root before migrating."
            )
        current_mode = stat.S_IMODE(userdata_stat.st_mode)
        existing_userdata = [
            entry.name for entry in os.scandir(userdata_dir) if entry.name != ".gitignore"
        ]
        if current_mode != userdata_mode and existing_userdata:
            raise MigrationError(
                f"{userdata_dir} already contains files and has mode {current_mode:04o}, "
                f"which differs from {t3_dir} ({userdata_mode:04o}); "
                f"align its permissions (for example 'chmod {userdata_mode:04o} {userdata_dir}') before re-running."
            )

    created = []
    for sub in SUBDIRS:
        mode = userdata_mode if sub == "userdata" else 0o755
        if ensure_subdir(t3_dir / sub, mode, uid, gid, dry_run):
            created.append(sub)

    if userdata_existed and entries_to_move and not dry_run:
        userdata_stat = os.lstat(userdata_dir)
        if (userdata_stat.st_uid, userdata_stat.st_gid) != (uid, gid):
            os.chown(userdata_dir, uid, gid)
        current_mode = stat.S_IMODE(userdata_stat.st_mode)
        if current_mode != userdata_mode:
            try:
                os.chmod(userdata_dir, userdata_mode)
            except PermissionError as error:
                raise MigrationError(
                    f"could not set mode {userdata_mode:04o} on {userdata_dir} to match {t3_dir}; "
                    f"run 'chmod {userdata_mode:04o} {userdata_dir}' (or re-run as root) before migrating."
                ) from error

    moved = []
    for name in entries_to_move:
        src = t3_dir / name
        dst = userdata_dir / name
        if not dry_run:
            os.rename(src, dst)
        moved.append(name)

    if not created and not moved:
        status = "already-migrated"
    elif dry_run:
        status = "would-migrate"
    else:
        status = "migrated"

    return {
        "workspace": str(workspace),
        "status": status,
        "created": created,
        "moved": moved,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="migrate-t3-state.py",
        description=(
            "Migrate one or more workspaces from state/t3 (mounted at ~/.t3/userdata) "
            "to state/t3/{userdata,scratch,worktrees}. Stop each workspace container before running."
        ),
        epilog=(
            "Examples:\n"
            "  scripts/migrate-t3-state.py --dry-run /workspaces/toolchain\n"
            "  scripts/migrate-t3-state.py /workspaces/toolchain\n"
            "  scripts/migrate-t3-state.py /workspaces/*\n"
            "\n"
            "Exit codes:\n"
            "  0  All workspaces migrated or already migrated (or dry-run succeeded)\n"
            "  1  One or more workspaces failed validation or migration\n"
            "  2  Invalid arguments"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "workspaces",
        nargs="+",
        metavar="WORKSPACE_DIR",
        help="Path(s) to host workspace folder(s) containing state/t3",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would change without creating directories or moving files",
    )
    parser.add_argument(
        "--skip-docker-check",
        action="store_true",
        help="Skip checking Docker for a running workspace container (use only when container is confirmed stopped)",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print a JSON summary to standard output",
    )
    return parser.parse_args(argv)


def format_result(result):
    status = result["status"]
    ws = result["workspace"]
    if status == "already-migrated":
        return f"{ws}: already migrated"
    parts = []
    if result["created"]:
        verb = "would create" if status == "would-migrate" else "created"
        parts.append(f"{verb} state/t3/{{{','.join(result['created'])}}}")
    if result["moved"]:
        verb = "would move" if status == "would-migrate" else "moved"
        parts.append(f"{verb} {len(result['moved'])} item(s) into state/t3/userdata")
    return f"{ws}: {'; '.join(parts)}"


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    results = []
    failed = False
    for workspace in args.workspaces:
        try:
            result = migrate_workspace(
                workspace,
                dry_run=args.dry_run,
                skip_docker_check=args.skip_docker_check,
            )
            results.append(result)
            if not args.as_json:
                print(format_result(result))
        except (MigrationError, OSError) as error:
            failed = True
            results.append({
                "workspace": str(workspace),
                "status": "error",
                "error": str(error),
            })
            print(f"error: {workspace}: {error}", file=sys.stderr)

    if args.as_json:
        json.dump(results, sys.stdout, indent=2)
        sys.stdout.write("\n")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
