"""The pieces that turn Lodestar into one installable Windows program.

None of this runs the installer (that needs Windows; the GitHub build does it). These keep the files that feed it from
drifting apart: the list of route modules, the version in four places, and the settings that make the program open
without a command window and install without an admin prompt.
"""
import importlib
import re
import sys
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import __version__, routes
from app.main import app

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import make_version_info  # noqa: E402
import smoke_test  # noqa: E402


def _on_disk() -> set[str]:
    return {p.stem for p in (ROOT / "app" / "routes").glob("*.py") if p.stem != "__init__"}


def test_the_packaged_app_knows_every_route_module():
    assert set(routes.KNOWN_MODULES) == _on_disk(), "add the new module to KNOWN_MODULES in app/routes/__init__.py"


def test_routes_still_mount_when_the_folder_cannot_be_scanned(monkeypatch):
    scanned = routes.include_all(FastAPI())
    monkeypatch.setattr(routes.pkgutil, "iter_modules", lambda path: iter(()))
    assert scanned and routes.include_all(FastAPI()) == scanned


def test_every_route_the_package_check_asks_for_exists():
    client = TestClient(app)
    for path in smoke_test.ROUTES_THAT_MUST_EXIST:
        code = client.get(path).status_code
        assert code not in (404, 500), f"{path} answered {code}"


def test_the_page_names_the_current_version():
    page = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert f"Lodestar {__version__}." in page


@pytest.mark.parametrize("version,expected", [("5.1", (5, 1, 0, 0)), ("5.1.2", (5, 1, 2, 0)), ("6", (6, 0, 0, 0)), ("5.1rc1", (5, 1, 0, 0))])
def test_version_numbers_for_windows(version, expected):
    assert make_version_info.version_tuple(version) == expected


def test_the_exe_details_carry_the_version_and_parse():
    text = make_version_info.render("5.1")
    assert "filevers=(5, 1, 0, 0)" in text and "'ProductName', 'Lodestar'" in text and "Lodestar.exe" in text

    class Stand:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

    names = "VSVersionInfo FixedFileInfo StringFileInfo StringTable StringStruct VarFileInfo VarStruct".split()
    assert eval(text, {n: Stand for n in names}).kwargs["ffi"].kwargs["filevers"] == (5, 1, 0, 0)


def test_the_program_opens_without_a_command_window_and_is_not_compressed():
    spec = (ROOT / "lodestar.spec").read_text(encoding="utf-8")
    assert "console=False" in spec
    assert spec.count("upx=False") >= 2 and "upx=True" not in spec
    assert "exclude_binaries=True" in spec and "COLLECT(" in spec  # a folder, not a self-unpacking single file
    assert 'name="Lodestar"' in spec and "lodestar.ico" in spec


def test_the_installer_is_per_user_and_one_file():
    iss = (ROOT / "installer" / "lodestar.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss  # no "allow this app to make changes" prompt
    assert "OutputBaseFilename=LodestarSetup" in iss
    assert re.search(r"^AppId=\{\{[0-9A-F-]{36}\}$", iss, re.M), "AppId must stay fixed so updates replace the old copy"
    assert r"..\build\dist\Lodestar\*" in iss
    assert "{autoprograms}" in iss and "{autodesktop}" in iss
    assert ".deadlock-coach" in iss  # the uninstall question points at the real history folder
    assert "DelTree" in iss and "UninstallSilent" in iss  # history is only removed when a person says yes


def test_the_installer_script_and_the_build_agree_on_names():
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "build-windows.yml").read_text(encoding="utf-8"))
    job = workflow["jobs"]["windows"]
    assert job["runs-on"] == "windows-latest"
    steps = "\n".join(str(step.get("run", "")) + str(step.get("uses", "")) for step in job["steps"])
    for needed in ("lodestar.spec", "tools/smoke_test.py", "installer\\lodestar.iss", "/DAppVersion=", "LodestarSetup.exe", "unins000.exe"):
        assert needed in steps, f"the Windows build no longer mentions {needed}"
    triggers = workflow.get(True) or workflow.get("on")
    assert "workflow_dispatch" in triggers


def test_the_dependencies_the_installer_needs_are_pinned():
    pins = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert all(re.search(rf"^{name}==", pins, re.M) for name in ("fastapi", "uvicorn", "deadlock-sdk", "pydantic"))
    assert importlib.util.find_spec("app.launcher") is not None
