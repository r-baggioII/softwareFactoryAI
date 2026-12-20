"""Previews: the container's hardening, readiness, and a real one on the Compose stack."""

import io
import shutil
import subprocess
import tarfile
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sfai_developer.sandbox import ExecResult
from sfai_orchestrator.preview import PreviewError, Previews, PreviewSettings, container
from sfai_orchestrator.settings import ROOT
from sfai_schemas import PreviewConfig

STATIC = PreviewConfig(command="node /opt/sfai/preview/static-server.mjs web")


def tar_of(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def settings(tmp_path: Path, **overrides: object) -> PreviewSettings:
    values: dict[str, object] = {
        "image": "img",
        "network": "sfai_preview",
        "directory": tmp_path / "previews",
        "tools": ROOT / "platform" / "preview",
        "gateway": "http://gateway",
        "public_url": "http://{key}.preview.localhost:18090",
        "ready_timeout_s": 1,
    }
    return PreviewSettings(**(values | overrides))  # type: ignore[arg-type]


class FakeDocker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str, check: bool = True, **_: object) -> ExecResult:
        self.calls.append(args)
        return ExecResult(0, "server log", "")


def test_a_preview_is_hardened_and_mounts_the_branch_read_only(tmp_path: Path) -> None:
    docker = FakeDocker()
    answers = httpx.MockTransport(lambda request: httpx.Response(200, text="<html>"))
    previews = Previews(
        settings(tmp_path),
        archive=lambda repo, branch: (tar_of({"web/index.html": "<h1>hi</h1>"}), "abc123"),
        docker=docker,
        http=httpx.Client(transport=answers),
    )
    item = uuid4()
    preview = previews.deploy(item, "acme/shop", f"ai/{item}", STATIC)
    assert preview.url == f"http://{item.hex}.preview.localhost:18090"
    assert preview.internal_url == f"http://sfai-preview-{item.hex}:8080"
    assert preview.commit == "abc123"
    assert (tmp_path / "previews" / str(item) / "web" / "index.html").read_text() == "<h1>hi</h1>"
    run = next(c for c in docker.calls if c[0] == "run")
    flags = " ".join(run)
    for flag in (
        "--network sfai_preview", "--user 1001:1001", "--read-only", "--cap-drop ALL",
        "--security-opt no-new-privileges", "--pids-limit 256",
        f"{tmp_path / 'previews' / str(item)}:/srv/app:ro",
    ):  # fmt: skip
        assert flag in flags
    assert "-e PORT=8080" in flags and "KEY" not in flags  # no secrets, only the port
    assert run[-3:] == ("sh", "-c", STATIC.command)
    # The earlier preview of the item goes first.
    assert docker.calls[0] == ("rm", "-f", container(item))


def test_a_preview_that_never_answers_is_removed(tmp_path: Path) -> None:
    docker = FakeDocker()
    down = httpx.MockTransport(lambda request: httpx.Response(502))
    previews = Previews(
        settings(tmp_path),
        archive=lambda repo, branch: (tar_of({"a.txt": "x"}), "abc"),
        docker=docker,
        http=httpx.Client(transport=down),
    )
    item = uuid4()
    with pytest.raises(PreviewError, match="server log"):
        previews.deploy(item, "acme/shop", f"ai/{item}", STATIC)
    assert docker.calls[-1] == ("rm", "-f", container(item))
    assert not (tmp_path / "previews" / str(item)).exists()


def test_paths_out_of_the_tree_are_refused(tmp_path: Path) -> None:
    previews = Previews(
        settings(tmp_path),
        archive=lambda repo, branch: (tar_of({"../escape.txt": "x"}), "abc"),
        docker=FakeDocker(),
    )
    with pytest.raises(tarfile.OutsideDestinationError):
        previews.deploy(uuid4(), "acme/shop", "ai/x", STATIC)
    assert not (tmp_path / "escape.txt").exists()


def _stack_ready() -> str | None:
    if shutil.which("docker") is None:
        return "no docker"
    image = subprocess.run(
        ["docker", "image", "inspect", "sfai/whiteboard-sandbox:dev"], capture_output=True
    )
    if image.returncode:
        return "no sandbox image (make sandbox-image)"
    try:
        httpx.get("http://127.0.0.1:18090/healthz", timeout=2).raise_for_status()
    except httpx.HTTPError:
        return "no preview gateway (make up)"
    return None


@pytest.mark.skipif(bool(_stack_ready()), reason=_stack_ready() or "")
def test_a_real_preview_through_the_gateway_and_offline(tmp_path: Path) -> None:
    item = uuid4()
    previews = Previews(
        PreviewSettings(
            image="sfai/whiteboard-sandbox:dev",
            network="sfai_preview",
            directory=ROOT / ".work" / "previews-test",
            tools=ROOT / "platform" / "preview",
            gateway="http://127.0.0.1:18090",
            public_url="http://{key}.preview.localhost:18090",
        ),
        archive=lambda repo, branch: (
            tar_of({"web/index.html": "<h1>preview</h1>", "secret.txt": "not served"}),
            "abc",
        ),
    )
    try:
        previews.deploy(item, "acme/shop", f"ai/{item}", STATIC)
        host = {"Host": f"{item.hex}.preview.localhost"}
        page = httpx.get("http://127.0.0.1:18090/", headers=host)
        assert page.text == "<h1>preview</h1>"
        # Only web/ is served; the rest of the branch is not.
        assert httpx.get("http://127.0.0.1:18090/../secret.txt", headers=host).status_code == 404
        offline = subprocess.run(
            ["docker", "exec", container(item), "node", "-e",
             "fetch('https://example.com').then(()=>console.log('online'),()=>console.log('offline'))"],
            capture_output=True, text=True, check=True,
        )  # fmt: skip
        assert offline.stdout.strip() == "offline"
    finally:
        previews.remove(item)
    assert not (ROOT / ".work" / "previews-test" / str(item)).exists()
