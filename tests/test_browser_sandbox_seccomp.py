"""scripts/browser-sandbox-seccomp.py: Docker's default for the Engine release plus Chrome's four rules."""

import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/browser-sandbox-seccomp.py"
spec = importlib.util.spec_from_file_location("browser_sandbox_seccomp", SCRIPT)
generator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generator)

GO_MOD = "require (\n\tgithub.com/moby/profiles/seccomp v0.2.4 // sample\n)\n"
DEFAULT = {"defaultAction": "SCMP_ACT_ERRNO", "syscalls": [{"names": ["read"], "action": "SCMP_ACT_ALLOW"}]}


class GeneratorTests(unittest.TestCase):
    def run_generator(self, version):
        urls = []

        def fetch(url):
            urls.append(url)
            return GO_MOD if url.endswith("go.mod") else json.dumps(DEFAULT)

        out = io.StringIO()
        with mock.patch.object(generator, "fetch", fetch), mock.patch.object(sys, "argv", ["x", version]), \
                mock.patch.object(sys, "stdout", out):
            generator.main()
        return json.loads(out.getvalue()), urls

    def test_uses_the_profiles_version_the_engine_release_vendors(self):
        _, urls = self.run_generator("29.9.3")
        self.assertEqual(urls, [
            "https://raw.githubusercontent.com/moby/moby/docker-v29.9.3/go.mod",
            "https://raw.githubusercontent.com/moby/profiles/seccomp/v0.2.4/seccomp/default.json",
        ])

    def test_adds_only_the_namespaces_chrome_creates(self):
        profile, _ = self.run_generator("29.9.3")
        self.assertEqual(profile["syscalls"][0], DEFAULT["syscalls"][0])
        added = [(rule["names"], rule["args"]) for rule in profile["syscalls"][1:]]
        arg = lambda mask, flags: [{"index": 0, "value": mask, "valueTwo": flags, "op": "SCMP_CMP_MASKED_EQ"}]
        self.assertEqual(added, [
            (["unshare"], arg(0x7E020080, 0x10000000)),
            (["clone"], arg(0x7E020000, 0x10000000)),
            (["clone"], arg(0x7E020000, 0x70000000)),
            (["clone"], arg(0x7E020000, 0x20000000)),
        ])

    def test_unshare_refuses_a_time_namespace_beside_the_user_namespace(self):
        profile, _ = self.run_generator("29.9.3")
        clone_newtime = 0x80
        for rule in profile["syscalls"][1:]:
            (condition,) = rule["args"]
            allowed = lambda flags: flags & condition["value"] == condition["valueTwo"]
            self.assertTrue(allowed(condition["valueTwo"]))
            if rule["names"] == ["unshare"]:
                self.assertFalse(allowed(condition["valueTwo"] | clone_newtime))
            else:
                # In clone, that bit belongs to the exit signal, so clone's mask leaves it free.
                self.assertTrue(allowed(condition["valueTwo"] | clone_newtime))

    def test_rejects_a_version_that_is_not_an_engine_release(self):
        with mock.patch.object(sys, "argv", ["x", "latest"]), self.assertRaises(SystemExit):
            generator.main()


if __name__ == "__main__":
    unittest.main()
