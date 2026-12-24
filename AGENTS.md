# Workspace template

The Toha template that workspaces are created from and upgraded with. Files under `template/` are rendered into each workspace, so `template/workspace/AGENTS.md` instructs agents in those workspaces, not agents working on this repository.

## Dependency updates release cooldown

Update what we maintain as soon as a release is published; the [dependency security standard](https://github.com/wyrd-company/skills/blob/main/standards/references/dependency-security.md) exempts it from the 3-day release cooldown:

- `ghcr.io` images and Features under `wyrd-company`, `boblangley` or `TheLangleys`
- [mnemonic](https://github.com/danielmarbach/mnemonic) (`@danielmarbach/mnemonic-mcp`), where one of us is a maintainer
- Releases taken directly from GitHub repositories owned by `wyrd-company`, `boblangley` or `TheLangleys`

Go by the name a package is published under, not the source repository it claims. Every other dependency still waits.
