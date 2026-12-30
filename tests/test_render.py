"""Render the template with toha for a matrix of answers and parse every JSON file it writes.

devcontainer.json and the other JSON files are JSONC, with comments and trailing commas. Jinja conditionals
make it easy to drop a comma, and nothing else notices until a rebuild fails. Needs toha on PATH and nothing
else: python3 -m unittest discover -s tests
"""

import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
SDKS = ["bun", "dart", "dotnet", "flutter", "go", "node", "python", "rust"]
DOCKER = ["none", "docker-in-docker", "docker-outside-of-docker"]


def strip_jsonc(text):
    """Remove comments and trailing commas, leaving strings alone."""
    out, i, n, in_string = [], 0, len(text), False
    while i < n:
        c = text[i]
        if in_string:
            out.append(c)
            if c == "\\":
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
            i = text.index("*/", i) + 2
            continue
        else:
            out.append(c)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def no_duplicate_keys(pairs):
    keys = [key for key, _ in pairs]
    duplicates = sorted({key for key in keys if keys.count(key) > 1})
    if duplicates:
        raise ValueError(f"duplicate keys: {duplicates}")
    return dict(pairs)


def parse_jsonc(path):
    return json.loads(strip_jsonc(path.read_text()), object_pairs_hook=no_duplicate_keys)


def answer_sets():
    sdk_sets = [[], SDKS] + [[sdk] for sdk in SDKS]
    for docker, sdks in itertools.product(DOCKER, sdk_sets):
        yield {"sdks": sdks, "docker": docker, "enable_gpu": False}
    yield {"sdks": SDKS, "docker": "docker-in-docker", "enable_gpu": True}


@unittest.skipUnless(shutil.which("toha"), "needs toha")
class RenderedJsonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="render-test-")
        root = Path(cls.temp.name)
        cls.env = {**os.environ, **{
            f"XDG_{name}_HOME": str(root / "toha" / name.lower()) for name in ("CONFIG", "DATA", "STATE", "CACHE")}}
        (root / "toha/config/toha").mkdir(parents=True)
        cls.root = root

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def render(self, index, answers):
        target = self.root / "targets" / f"w{index}"
        answers_file = self.root / f"answers-{index}.json"
        answers_file.write_text(json.dumps(
            {"template": str(REPO), "answers": {"remote": "", **answers}}))
        result = subprocess.run(["toha", "apply", str(REPO), str(target), "--answers", str(answers_file)],
                                env=self.env, text=True, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return target

    def test_every_rendered_json_file_parses(self):
        for index, answers in enumerate(answer_sets()):
            with self.subTest(**answers):
                target = self.render(index, answers)
                files = [path for path in target.rglob("*")
                         if path.suffix in (".json", ".code-workspace") and path.name != ".toha.json"]
                self.assertIn(target / ".devcontainer/devcontainer.json", files)
                for path in files:
                    try:
                        parse_jsonc(path)
                    except ValueError as error:  # JSONDecodeError is a ValueError
                        self.fail(f"{path.relative_to(target)} for {answers}: {error}")

    def test_container_timezone_follows_the_answer(self):
        for index, answers, expected in (
            ("timezone-default", {}, "America/Los_Angeles"),
            ("timezone-custom", {"timezone": "Europe/Paris"}, "Europe/Paris"),
        ):
            with self.subTest(**answers):
                target = self.render(index, answers)
                devcontainer = parse_jsonc(target / ".devcontainer/devcontainer.json")
                self.assertEqual(devcontainer["containerEnv"]["TZ"], expected)

    def test_features_follow_the_answers(self):
        features = parse_jsonc(self.render("features", {"sdks": ["go"], "docker": "docker-outside-of-docker"})
                               / ".devcontainer/devcontainer.json")["features"]
        self.assertIn("ghcr.io/wyrd-company/devcontainers/go:latest", features)
        self.assertIn("ghcr.io/wyrd-company/devcontainers/docker-outside-of-docker:latest", features)
        self.assertNotIn("ghcr.io/devcontainers/features/rust:1", features)

    def test_grok_cli_feature_is_omitted(self):
        features = parse_jsonc(self.render("no-grok", {}) / ".devcontainer/devcontainer.json")["features"]
        self.assertFalse(any("grok" in ref.lower() for ref in features))

    def test_kiroshi_agent_follows_controller_origin_and_uses_latest_feature(self):
        feature_ref = "ghcr.io/wyrd-company/kiroshi-features/kiroshi:latest"
        feature_prefix = "ghcr.io/wyrd-company/kiroshi-features/kiroshi"
        origin = "https://controller.example.lan:8443"
        with self.subTest(case="kiroshi-default"):
            config = parse_jsonc(self.render("kiroshi-default", {}) / ".devcontainer/devcontainer.json")
            self.assertEqual(config["features"][feature_ref],
                             {"role": "agent", "controllerOrigin": "https://kiroshi.lan"})

        with self.subTest(case="kiroshi-blank"):
            target = self.render("kiroshi-blank", {"kiroshi_controller_origin": "   "})
            config = parse_jsonc(target / ".devcontainer/devcontainer.json")
            self.assertFalse(any(ref.startswith(feature_prefix) for ref in config["features"]))
            self.assertFalse(any(key.startswith("KIROSHI_") for key in config["containerEnv"]))
            self.assertFalse([mount for mount in config["mounts"] if mount["target"] == "/var/lib/kiroshi"])

        target = self.render("kiroshi-enabled", {
            "kiroshi_controller_origin": f"  {origin}  ",
        })
        config = parse_jsonc(target / ".devcontainer/devcontainer.json")
        features = {ref: opts for ref, opts in config["features"].items() if ref.startswith(feature_prefix)}
        self.assertEqual(
            features,
            {
                feature_ref: {
                    "role": "agent",
                    "controllerOrigin": origin,
                }
            },
        )
        self.assertFalse(any(key.startswith("KIROSHI_") for key in config["containerEnv"]))
        # At the Feature's own target, so that it replaces the Feature's Docker volume.
        self.assertIn({"source": "${localWorkspaceFolder}/state/kiroshi", "target": "/var/lib/kiroshi",
                       "type": "bind"}, config["mounts"])

    def test_kiroshi_state_folder_exists_and_its_key_stays_out_of_git(self):
        target = self.render("kiroshi-state", {"kiroshi_controller_origin": "https://controller.example.lan"})
        state = target / "state/kiroshi"
        self.assertTrue((state / ".gitignore").is_file())
        (state / "agent-key.pem").write_text("key\n")
        (state / "credentials").mkdir()
        (state / "credentials/pairing.json").write_text("{}\n")
        status = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "-uall", "--", "state/kiroshi"],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(status.stdout.splitlines(), ["?? state/kiroshi/.gitignore"])

    def test_git_identity_records_are_mounted_with_the_agent_and_stay_out_of_git(self):
        mount = {"source": "${localWorkspaceFolder}/state/git-identity",
                 "target": "/home/vscode/.local/state/kiroshi-git-identity", "type": "bind"}
        target = self.render("git-identity", {})
        self.assertIn(mount, parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"])
        state = target / "state/git-identity"
        (state / "threads").mkdir()
        (state / "threads/thread.json").write_text("{}\n")
        status = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "-uall", "--", "state/git-identity"],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(status.stdout.splitlines(), ["?? state/git-identity/.gitignore"])

        disabled = self.render("git-identity-off", {"kiroshi_controller_origin": ""})
        self.assertNotIn(mount, parse_jsonc(disabled / ".devcontainer/devcontainer.json")["mounts"])
        self.assertNotIn("kiroshi-git-identity", (disabled / ".devcontainer/local/install.sh").read_text())

    def test_homebrew_feature_skips_core_checkout_and_runs_before_local(self):
        target = self.render("homebrew", {})
        features = parse_jsonc(target / ".devcontainer/devcontainer.json")["features"]
        homebrew = [feature for feature in features if "/homebrew:" in feature]
        # Ours does not clone the 1.5 GB homebrew/core tap into the image; meaningful-ooo's does.
        self.assertEqual(homebrew, ["ghcr.io/wyrd-company/devcontainers/homebrew:1"])
        local = parse_jsonc(target / ".devcontainer/local/devcontainer-feature.json")
        self.assertIn("ghcr.io/wyrd-company/devcontainers/homebrew", local["installsAfter"])

    def test_rust_mounts_only_cargo_caches_and_keeps_rustup_first_on_path(self):
        target = self.render("rust", {"sdks": ["rust"]})
        devcontainer = parse_jsonc(target / ".devcontainer/devcontainer.json")
        cargo_mounts = [mount for mount in devcontainer["mounts"] if mount["target"].startswith("/usr/local/cargo")]
        self.assertEqual(cargo_mounts, [
            {"source": "/workspaces/.shared/caches/cargo/registry", "target": "/usr/local/cargo/registry",
             "type": "bind"},
            {"source": "/workspaces/.shared/caches/cargo/git", "target": "/usr/local/cargo/git", "type": "bind"},
        ])  # Never CARGO_HOME itself: bin/ holds the rust feature's rustup proxies.
        self.assertEqual(devcontainer["features"]["ghcr.io/devcontainers/features/rust:1"],
                         {"targets": "wasm32-unknown-unknown"})
        local = parse_jsonc(target / ".devcontainer/local/devcontainer-feature.json")
        self.assertEqual(local["containerEnv"]["PATH"], "/usr/local/cargo/bin:${PATH}")

    def test_rust_targets_follow_the_answer(self):
        features = lambda answers: parse_jsonc(
            self.render(f"rust-{len(answers)}", answers) / ".devcontainer/devcontainer.json")["features"]
        self.assertEqual(features({"sdks": ["rust"], "rust_targets": "wasm32-unknown-unknown, wasm32-wasip1"})
                         ["ghcr.io/devcontainers/features/rust:1"],
                         {"targets": "wasm32-unknown-unknown,wasm32-wasip1"})
        self.assertEqual(features({"sdks": ["rust"], "rust_targets": "", "docker": "none"})
                         ["ghcr.io/devcontainers/features/rust:1"], {})

    def test_no_cargo_mounts_or_path_without_rust(self):
        target = self.render("no-rust", {"sdks": ["go"]})
        mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
        self.assertFalse([mount for mount in mounts if "cargo" in mount["target"]])
        self.assertNotIn("containerEnv", parse_jsonc(target / ".devcontainer/local/devcontainer-feature.json"))

    def test_mnemonic_vault_uses_lowercase_org(self):
        target = self.render("mnemonic", {"org": "AcmeCorp", "upstream_org": "upstream-org"})
        mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
        self.assertEqual([mount for mount in mounts if mount["target"] == "/home/vscode/mnemonic-vault"], [{
            "source": "/workspaces/.shared/mnemonic-vaults/acmecorp",
            "target": "/home/vscode/mnemonic-vault",
            "type": "bind",
        }])

    def test_workspace_skills_are_empty_and_mounted_read_write(self):
        target = self.render("skills", {})
        skills = target / "skills"
        self.assertTrue(skills.is_dir())
        self.assertEqual(list(skills.iterdir()), [])
        mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
        skills_mounts = [mount for mount in mounts if mount["target"].split(",")[0] == "/skills"]
        self.assertEqual(skills_mounts, [{
            "source": "${localWorkspaceFolder}/skills",
            "target": "/skills",
            "type": "bind",
        }])  # A bind mount is read-write by default; no read-only option or target suffix.

    def test_local_feature_lists_every_home_mount(self):
        """The local feature creates the parents of these targets as the user; Docker would create them as root."""
        home = "/home/vscode/"
        for index, answers in enumerate(answer_sets()):
            with self.subTest(**answers):
                target = self.render(f"home-mounts-{index}", answers)
                mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
                mounted = {mount["target"].split(",")[0][len(home):] for mount in mounts
                           if mount["target"].startswith(home)}
                install = (target / ".devcontainer/local/install.sh").read_text()
                listed = re.search(r"^home_mount_targets=\(\n(.*?)\n\)", install, re.S | re.M)
                self.assertIsNotNone(listed, "install.sh has no home_mount_targets array")
                self.assertEqual(sorted(listed.group(1).split()), sorted(mounted))


    def config(self, index, answers):
        text = (self.render(index, answers) / "config.yml").read_text()
        return dict(line.split(": ", 1) if ": " in line else (line.rstrip(":"), "") for line in text.splitlines())

    def test_sdks_are_rendered_as_one_yaml_list(self):
        text = (self.render("sdks-list", {"sdks": ["node", "python"]}) / "config.yml").read_text()
        self.assertIn("sdks:\n  - node\n  - python\n", text)

    def test_docker_option_is_rendered_into_config_yml(self):
        self.assertEqual(self.config("docker-default", {})["docker"], "none")
        for option in DOCKER:
            with self.subTest(docker=option):
                self.assertEqual(self.config(f"docker-{option}", {"docker": option})["docker"], option)

    def test_upstream_org_is_rendered_when_set(self):
        config = self.config("upstream-set", {"org": "fork-org", "upstream_org": "upstream-org"})
        self.assertEqual(config["org"], "fork-org")
        self.assertEqual(config["upstream_org"], '"upstream-org"')

    def test_upstream_org_is_empty_by_default(self):
        self.assertEqual(self.config("upstream-empty", {})["upstream_org"], '""')
        self.assertEqual(self.config("upstream-blank", {"upstream_org": ""})["upstream_org"], '""')

    def test_broam_address_has_a_default_and_may_be_empty(self):
        self.assertEqual(self.config("broam-default", {})["broam_url"], '"https://broam.internal"')
        self.assertEqual(self.config("broam-empty", {"broam_url": ""})["broam_url"], '""')
        self.assertEqual(self.config("broam-blank", {"broam_url": "  "})["broam_url"], '""')
        self.assertEqual(self.config("broam-set", {"broam_url": " https://broam.example.com "})["broam_url"],
                         '"https://broam.example.com"')

    def test_dagu_binds_loopback_and_uses_workspace_dagu_caddy_snippet(self):
        for slug, domain, expected_policy in (
            ("dagu-alpha", "app.alpha.internal", "alpha_users"),
            ("dagu-underscore-ws", "my_app.alpha.internal", "alpha_users"),
            ("dagu-beta-case", "Mixed.Beta.Internal", "beta_users"),
            ("dagu-hyphen", "box.my-org.example", "my_org_users"),
            ("dagu-nested", "sub.deep.gamma.test", "gamma_users"),
        ):
            with self.subTest(domain=domain):
                target = self.render(slug, {"domain_name": domain})
                devcontainer = parse_jsonc(target / ".devcontainer/devcontainer.json")
                self.assertEqual(
                    devcontainer["features"]["ghcr.io/wyrd-company/devcontainers/dagu:latest"]["host"],
                    "127.0.0.1",
                )
                run_args = devcontainer["runArgs"]
                self.assertIn(f"caddy_1=workflows.{domain}", run_args)
                self.assertIn(f"caddy_1.import=workspace_dagu {expected_policy} {{{{upstreams 18080}}}}", run_args)
                self.assertNotIn("caddy_1.reverse_proxy={{upstreams 8080}}", run_args)

    def test_browser_sandbox_seccomp_profile_is_on_by_default(self):
        devcontainer = parse_jsonc(self.render("sandbox-default", {}) / ".devcontainer/devcontainer.json")
        self.assertEqual(devcontainer["securityOpt"], ["seccomp=/workspaces/.shared/seccomp/browser-sandbox.json"])

    def test_browser_sandbox_seccomp_profile_can_be_turned_off(self):
        devcontainer = parse_jsonc(self.render("sandbox-off", {"browser_sandbox": False})
                                   / ".devcontainer/devcontainer.json")
        self.assertNotIn("securityOpt", devcontainer)

    def test_browser_sandbox_seccomp_profile_is_left_to_the_go_feature(self):
        devcontainer = parse_jsonc(self.render("sandbox-go", {"sdks": ["go"]}) / ".devcontainer/devcontainer.json")
        self.assertNotIn("securityOpt", devcontainer)  # the go feature sets seccomp=unconfined for its debugger

    def test_browser_sandbox_seccomp_profile_is_left_out_of_docker_in_docker(self):
        devcontainer = parse_jsonc(self.render("sandbox-dind", {"docker": "docker-in-docker"})
                                   / ".devcontainer/devcontainer.json")
        self.assertNotIn("securityOpt", devcontainer)  # privileged: Docker applies no seccomp unless given one

    def test_t3_browser_tools_are_a_shared_cache(self):
        mounts = parse_jsonc(self.render("t3-tools", {}) / ".devcontainer/devcontainer.json")["mounts"]
        self.assertIn({"source": "/workspaces/.shared/caches/t3-tools", "target": "/home/vscode/.t3/tools",
                       "type": "bind"}, mounts)

    def test_user_services_mount_has_a_source_and_ignores_runtime_files(self):
        target = self.render("user-services", {})
        mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
        self.assertIn({
            "source": "${localWorkspaceFolder}/state/user-services",
            "target": "/home/vscode/.local/state/user-services",
            "type": "bind",
        }, mounts)
        state = target / "state/user-services"
        self.assertTrue((state / ".gitignore").is_file())
        (state / "example").mkdir()
        (state / "example/run").write_text("#!/bin/sh\n")
        status = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "-uall", "--", "state/user-services"],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(status.stdout.splitlines(), ["?? state/user-services/.gitignore"])

    def test_workspace_manager_mount_has_a_source_and_ignores_reconciliation_state(self):
        target = self.render("workspace-manager", {})
        mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
        self.assertIn({
            "source": "${localWorkspaceFolder}/state/workspace-manager",
            "target": "/home/vscode/.local/state/workspace-manager",
            "type": "bind",
        }, mounts)
        state = target / "state/workspace-manager"
        (state / "standard.json").write_text("{}")
        (state / "standard.json.tmp").write_text("{}")
        status = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "-uall", "--", "state/workspace-manager"],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(status.stdout.splitlines(), ["?? state/workspace-manager/.gitignore"])

    def test_t3_state_mounts_userdata_scratch_and_worktrees_and_ignores_runtime_files(self):
        target = self.render("t3-state", {})
        mounts = parse_jsonc(target / ".devcontainer/devcontainer.json")["mounts"]
        t3_state_mounts = [mount for mount in mounts if mount["source"].startswith("${localWorkspaceFolder}/state/t3")]
        self.assertEqual(t3_state_mounts, [
            {"source": "${localWorkspaceFolder}/state/t3/userdata", "target": "/home/vscode/.t3/userdata",
             "type": "bind"},
            {"source": "${localWorkspaceFolder}/state/t3/scratch", "target": "/home/vscode/.t3/scratch",
             "type": "bind"},
            {"source": "${localWorkspaceFolder}/state/t3/worktrees", "target": "/home/vscode/.t3/worktrees",
             "type": "bind"},
        ])
        for rel in (
            "state/t3/.gitignore",
            "state/t3/userdata/.gitignore",
            "state/t3/scratch/.gitignore",
            "state/t3/worktrees/.gitignore",
        ):
            self.assertTrue((target / rel).is_file(), f"missing {rel}")

        # Runtime files under state/t3/{userdata,scratch,worktrees} and stray files in state/t3 stay out of backups.
        (target / "state/t3/stray.txt").write_text("stray\n")
        (target / "state/t3/userdata/statev2.sqlite").write_bytes(b"db")
        (target / "state/t3/scratch/note.txt").write_text("scratch\n")
        (target / "state/t3/worktrees/repo").mkdir()
        (target / "state/t3/worktrees/repo/file.txt").write_text("wt\n")
        status = subprocess.run(
            ["git", "-C", str(target), "status", "--porcelain", "-uall", "--", "state/t3"],
            text=True, capture_output=True, check=True,
        )
        self.assertEqual(
            sorted(status.stdout.splitlines()),
            [
                "?? state/t3/.gitignore",
                "?? state/t3/scratch/.gitignore",
                "?? state/t3/userdata/.gitignore",
                "?? state/t3/worktrees/.gitignore",
            ],
        )

    def run_args(self, slug, answers):
        return parse_jsonc(self.render(slug, answers) / ".devcontainer/devcontainer.json")["runArgs"]

    def test_network_defaults_to_homelab(self):
        run_args = self.run_args("network-default", {})
        self.assertIn("--network=homelab", run_args)
        alias = run_args[run_args.index("--network-alias") + 1]
        self.assertEqual(alias, "wnetwork-default.wyrd-company.homelab.internal")

    def test_network_and_alias_follow_the_answer(self):
        run_args = self.run_args("network-custom", {"network": "Acme_net-2.x", "org": "acme-org"})
        self.assertIn("--network=Acme_net-2.x", run_args)
        self.assertNotIn("--network=homelab", run_args)
        alias = run_args[run_args.index("--network-alias") + 1]
        self.assertEqual(alias, "wnetwork-custom.acme-org.Acme_net-2.x.internal")
        self.assertFalse([arg for arg in run_args if "homelab" in arg])

    def test_network_rejects_names_docker_would_not_accept(self):
        for slug, network in (
            ("net-bad-space", "bad net"),
            ("net-bad-leading-hyphen", "-net"),
            ("net-bad-leading-dot", ".net"),
            ("net-bad-quote", 'a"b'),
            ("net-bad-slash", "a/b"),
            ("net-bad-comma", "a,b"),
        ):
            with self.subTest(network=network):
                target = self.root / "targets" / f"w{slug}"
                answers_file = self.root / f"answers-{slug}.json"
                answers_file.write_text(json.dumps(
                    {"template": str(REPO), "answers": {"remote": "", "network": network}}))
                result = subprocess.run(
                    ["toha", "apply", str(REPO), str(target), "--answers", str(answers_file)],
                    env=self.env, text=True, capture_output=True, timeout=120,
                )
                self.assertNotEqual(result.returncode, 0, f"expected failure for {network!r}")
                self.assertIn("network_name_must_be_a_docker_network_name", result.stdout + result.stderr)
                self.assertFalse(target.exists())

    def test_dagu_auth_policy_rejects_malformed_domains(self):
        for slug, domain in (
            ("bad-root-only", "alpha.internal"),
            ("bad-trailing-dot", "app.alpha.internal."),
            ("bad-leading-dot", ".alpha.internal"),
            ("bad-empty-label", "app..alpha.internal"),
            ("bad-padded", "  app.alpha.test  "),
            ("bad-subdomain-space", "bad app.alpha.test"),
            ("bad-root-space", "app.bad root.internal"),
            ("bad-root-underscore", "app.bad_root.test"),
            ("bad-root-trailing-hyphen", "app.bad-.test"),
            ("bad-root-leading-hyphen", "app.-bad.test"),
            ("bad-tld-leading-hyphen", "app.alpha.-test"),
            ("bad-tld-trailing-hyphen", "app.alpha.test-"),
            ("bad-unicode-casefold", "app.\u212aeta.test"),
        ):
            with self.subTest(domain=domain):
                target = self.root / "targets" / f"w{slug}"
                answers_file = self.root / f"answers-{slug}.json"
                answers_file.write_text(json.dumps(
                    {"template": str(REPO), "answers": {"remote": "", "domain_name": domain}}))
                result = subprocess.run(
                    ["toha", "apply", str(REPO), str(target), "--answers", str(answers_file)],
                    env=self.env, text=True, capture_output=True, timeout=120,
                )
                self.assertNotEqual(result.returncode, 0, f"expected failure for {domain}")
                self.assertIn("domain_name_must_be_a_valid_subdomain_hostname", result.stdout + result.stderr)


class JsoncParserTests(unittest.TestCase):
    """The checks above are only as good as the parser: it must reject what broke 0.3.0."""

    def parse(self, text):
        return json.loads(strip_jsonc(text), object_pairs_hook=no_duplicate_keys)

    def test_accepts_comments_trailing_commas_and_slashes_in_strings(self):
        self.assertEqual(
            self.parse('{\n  // c\n  "a": "unix:///run/x.sock", /* b */\n  "b": [1, 2,],\n}'),
            {"a": "unix:///run/x.sock", "b": [1, 2]})

    def test_rejects_a_missing_comma(self):
        with self.assertRaises(ValueError):
            self.parse('{\n  "a": {\n  }\n  "b": {}\n}')

    def test_rejects_duplicate_keys(self):
        with self.assertRaisesRegex(ValueError, "duplicate keys"):
            self.parse('{"a": 1, "a": 2}')


if __name__ == "__main__":
    unittest.main()
