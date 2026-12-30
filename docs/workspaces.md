# Workspaces

A workspace is a devcontainer dedicated to a product or theme, such as `toolchain`, together with the local file tree it serves. It is a standardized environment for agents and the people directing them.

Operators primarily work through agents via T3 Code. If they connect through SSH or VS Code, they use the same shared `vscode` execution account. A workspace does not provide a separate operating system account or personal configuration profile for each human. Git commits and pushes use the explicitly selected human operator's identity and key.

```tree
├── .devcontainer/                 # /etc/devcontainer (r/o; local/scripts.d writable)
├── config.yml                     # /etc/workspace/config.yml (r/o), the template answers
├── docker/                        # $WORKSPACE_HOME/docker: compose projects, docker-outside-of-docker only
├── repos/                         # /repos: bare clones memory.git, tasks.git, workflows.git
├── skills/                        # /skills (r/w): workspace-wide skill overlays
├── state/
│   ├── antigravity/               # ~/.gemini
│   ├── charm/                     # ~/.local/share/charm (Skate store: resource ledgers)
│   ├── claude/                    # ~/.claude
│   ├── codex/                     # ~/.codex
│   ├── deck/                      # ~/.local/share/deck
│   ├── git-operators/             # ~/.local/state/git-operators (each thread's Git operator)
│   ├── pi/                        # ~/.pi
│   ├── t3/
│   │   ├── scratch/               # ~/.t3/scratch
│   │   ├── userdata/              # ~/.t3/userdata
│   │   └── worktrees/             # ~/.t3/worktrees
│   ├── workflows/                 # ~/.local/share/dagu (Dagu state)
│   └── workspace-manager/         # ~/.local/state/workspace-manager (reconciliation state)
├── tasks/                         # /tasks: worktree of branch workspace/{workspace} of tasks
├── workflows/                     # /workflows
│   ├── local/                     # worktree of branch workspace/{workspace}
│   ├── main/                      # worktree of main (read only; change from the workspace that owns workflows)
│   └── worktrees/                 # local/ for changes to this workspace's workspace/{workspace} branch
└── workspace/                     # /workspace (workspaceFolder)
    ├── AGENTS.md                  # workspace instructions
    └── {workspace}.code-workspace
```

## Forks

`upstream_org` is an optional answer, rendered into `config.yml` as `upstream_org`. It is empty when the workspace does not run on forks. When it is set, for example `wyrd-company`, the workspace's repositories under `org` are forks of the same-named repositories under `upstream_org`. Leave it empty when they are not forks. See [A workspace on forks](https://github.com/wyrd-company/skills/blob/main/standards/references/workspace.md#a-workspace-on-forks) for what a fork workspace does.

## Broam

`broam_url` is an optional answer, rendered into `config.yml` as `broam_url`: the address of a [Broam](https://github.com/wyrd-company/broam) service, such as `https://broam.example.com`. With it, `workspace-ansible` and `workspace-dotfiles` install Broam's hook for Claude Code, Codex and Antigravity and join the workspace to Broam. The agents then ask Broam before each turn. Budgets are set in Broam, so joining alone holds nothing back.

It defaults to `https://broam.internal`. To leave Broam out, type a space at the prompt and press Enter, because Enter alone takes the address that is shown. In an answers file, set `broam_url` to `""`.

A workspace that has no recorded answer, because it is older than this question, gets the default at its next upgrade from the template, without being asked, unless the answers for that upgrade set `broam_url`. A recorded answer, an address or an empty one, stays. To change it, set `broam_url` in the answers for an upgrade, or upgrade with `--reanswer`, which asks every question again. Then rebuild. See [Broam in workspace-ansible](https://github.com/wyrd-company/workspace-ansible/blob/main/docs/broam.md).

## Standardization

`workspace-ansible` and `workspace-dotfiles` work together to standardize the workspace. Their boundary follows configuration ownership: Ansible manages root-owned configuration, and dotfiles manages configuration owned by `vscode`. Both provide common workspace configuration.

Prefer configuring common settings in `/etc/**` when supported by the application. When an application requires settings in the execution account's home directory, manage those settings through dotfiles. The application's use of a user-level configuration file does not imply a human operator's personal preferences.

The same framing is included in the generated `workspace/AGENTS.md`, so agents receive it as workspace-wide context.

## Backups

Menagerie commits and pushes the workspace's Git repository. The `.gitignore` files decide what that holds:

| Path | In a backup |
| --- | --- |
| `.devcontainer/`, `config.yml`, `.toha.json`, `.gitignore` | Yes |
| `skills/` | Yes. Workspace-wide skill overlays |
| `state/.gitignore`, `state/*/.gitignore`, `state/t3/*/.gitignore` | Yes, only the `.gitignore` files for the state folders |
| Anything else under `state/` | No |
| `repos/`, `tasks/`, `workflows/` | No. Their contents are Git repositories with their own remotes |
| `docker/` | No |
| Files directly in `workspace/` | Yes. They are workspace files |
| Folders in `workspace/` | No. They are clones |

A backup does not restore agent credentials, history or databases. `repos`, `tasks`, `workflows` and `docker` are not in Git, and they hold no placeholder file, so that `tasks` stays empty for `git worktree add`. A fresh clone of a backup has none of them, and the container cannot start while a bind source is missing. Toha creates them when it applies the template. On a fresh clone, create them with `mkdir` before the first start; once Menagerie creates its own bind sources ([menagerie#54](https://github.com/wyrd-company/menagerie/issues/54)), this step goes away.

## `state`

This stores agent-specific state. Git ignores all of it except each folder's `.gitignore`.

- `antigravity` is where the Antigravity CLI keeps its sign-in, settings and conversations (`~/.gemini`); it holds an OAuth token
- `charm` is the Skate store, where each thread's resource ledger is kept
- `claude` is where the local claude profile is stored
- `codex` is where the local codex profile is stored
- `deck` is where deck stores its state
- `git-identity` holds the Kiroshi Git Identity plugin's records; see [Git Identity records](devcontainers.md#git-identity-records)
- `git-operators` is the registry of which operator each T3 thread commits as (`git operator set`), so a rebuild does not unregister every thread
- `kiroshi` holds the Kiroshi Agent's key and enrollment; see [Agent state](devcontainers.md#agent-state)
- `pi` is where the local pi profile is stored
- `t3` holds the T3Code server persistent directories (`userdata`, `scratch`, and `worktrees`)
- `workflows` is where Dagu stores its state
- `workspace-manager` holds `standard.json`, which records standard reconciliation progress

The settings each harness must enforce are not here: workspace-ansible renders them into `/etc/claude-code/` and `/etc/codex/`.

### `workspace-manager`

Upgrade the workspace in Menagerie, or update it with Toha and rebuild the devcontainer. The template creates the host directory `state/workspace-manager/` with a tracked `.gitignore`, so an updated Git backup also restores the directory. The backup excludes `standard.json`.

To carry forward the last reconciliation, stop the old container before copying its checkpoint. This stops any running reconciliation thread from updating the checkpoint during the copy.

1. Stop the workspace in Menagerie, or run `docker stop devcontainer-<workspace>` on the host.
2. On the host, create `state/workspace-manager/` under the workspace directory if needed. Copy the checkpoint from the stopped container:

   ```sh
   docker cp devcontainer-<workspace>:/home/vscode/.local/state/workspace-manager/standard.json /workspaces/<workspace>/state/workspace-manager/
   ```

3. Ensure the directory and copied file are writable by the container's `vscode` user, then upgrade the workspace or rebuild after updating it with Toha.

If no state file survives, the next run starts a fresh reconciliation and writes its progress to the new mount.

### `t3`

This stores the [T3Code](https://t3.codes) server's per-workspace state under three subdirectories:

- `userdata/` mounts at `~/.t3/userdata` (server database, logs, secrets, provider state, and settings)
- `scratch/` mounts at `~/.t3/scratch` (scratch directories created by T3Code)
- `worktrees/` mounts at `~/.t3/worktrees` (Git worktrees created by T3Code)

The following files inside `userdata/` are provided as `chezmoi` [dotfiles](https://github.com/wyrd-company/workspace-dotfiles):

```dotfiles
├── keybindings.json # dotfile
└── settings.json # dotfile
```

#### Migrating from earlier releases

Earlier releases mounted `state/t3` directly at `~/.t3/userdata`. Upgrading an existing workspace without migrating its `state/t3` contents leaves T3Code starting with an empty `state/t3/userdata`.

Run `scripts/migrate-t3-state.py` on the host before upgrading each workspace in Menagerie:

1. Stop the workspace in Menagerie (or run `docker stop devcontainer-<workspace>` on the host).
2. Preview, then run the migration on the host:

```sh
scripts/migrate-t3-state.py --dry-run /workspaces/<workspace>
scripts/migrate-t3-state.py /workspaces/<workspace>
```

3. Upgrade the workspace in Menagerie. If you update manually with Toha instead, pass the template source recorded in the workspace's `.toha.json` (updated to the target version or ref) and the workspace path, then rebuild the devcontainer:

```sh
toha apply <template-source> /workspaces/<workspace> --update
```

The script refuses to run while the workspace container is running (so SQLite files under `state/t3` are not moved out from under a live `t3code-server`), keeps `state/t3/.gitignore` in place, preserves `state/t3`'s ownership and permissions on `userdata/`, and is idempotent. Toha's upgrade hooks run against a tracked-only temporary candidate checkout and never see gitignored `state/` files, which is why the migration runs on the host.

## `repos`

This holds the bare clones the worktrees are checked out from: `tasks/` and `workflows/` here, and the `memory` and `tasks` worktrees each project template adds. workspace-ansible clones them at every start.

### `memory`

I use [`mnemonic`](https://github.com/danielmarbach/mnemonic) MCP server as a ubiquitous memory system for agents. Each project checks out its own branch of the `memory` repository for its memories. Workspaces with the same GitHub account share a user-level vault mounted at `~/mnemonic-vault`. The vault is a checkout of `main` from that account's private `memory` repository.

I depart from the normal usage documented by `mnemonic` and use one memory vault for all repos in a project, git ignoring any .mnemonic folder globally.

Agents store observations and ephemeral handoffs and notes using mnemonic. Anything more permanent is a doc, task, Skill, or in the AGENTS.md.

## `tasks`

This is the worktree of the workspace's branch, `workspace/{workspace}`, of the `tasks` repository.

## `workflows`

Every workspace can run workflows using [Dagu](https://dagu.sh).

Local workflows are stored in a branch of my [`workflows` repository](https://github.com/wyrd-company/workflows). workspace-ansible checks out both branches into their bind-mounted folders at every start, and creates the local branch from the template on `main` if it doesn't exist yet. The local branch has the following structure:

```/workflows/local
├── bin/     # Scripts called by the local dags, on the Dagu PATH
├── dags/    # Local workflows - what actually runs
├── tests/   # Any test scripts for your local workflows
└── wiki/    # Documentation for local workflows
```

Shared sub-dag workflows, scripts, and tests are in the `main` branch/folder:

```/workflows/main
├── bin       # Scripts used by the sub-dags, on the Dagu PATH
├── sub-dags  # Shared sub-dag workflows
├── template  # Toha template for new local branches
└── tests
```

`main` is read only in the container; open a thread in the workspace that owns `workflows` to change shared workflows, and use `worktrees/local/` only for this workspace's `workspace/{workspace}` branch.

## `workspace`

This folder contains the actual devcontainer workspace, bind mounted to `/workspace`.

It could be a single monorepo. It could be an umbrella folder containing multiple repositories.

## `AGENTS.md`

`workspace/AGENTS.md` is the core context for the workspace provided to the agents. It contains workspace specific information.
