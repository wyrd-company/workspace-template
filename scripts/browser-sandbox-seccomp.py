#!/usr/bin/env python3
"""Print the browser-sandbox seccomp profile for a Docker Engine version.

The profile is Docker's own default seccomp profile, as that Engine release ships it, plus the
namespace operations Chrome's sandbox makes. Unless the container has CAP_SYS_ADMIN, Docker's
default allows clone only without namespace flags, and unshare not at all, so Chrome fails with
"No usable sandbox". The added rules allow only the flag combinations Chrome uses: mount, UTS, IPC and cgroup
namespaces stay refused, and so does a time namespace.

Usage, on the host: see docs/devcontainers.md, Seccomp profile, which installs the output only
after it is complete, so a failed run leaves the installed profile in place.

    scripts/browser-sandbox-seccomp.py <docker-engine-version>

Run it again after every Docker upgrade: a profile from an older release can refuse system calls
a newer default allows.
"""

import json
import re
import sys
import urllib.request

# The namespace flags Docker's default clone rule refuses without CAP_SYS_ADMIN (that rule's mask).
# Its default refuses unshare outright. unshare also takes CLONE_NEWTIME, which clone cannot (that
# bit is part of clone's exit signal), so the unshare rule masks it too: without it, the
# user-namespace rule would allow a time namespace beside it.
CLONE_NEWTIME = 0x00000080
NAMESPACE_FLAGS = {"clone": 0x7E020000, "unshare": 0x7E020000 | CLONE_NEWTIME}
CLONE_NEWUSER = 0x10000000
CLONE_NEWPID = 0x20000000
CLONE_NEWNET = 0x40000000

# Each (syscall, namespaces) is one flag combination Chrome's sandbox makes, checked with T3 Code
# 0.1.13's chrome-headless-shell 158.0.8127.88. Dropping any one of them stops Chrome starting.
CHROME_NAMESPACES = [
    ("unshare", CLONE_NEWUSER, "a user namespace, to check that it can create one"),
    ("clone", CLONE_NEWUSER, "a user namespace, to check that it can create one"),
    ("clone", CLONE_NEWUSER | CLONE_NEWPID | CLONE_NEWNET, "its sandbox's user, PID and network namespaces"),
    ("clone", CLONE_NEWPID, "a PID namespace for each renderer, from inside its sandbox"),
]


def fetch(url):
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read().decode()


def profiles_version(docker_version):
    """The github.com/moby/profiles/seccomp version that a Docker Engine release vendors."""
    go_mod = fetch(f"https://raw.githubusercontent.com/moby/moby/docker-v{docker_version}/go.mod")
    match = re.search(r"^\s*github\.com/moby/profiles/seccomp (v\S+)", go_mod, re.MULTILINE)
    if not match:
        sys.exit(f"Docker {docker_version}'s go.mod does not name github.com/moby/profiles/seccomp.")
    return match.group(1)


def main():
    if len(sys.argv) != 2 or not re.fullmatch(r"\d+\.\d+\.\d+", sys.argv[1]):
        sys.exit(__doc__)
    docker_version = sys.argv[1]
    version = profiles_version(docker_version)
    profile = json.loads(fetch(
        f"https://raw.githubusercontent.com/moby/profiles/seccomp/{version}/seccomp/default.json"))
    for syscall, namespaces, why in CHROME_NAMESPACES:
        profile["syscalls"].append({
            "names": [syscall],
            "action": "SCMP_ACT_ALLOW",
            "args": [{"index": 0, "value": NAMESPACE_FLAGS[syscall], "valueTwo": namespaces, "op": "SCMP_CMP_MASKED_EQ"}],
            "comment": f"browser-sandbox (Docker {docker_version}, moby/profiles seccomp {version}): "
                       f"lets Chrome create {why}",
        })
    json.dump(profile, sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
