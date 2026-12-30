# workspace-template
A toha template for Wyrd workspaces

The interview asks for an optional workspace remote URL. Toha initializes the generated workspace as a Git repository even when the URL is empty, so it can save `.toha.json` for template tracking and updates. An existing repository is left unchanged.

`skills/` starts empty and mounts read-write at `/skills` for workspace-wide skill overlays; see the [instructions standard](https://github.com/wyrd-company/skills/blob/main/standards/references/instructions.md) for what belongs there.

The interview also asks for an optional `upstream_org`, the GitHub account the workspace's repositories were forked from. It defaults to empty, and you leave it empty when the repositories are not forks. It is rendered into `config.yml` (`/etc/workspace/config.yml`) as `upstream_org`. See [A workspace on forks](https://github.com/wyrd-company/skills/blob/main/standards/references/workspace.md#a-workspace-on-forks).

The interview also asks for an optional `broam_url`, the address of the [Broam](https://github.com/wyrd-company/broam) service that divides the weekly limits of the coding agents' subscriptions into budgets. It defaults to `https://broam.internal`. To leave Broam out of the workspace, answer with a space at the prompt, or with an empty text in an answers file. See [Broam](docs/workspaces.md#broam).

The interview asks which Docker network the container joins, with `homelab` as the default (`default_network` in `template.yml`). The answer sets `--network` and the network alias `<workspace>.<network>.internal` in `runArgs`, and a name Docker would not accept stops the interview. See [Network](docs/devcontainers.md#network).

The interview asks whether to allow Chrome's sandbox (`browser_sandbox`, yes by default). Yes starts the container with the host's seccomp profile at `/workspaces/.shared/seccomp/browser-sandbox.json`, which the host must provide. See [Seccomp profile](docs/devcontainers.md#seccomp-profile).

T3Code's per-workspace state is mounted from three directories under `state/t3/` (`userdata/`, `scratch/`, and `worktrees/`). Existing workspaces created from earlier releases mounted `state/t3/` directly at `~/.t3/userdata`: stop the workspace container and run `scripts/migrate-t3-state.py` on the host before upgrading, or T3Code will start with an empty `state/t3/userdata/`. See [Migrating from earlier releases](docs/workspaces.md#migrating-from-earlier-releases).

- [Workspaces](docs/workspaces.md): the file tree and what a backup holds.
- [Devcontainers](docs/devcontainers.md): the container, provisioning and host prerequisites.

## Tests

`python3 -m unittest discover -s tests` also checks `scripts/browser-sandbox-seccomp.py` (with its downloads stubbed) and `scripts/migrate-t3-state.py`, and renders the template with `toha` for every Docker option, with no SDKs, each SDK alone and all of them, and parses each JSON file it writes as JSONC (comments and trailing commas allowed, duplicate keys rejected). A dropped comma between Jinja conditionals otherwise shows up only when a devcontainer fails to rebuild. It needs only `toha` and `python3`, and also renders with `upstream_org` set and empty and checks `config.yml`, and with the default and a non-default Docker network. It takes about a second: run it before every commit to `template/` and before tagging.

`tests/provisioning.sh` renders the template and checks its `customizations.menagerie` block against Menagerie's schema, the workspace name rule, and that nothing checks the container at start. It needs `toha`, `dcbuild`, `jq`, and `python3` with `jsonschema` on `PATH`, and `MENAGERIE_SCHEMA` set to Menagerie's `docs/user/reference/provisioning-declaration.schema.json`. Run it in a sandbox.
