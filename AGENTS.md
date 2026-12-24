# Workspace template

The Toha template that workspaces are created from and upgraded with. Files under `template/` are rendered into each workspace, so `template/workspace/AGENTS.md` instructs agents in those workspaces, not agents working on this repository.

## Dependency updates release cooldown

Update dependencies from GitHub repositories owned by `wyrd-company`, `boblangley`, or `TheLangleys` as soon as a release is published. We maintain them, so the [dependency security standard](https://github.com/wyrd-company/skills/blob/main/standards/references/dependency-security.md) exempts them from the 3-day release cooldown. Every other dependency still waits.
