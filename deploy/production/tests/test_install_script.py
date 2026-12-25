"""install.sh against release files in a folder, with stand-ins for Docker and pandaryctl."""

import hashlib
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "install.sh"
VERSION = "9.1.0-beta.2"

# Cosign runs through Docker: record the call, and refuse when the test says so.
DOCKER = """#!/bin/sh
echo "$@" >> "$LOG"
case "$*" in *verify-blob*) exit "${SIGNATURE:-0}" ;; esac
"""
PANDARYCTL = '#!/bin/sh\nprintf "pandaryctl"; printf " %s" "$@"; echo\n'


class Machine:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.tools = root / "tools"
        self.release = root / "release"
        self.config = root / "etc"
        self.log = root / "docker.log"
        for folder in (self.tools, self.release, self.config):
            folder.mkdir()
        self.tool("docker", DOCKER)
        self.tool("uname", '#!/bin/sh\ncase "$1" in -m) echo x86_64 ;; *) echo Linux ;; esac\n')
        self.tool("getent", '#!/bin/sh\necho "${FOUND:-}"\n')
        self._publish()

    def tool(self, name: str, content: str) -> None:
        path = self.tools / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)

    def _publish(self) -> None:
        inside = self.root / f"pandary-server-v{VERSION}/deploy/production"
        inside.mkdir(parents=True)
        (inside / "pandaryctl").write_text(PANDARYCTL, encoding="utf-8")
        archive = self.release / f"pandary-server-v{VERSION}.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(self.root / f"pandary-server-v{VERSION}", f"pandary-server-v{VERSION}")
        manifest = self.release / f"pandary-release-v{VERSION}.manifest.json"
        manifest.write_text("{}", encoding="utf-8")
        sums = "".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            for path in (archive, manifest)
        )
        (self.release / f"pandary-release-v{VERSION}.SHA256SUMS").write_text(sums)
        for name in ("manifest.json", "SHA256SUMS"):
            (self.release / f"pandary-release-v{VERSION}.{name}.bundle").write_text("{}")

    def started(self, version: str, mode: str = "public") -> None:
        (self.config / "runtime.env").write_text(
            f"PANDARY_RELEASE_VERSION=v{version}\n"
            f"PANDARY_PUBLIC_ORIGIN=https://home.example\nPANDARY_TLS_MODE={mode}\n"
        )

    def installed(self, version: str) -> None:
        self.started(version)
        (self.config / ".key-lifecycle-v2-initialized").touch()

    def run(self, *options: str, **environment: str) -> subprocess.CompletedProcess[str]:
        # The script asks to be root; an unprivileged test stands in for it.
        script = SCRIPT.read_text(encoding="utf-8").replace("(( EUID == 0 ))", "true")
        return subprocess.run(
            ["bash", "-s", "--", "--from", str(self.release), *options],
            input=script,
            env={
                **os.environ,
                "PATH": f"{self.tools}:{os.environ['PATH']}",
                "PANDARY_CONFIG_DIR": str(self.config),
                "LOG": str(self.log),
                **environment,
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ((), "--tls-mode internal --public-origin https://pandary.local"),
        (("--address", "192.168.1.9"), "--tls-mode internal --public-origin https://192.168.1.9"),
        (("--domain", "a.example"), "--tls-mode public --public-origin https://a.example"),
        (("--behind-proxy", "a.example"), "--tls-mode external --public-origin https://a.example"),
    ],
)
def test_a_new_machine_is_checked_and_installed(
    machine: Machine, options: tuple[str, ...], expected: str
) -> None:
    done = machine.run(*options)

    assert done.returncode == 0, done.stderr
    calls = [line for line in done.stdout.splitlines() if line.startswith("pandaryctl")]
    assert calls[0].startswith(f"pandaryctl preflight {expected}")
    assert calls[1].startswith("pandaryctl install --manifest ")
    assert expected in calls[1]
    identity = f"release.yml@refs/tags/v{VERSION}"
    assert identity in machine.log.read_text(encoding="utf-8")


def test_running_it_again_upgrades(machine: Machine) -> None:
    machine.installed("9.0.0")

    done = machine.run()

    assert done.returncode == 0, done.stderr
    assert "pandaryctl upgrade --manifest" in done.stdout
    assert "pandaryctl install" not in done.stdout


def test_the_same_version_is_left_alone(machine: Machine) -> None:
    machine.installed(VERSION)

    done = machine.run()

    assert done.returncode == 0
    assert "already installed" in done.stdout
    assert "pandaryctl upgrade" not in done.stdout


@pytest.mark.parametrize("newer", ["9.1.0-rc.1", "9.1.0-beta.10", "9.1.0", "10.0.0-alpha.1"])
def test_an_older_release_is_refused(machine: Machine, newer: str) -> None:
    machine.installed(newer)

    done = machine.run()

    assert done.returncode == 1
    assert "restore a backup" in done.stderr
    assert "pandaryctl upgrade" not in done.stdout


def test_an_installed_server_keeps_its_address(machine: Machine) -> None:
    machine.installed("9.1.0-alpha.7")

    other = machine.run("--address", "attic.local")
    same = machine.run("--domain", "home.example")

    assert other.returncode == 1
    assert "https://home.example" in other.stderr
    assert "pandaryctl" not in other.stdout
    assert same.returncode == 0, same.stderr
    assert "pandaryctl upgrade" in same.stdout


def test_an_interrupted_installation_goes_on_with_its_address(machine: Machine) -> None:
    machine.started(VERSION)

    done = machine.run()

    assert done.returncode == 0, done.stderr
    assert "--tls-mode public --public-origin https://home.example" in done.stdout


def test_remapped_docker_users_are_refused(machine: Machine) -> None:
    machine.tool("docker", '#!/bin/sh\necho "[name=seccomp name=rootless]"\n')

    done = machine.run()

    assert done.returncode == 1
    assert "rootless" in done.stdout


def test_a_wrong_signature_or_checksum_installs_nothing(machine: Machine) -> None:
    unsigned = machine.run(SIGNATURE="1")
    (machine.release / f"pandary-server-v{VERSION}.tar.gz").write_bytes(b"something else")
    altered = machine.run()

    for refused in (unsigned, altered):
        assert refused.returncode == 1
        assert "nothing was installed" in refused.stderr
        assert "pandaryctl" not in refused.stdout


def test_a_name_that_another_device_has_is_refused(machine: Machine) -> None:
    taken = machine.run(FOUND="203.0.113.7 STREAM pandary.local")
    other = machine.run("--address", "attic.local", FOUND="")

    assert taken.returncode == 1
    assert "203.0.113.7" in taken.stderr
    assert other.returncode == 0, other.stderr


def test_everything_that_is_missing_is_said_at_once(machine: Machine) -> None:
    machine.tool("docker", "#!/bin/sh\nexit 1\n")
    machine.tool("python3", "#!/bin/sh\nexit 1\n")

    done = machine.run()

    assert done.returncode == 1
    assert "Python 3.11 or newer" in done.stdout
    assert "Docker does not answer" in done.stdout
