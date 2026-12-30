# Devcontainers

All devcontainers in the workspace use Wyrd Company's [Ubuntu base image](https://github.com/wyrd-company/devcontainers/tree/main/src/images/base-ubuntu). This image tracks the [upstream Microsoft devcontainers base](https://github.com/devcontainers/images/tree/main/src/base-ubuntu), but adds [S6-overlay](https://github.com/just-containers/s6-overlay) as the init process.

## Configuration

## Layout

```
/etc/devcontainer/                 # r/o mount of the workspace .devcontainer folder
│   └── local/scripts.d/           # the one writable part: scripts the local feature runs at image build
/etc/workspace/config.yml          # r/o mount of the workspace config.yml (the template answers)
/etc/claude-code/ /etc/codex/      # harness system settings, rendered by workspace-ansible
/etc/dagu/ /etc/trowel/ /etc/opentelemetry-collector/   # service configs, rendered by workspace-ansible
/home/vscode/                      # `vscode` profile: .claude, .codex, .gemini, .pi, .t3/{userdata,scratch,worktrees} are workspace mounts (state/)
│   ├── .agents/skills/            # built real-directory skills view read by Pi and Codex
│   ├── .claude/skills/            # per-skill links into ~/.agents/skills for Claude Code
│   ├── .local/share/skills/base/  # sync-managed clean main clone of wyrd-company/skills (do not edit here)
│   ├── .local/share/charm/        # Skate store (resource ledgers), a workspace mount (state/charm)
│   ├── .local/share/dagu/         # Dagu state, a workspace mount (state/workflows)
│   ├── .local/state/git-operators/ # each T3 thread's Git operator, a workspace mount (state/git-operators)
│   ├── .local/state/kiroshi-git-identity/ # each T3 thread's Git identity, a workspace mount (state/git-identity)
│   ├── .local/state/workspace-manager/ # reconciliation state, a workspace mount (state/workspace-manager)
│   └── mnemonic-vault/            # user-level vault shared by workspaces with the same GitHub account
/repos/                            # bare clones: memory.git, tasks.git, workflows.git
/var/lib/kiroshi/                  # Kiroshi Agent's key and enrollment, a workspace mount (state/kiroshi)
/skills/                           # r/w mount of the workspace skills/ folder: workspace-wide skill overlays
/tasks/                            # workspace tasks: orphan branch workspace/{workspace} of tasks
/workflows/main/                   # shared sub-dags and bin/ scripts: main of workflows (read only; change from the workspace that owns workflows)
/workflows/local/                  # workspace workflows: orphan branch workspace/{workspace} of workflows
/workflows/worktrees/              # local/ for changes to this workspace's workspace/{workspace} branch
/workspace/                        # workspaceFolder: AGENTS.md, {workspace}.code-workspace
/run/wyrwood/                      # vault.sock and ssh-agent.sock from the host's Wyrwood agent
$WORKSPACE_HOME/docker/            # docker-outside-of-docker only: compose projects, at their host path
```

The bare clones and worktrees are created inside the container by workspace-ansible's `container.yml`, which the Ansible feature runs at every start. They are cloned over HTTPS as `wyrd-automation[bot]`. Missing workspace branches are created as orphan branches and pushed, and `/workflows/local` is initialized from the toha template on `main`. Re-running it is a no-op for anything already set up, and resumes a worktree a failed run left unfinished.

## Local feature

The workspace-local feature, `.devcontainer/local/install.sh`, runs as root during the image build. `installsAfter` in its `devcontainer-feature.json` names the features it follows. It:

- installs the system packages the workspace's tools need. The t3code-server feature installs the libraries and fonts Chrome needs to start; this script adds the ones full Chrome builds also need, since `agent-browser` and VHS run one, and Ghostscript, through which ImageMagick reads PDF and PostScript;
- creates each missing folder above a bind mount target in the `vscode` home, owned by `vscode`. Docker creates a missing parent of a mount target as root when it starts the container, which leaves `vscode` unable to write beside the mount: `agent-browser`, for one, cannot take its session lock in `~/.agent-browser`. The script's `home_mount_targets` lists every mount target under the home, and `tests/test_render.py` fails when it differs from the rendered `mounts`, so add a new home mount to both;
- runs each executable in `scripts.d/`, in order.

## T3Code Server

[T3Code server](https://t3.codes), a coding agent control plane, is [installed](https://github.com/wyrd-company/devcontainers/tree/main/src/features/t3code-server) on each devcontainer and runs as an S6-overlay service. This is the primary agentic access to the devcontainer. Its per-workspace state (`~/.t3/userdata`, `~/.t3/scratch`, and `~/.t3/worktrees`) is bind-mounted from `state/t3/{userdata,scratch,worktrees}`; see [Migrating from earlier releases](workspaces.md#migrating-from-earlier-releases) when upgrading an existing workspace.

T3's browser previews run a headless Chrome that T3 downloads to `~/.t3/tools`. That folder is the shared `caches/t3-tools`, so the first workspace to need a Chrome version downloads it and the others on the host use that copy. Every workspace on the host can write it, and T3 runs whatever Chrome it finds there without checking it again, so every workspace on a host must be trusted to supply Chrome to the others. T3 does not coordinate its download between workspaces, which can fail in two ways:

- Two workspaces that first need the same version at the same moment both download it. The second to finish removes the first's copy before putting its own in place, which can fail its install, or a Chrome the first already started.
- After each install, T3 keeps the version it installed and the highest other version, and removes the rest. A workspace whose T3 release needs a version removed this way downloads it again the next time it needs the browser.

A failed install makes T3 report that it could not install its browser; it tries again on next use. `sudo t3 browser setup` installs any library or font Chrome still lacks.

Chrome runs its pages in a sandbox, so a page that exploits a Chrome bug still cannot reach the agent's SSH agent, secrets or repositories. The sandbox needs a user namespace, which Docker's default seccomp profile refuses; see [Seccomp profile](#seccomp-profile). Without the profile, Chrome exits with `No usable sandbox`.

## Reverse proxy

Nothing in the container publishes a port. The main server's Caddy reads the `caddy_*` labels in `runArgs` through this host's docker-socket-proxy and reaches the container over the shared overlay network (`homelab` unless the `network` answer says otherwise):

- Dagu at `workflows.<workspace>.<domain>` — Dagu itself binds `127.0.0.1:8080` inside the container (unreachable directly from other containers on the shared network). Host Caddy imports `(workspace_dagu)`, enforcing OIDC login (using the `<root>_users` policy derived from the root domain label) and forwarding over mTLS to the workspace's in-container Caddy proxy on port `18080`, which verifies the edge client certificate and proxies to `127.0.0.1:8080`. **Rollout prerequisites:** host Caddy must define the `(workspace_dagu)` snippet and the matching `<root>_users` policy before rebuilding a workspace (otherwise Caddy drops that site during adaptation), and `workspace-ansible` must be synced so the container runs the `:18080` mTLS listener. Existing workspaces keep their previous `0.0.0.0:8080` route until rebuilt with this template.
- T3Code server at `t3.<workspace>.<domain>`

## Dagu 

[Dagu](https://dagu.sh) is [installed](https://github.com/wyrd-company/devcontainers/tree/main/src/features/dagu) on each devcontainer and runs as an S6-overlay service. Dagu provides scheduled or on-demand [workflows](https://docs.dagu.sh/) in order to perform repeatable work. It can create GitHub issues that will be managed by [Manifold](https://github.com/wyrd-company/manifold) or use a coding agent harness directly, as well as perform automatic programattic actions.

Examples of uses includes:

- Updating a fork default branch whenever a release tag is published upstream.
- Updating a fork PR branch, rebasing as upstream default branch is updated.
- Monitoring a PR for review comments from repository maintainers, and dispatching an agent to evaluate and address those comments.
- Monitoring an upstream PR opened by maintainers to prepare for upcoming integration work on a fork.
- Monitoring a GitHub issue for any reason and notifying or taking action.
- Performing merge conflict remediation and/or security audits on Renovate PRs.

## Docker

Devcontainers can, optionally, run [Docker](https://www.docker.com) server under S6-overlay, either as [Docker-in-Docker](https://github.com/wyrd-company/devcontainers/tree/main/src/features/docker-in-docker) or [Docker-out-of-Docker](https://github.com/wyrd-company/devcontainers/tree/main/src/features/docker-outside-of-docker). Docker-in-Docker is the normal case: its bind mounts resolve inside the devcontainer, so no host path is mirrored. Docker-outside-of-Docker is a special case for containers that help manage the host's Docker; it bind mounts the workspace's `docker/` folder at its host path, `$WORKSPACE_HOME/docker`, so the host daemon resolves the bind mounts of compose projects kept there. Toha creates the folder, and a backup ignores it, so a fresh clone needs it created again (see [Backups](workspaces.md#backups)).

## Homebrew

[Homebrew](https://brew.sh) is [installed](https://github.com/wyrd-company/devcontainers/tree/main/src/features/homebrew) in `/home/linuxbrew/.linuxbrew`, owned by `vscode`. The feature does not clone the `homebrew/core` tap (over 1.5 GB): Homebrew installs formulae from its JSON API, so the tap is needed only to edit or develop formulae, and `brew tap --force homebrew/core` adds it in a container that does. Homebrew's downloads are shared between workspaces through the `caches/homebrew` mount; Homebrew itself stays in the image.

## Kiroshi Agent

To connect this workspace's T3 Code server to a shared Kiroshi Controller, set `kiroshi_controller_origin` to a bare HTTPS origin such as `https://controller.example.lan`. It defaults to `default_kiroshi_controller_url` in `template.yml`. Use a private IP address, a single-label hostname, or a hostname ending in `.lan`, `.local`, `.home.arpa` or `.ts.net`. Leave it empty to disable the Agent. An upgrade keeps the recorded answer, so a workspace that left it empty gets the Agent only when you ask every question again and set it.

The Feature installs the latest Kiroshi release and runs the Agent as an s6 service, connected to the T3 Code server at `http://127.0.0.1:3773`. On first start the Agent creates its key pair, asks the Controller to enroll it, and waits until a service owner [approves its fingerprint on the Controller](https://github.com/wyrd-company/kiroshi/blob/main/docs/user/manage-agents.md). `kiroshi fingerprint` inside the workspace prints the fingerprint again. See the [Kiroshi Dev Container guide](https://github.com/wyrd-company/kiroshi/blob/main/docs/user/devcontainer.md).

The Agent verifies the Controller's certificate against the public roots Node.js ships and the homelab root that `NODE_EXTRA_CA_CERTS` names in `containerEnv`, so it needs no `caCert` option for a certificate from either.

### Agent state

The Agent keeps its key, its enrollment and its plugin files in the workspace's `state/kiroshi/` folder, mounted at `/var/lib/kiroshi` in place of the volume the Feature declares. It stays the same Agent through rebuilds, and does not depend on a Docker volume. Git ignores everything in the folder but its `.gitignore`, so the key is in no backup: a workspace restored from a backup asks to join again.

### Git Identity records

The [Git Identity plugin](https://github.com/wyrd-company/kiroshi-plugins/tree/main/packages/git-identity) records which identity each T3 thread has in `~/.local/state/kiroshi-git-identity`, mounted from `state/git-identity/`. The folder also says whether somebody installed the plugin's `git` helper in this workspace. A rebuild loses the shell profile lines that put the helper in front of `git`, and the [dotfiles](https://github.com/wyrd-company/workspace-dotfiles) put them back where it was installed. The template does not install the helper.

### Versions

Enrolling an Agent needs a Controller running `0.2.1` or newer. A rebuild installs the latest Kiroshi, so an Agent can be newer than its Controller. From that minimum on, and while both have the same Agent protocol major version, the two speak the older one's protocol, and what needs the newer one, such as a plugin that requires it, is unavailable until the Controller is updated. To update a running Agent without a rebuild, run `kiroshi-update`; `kiroshi-update --status` shows the running version.

## Rust

The `rust` SDK installs a rustup toolchain with the [devcontainers rust feature](https://github.com/devcontainers/features/tree/main/src/rust). Its `CARGO_HOME` is `/usr/local/cargo`, and `bin/` there holds rustup, cargo, rustc, clippy and rustfmt. The `rust_targets` answer, asked only with the `rust` SDK, lists targets rustup adds beside the host target (comma separated, `wasm32-unknown-unknown` by default). Homebrew can install its own `rust` formula as a build dependency of a formula with no bottle, and the Homebrew feature puts its `bin/` first on `PATH`. The local feature therefore puts `/usr/local/cargo/bin` back in front, so `cargo` and `rustc` are rustup's. Install Rust CLIs with Homebrew, not `cargo install`: `CARGO_HOME/bin` is part of the image and is replaced at each rebuild.

## Skills

The dotfiles keep a sync-managed clean `main` clone of [`wyrd-company/skills`](https://github.com/wyrd-company/skills) at `~/.local/share/skills/base`. Make shared skill changes from the workspace that owns the skills repository rather than from that sync clone. `skills sync` builds the base with overlays and publishes real files at `~/.agents/skills`, which Pi and Codex read. Each `~/.claude/skills/<name>` link points into that published view for Claude Code. See the dotfiles’ [Skills guide](https://github.com/wyrd-company/workspace-dotfiles/blob/main/docs/skills.md) for the layout, migration, updates and rollback.

Workspace-wide skill overlays live in the host's `skills/` folder, mounted read-write at `/skills`; see the [instructions standard](https://github.com/wyrd-company/skills/blob/main/standards/references/instructions.md) for what belongs there.

## SSHD

Each container runs [`sshd` via S6-overlay](https://github.com/wyrd-company/devcontainers/tree/main/src/features/sshd) to allow, remote, authorized key access into the devcontainer.

## Wyrwood

[Wyrwood](https://wyrd.foo/docs/wyrwood/) delivers OpenBao secrets and SSH signing. The container holds no token, key, or secret file. The Wyrwood agent on the host publishes two sockets in `/run/wyrwood/containers/devcontainer-<workspace>` (the directory is named after the container), bind-mounted at `/run/wyrwood`:

- `vault.sock`: the OpenBao API (`VAULT_ADDR`/`BAO_ADDR`). The agent adds the container's own token, scoped by the Wyrwood policy bound to the container.
- `ssh-agent.sock`: an ssh-agent (`SSH_AUTH_SOCK`) whose keys are OpenBao Transit keys named in the policy.

Docker refuses to create the container while that directory is missing, and the agent creates it only when the container is bound. [Menagerie](https://github.com/wyrd-company/menagerie) does this for a workspace it creates: see [Provisioning](#provisioning). A workspace started by hand needs these steps before its first start:

1. On the host, create the directory owned by the agent's user: `sudo install -d -o wyrwood -g wyrwood -m 0700 /run/wyrwood/containers/devcontainer-<workspace>`. The agent applies the access group when it opens it.
2. `dcbuild up --skip-post-create` creates and starts the container without running its lifecycle commands, which need the sockets.
3. `docker stop devcontainer-<workspace>`.
4. Bind `devcontainer-<workspace>` to its policies in the Wyrwood UI, with the declared access group and the policies and values appropriate for the workspace. The sockets appear in the directory.
5. Issue the Xolotl key. Set `MENAGERIE_XOLOTL_KEY` to its `<key policy>/<key name>` address in the devcontainer definition before creating the container in step 2.
6. `docker start devcontainer-<workspace>`.
7. `dcbuild run-user-commands` runs the lifecycle commands.

Steps 3 and 6 are a workaround. `dcbuild up --skip-post-create` still starts the container, and the image's s6 startup services, such as the Ansible feature's playbook run, start with it. So the first start runs them before the container is bound and they find no sockets; the start in step 6 runs them again with the sockets. `dcbuild up --no-start` creates a container without starting it, so it could replace steps 2 and 3. Nobody has tried that order with Wyrwood yet.

Later rebuilds keep the name, so the binding and directory carry over.

The policy's contract uses mount target `/run/wyrwood`. The access group is `1000` (the `vscode` user). On the host, the `wyrwood` user must be in the group with GID 1000.

## Vector

[Vector](https://vector.dev/) watches pipeline files in the workspace's `config/vector/` directory. The version 2 devcontainer feature reads OpenBao secrets through the Wyrwood socket using the base image's `bao-secret` helper.

For an existing workspace, make the pipeline edits and rebuild together.

1. On the host that builds the workspace, run `docker pull ghcr.io/wyrd-company/devcontainers/base:resolute` to refresh the base image that provides `bao-secret`.
2. Replace each `SECRET[environment.NAME]` reference with `SECRET[openbao.<mount>/<path>/<field>]` for the same value and verify that the workspace's Wyrwood policy grants access to that secret. If Vector 1 is still running, it reports `reload aborted` and keeps the current pipelines. Rebuild with Vector 2 immediately after the edits. Restarting the old container with the new references would prevent its pipelines from loading.
3. If an OpenBao Agent template writes `/run/openbao/secrets/vector.env`, remove the template and delete the file after the rebuild.
4. If the workspace has pipelines, run `vector-service validate` inside it to check them and resolve their secret references.

See the [Vector feature upgrade guide](https://github.com/wyrd-company/devcontainers/tree/main/src/features/vector#upgrading-from-version-1).

## Xolotl

Claude Code (Anthropic models) and Codex CLI talk to the [Xolotl](https://wyrd.foo/docs/xolotl/) gateway (`xolotl_url`). Neither holds an API key. The settings rendered by workspace-ansible read the key through `vault.sock`. Menagerie sets `MENAGERIE_XOLOTL_KEY` to its `<key policy>/<key name>` address in the container. The workspace configuration passes that address to workspace-ansible.

Antigravity reaches Xolotl another way. T3 Code's managed policy sets `HTTPS_PROXY` and `NO_PROXY` on the Antigravity provider instances it runs, pointing at a loopback bridge to [Xolotl's HTTPS forward-proxy listener](https://github.com/wyrd-company/workspace-ansible/blob/7a465de3e07372ab9524f8a77b7dfcdd4ffffbcd/README.md#L16), which is separate from `xolotl_url`. Those sessions' HTTPS requests outside `NO_PROXY`, model requests included, go through Xolotl. `agy` run from a terminal does not get the policy. The bridge is on when the workspace has a Xolotl key and upstream, and `xolotl_forward_proxy_enabled: false` turns it off.

Clients without dynamic MCP header helpers (such as Antigravity) reach Xolotl's MCP gateway through a loopback-only Caddy proxy (`http://127.0.0.1:18317/mcp`) backed by `caddy-header-auth`, which runs `/usr/local/bin/xolotl-mcp-headers` per request.

`kv/xolotl` is the deployed Xolotl's KV v2 mount and prefix, in the `wyrwood` namespace it shares with Wyrwood.

## Provisioning

The rendered `.devcontainer/devcontainer.json` declares the workspace access group, under `customizations.menagerie`, in the form [Menagerie's provisioning declaration](https://github.com/wyrd-company/menagerie/blob/main/docs/specifications/provisioning-declaration.yml) defines. For a workspace called `sample`:

```jsonc
"runArgs": ["--name", "devcontainer-sample"],
"customizations": { "menagerie": {
  "wyrwood": { "accessGroup": 1000 }
}}
```

Menagerie reads the container name from `runArgs`, selects policies, issues the key, makes the binding and creates the container before its first start. An imported workspace keeps its stored policies, values and key through an upgrade.

### Workspace names

A workspace name holds lowercase letters, digits, `_` and `-`, starts with a letter or digit, and has at most 63 characters, so that it can name a Xolotl key and be a Wyrwood policy value. Any other name stops the interview before a file is written, with a template error on `validated_workspace` that quotes the rule. Toha has no way to raise a message of a template's own, so the error ends in `invalid float literal`. No answer or configured default can replace the name.

### Container startup

The template declares no Dev Container startup hook. Tools such as `bao` come from workspace-dotfiles during the startup playbook, so workspace provisioning checks must wait for that playbook to finish.

The Kiroshi Feature reports invalid options in the image build output. Check the container logs for the Agent's enrollment request, fingerprint, or connection errors. Changing the Controller origin requires a rebuild.

A rejected or revoked Agent stays refused across restarts and rebuilds, because its key stays in its state folder. To have it ask again with a new key, or to move it to a Controller with a different identity key, clear that folder inside the workspace and restart the service:

```sh
sudo /command/s6-svc -wD -d /run/service/kiroshi
find /var/lib/kiroshi -mindepth 1 ! -path /var/lib/kiroshi/.gitignore -delete
sudo /command/s6-svc -u /run/service/kiroshi
```

## Host prerequisites

A workspace starts only on a host that has these. Menagerie reports the missing folders and networks in one message before it does anything else; it creates nothing outside the workspace folder.

### Shared folders

Folders under `/workspaces/.shared`, owned by the `vscode` user (UID 1000):

| Folder | Holds |
| --- | --- |
| `ca-certificates` | The host's root certificates, with `homelab-root.crt` |
| `caches/homebrew`, `caches/npm/global`, `caches/npm/local`, `caches/pnpm`, `caches/uv/packages`, `caches/uv/tools`, `caches/gh/extensions`, `caches/browsers` | Caches for every workspace |
| `caches/t3-tools` | T3's headless Chrome, for every workspace |
| `caches/go-pkg` | Go cache, for a workspace with the `go` SDK |
| `caches/cargo/registry`, `caches/cargo/git` | Cargo's download caches, for a workspace with the `rust` SDK. They are mounted on those folders of `CARGO_HOME` (`/usr/local/cargo`) only, so the rust feature's `bin/` stays in the image |
| `mnemonic-vaults/<org>` | Checkout of `main` from the GitHub account's private `memory` repository |

Before creating or updating a workspace, provision its vault at `/workspaces/.shared/mnemonic-vaults/<org>`. Use the lowercase value of the workspace template's `org` answer for `<org>`. The container mounts this checkout at `/home/vscode/mnemonic-vault`.

### Seccomp profile

`/workspaces/.shared/seccomp/browser-sandbox.json`, owned by root and readable by the user who creates the container. It is Docker's default seccomp profile, as the host's Docker release ships it, plus rules that allow only the namespaces Chrome's sandbox creates: a user namespace (`clone` and `unshare`), a user namespace with PID and network namespaces (`clone`), and a PID namespace (`clone`, for each renderer). Mount, UTS, IPC, cgroup and time namespaces stay refused. `scripts/browser-sandbox-seccomp.py` writes it; run it on the host, and again after every Docker upgrade, since a profile from an older release can refuse system calls a newer default allows. Install its output only when it succeeds, so a failed run leaves the installed profile in place, and replace the file in one rename so a container being created never reads half of it:

```sh
(
    set -e
    profile="$(mktemp)"
    trap 'rm -f "${profile}"' EXIT
    scripts/browser-sandbox-seccomp.py "$(docker version --format '{{.Server.Version}}')" > "${profile}"
    python3 -m json.tool "${profile}" > /dev/null
    sudo install -d -o root -g root -m 0755 /workspaces/.shared/seccomp
    sudo install -o root -g root -m 0644 "${profile}" /workspaces/.shared/seccomp/browser-sandbox.json.new
    sudo mv /workspaces/.shared/seccomp/browser-sandbox.json.new /workspaces/.shared/seccomp/browser-sandbox.json
)
```

It creates the `seccomp` folder on a new host, and exits non-zero when any step fails.

`unshare` takes one more namespace flag than `clone`, `CLONE_NEWTIME`, so its rule has its own mask that refuses a time namespace; in `clone` that bit is part of the exit signal.

The container starts with it (`securityOpt` in `devcontainer.json`) unless the `browser_sandbox` answer is no, the workspace has the `go` SDK, whose feature turns seccomp off for its debugger, or `docker` is `docker-in-docker`, whose privileged container runs without seccomp. Docker applies a profile it is given even to a privileged container, which would change what the nested Docker can do. The container's creator reads the file, and fails to create the container when the file is missing.

**Rollout prerequisites**, before a template with this profile and the shorter local package list is used:

- Menagerie must run a devcontainer-builder release that sends the file's JSON to Docker, as `docker run` does. Earlier releases send the path, which Docker refuses.
- The t3code-server Feature release that installs Chrome's libraries and fonts (its `browserDependencies` option) must be published, since the local feature no longer installs them. The template uses the Feature's `latest` tag; a workspace that pins an older Feature version or digest must move to that release.
- Each host must have the profile and the `caches/t3-tools` folder. No AppArmor profile is needed: under Docker's `docker-default` profile, these rules alone let Chrome start its sandbox, on a host that restricts unprivileged user namespaces as Ubuntu 24.04 does.

### Network

A Docker network that containers can attach to, shared with the main server's Caddy. It is called `homelab` unless the workspace's `network` answer (default `default_network` in `template.yml`) names another, so a host whose network has a different name needs no edit to the rendered `devcontainer.json`. The answer sets `--network=<network>` and the container's alias on it, `<workspace>.<network>.internal`. The host must have that network: Menagerie reports a missing one with the other host prerequisites. The alias follows the network because it is the container's name on that network: Docker resolves it only for containers attached to the network, so an alias in a `homelab.internal` zone would name a network the container is not on. A name that is not a Docker network name (letters, digits, `_`, `.` and `-`, starting with a letter or digit) stops the interview before a file is written, with a template error on `validated_network`, which ends in `invalid float literal` for the reason given under the workspace name rule.

### Wyrwood policies and Xolotl key policy

Configure Menagerie with the workspace policies and the Xolotl key policy for the host. The selected Wyrwood policies must allow the workspace to use its sockets and read its issued key. Menagerie stores each workspace's selection and key address.

## `vscode` user

The `vscode` user is created by the [base Ubuntu image](https://github.com/wyrd-company/devcontainers/tree/main/src/images/base-ubuntu) used by these devcontainers. This image tracks the [upstream Microsoft devcontainers base](https://github.com/devcontainers/images/tree/main/src/base-ubuntu), but adds [S6-overlay](https://github.com/just-containers/s6-overlay) as the init process.
