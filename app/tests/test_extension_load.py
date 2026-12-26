"""Seam 2: the extension host alone, with no daemon (the load `hage doctor` runs)."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest

from hage.extension_api import API_LEVEL
from hage.extension_host import BUILTINS, ExtensionHost
from hage.paths import Paths


def write_ext(
    root: Path,
    id_: str,
    *,
    daemon: str | None = "def register(hage):\n    pass\n",
    page: bool = False,
    **manifest,
) -> Path:
    folder = root / id_
    folder.mkdir(parents=True)
    body = {
        "id": id_,
        "name": id_.title(),
        "description": f"the {id_} extension",
        "api": 1,
        **manifest,
    }
    if daemon is not None:
        body["daemon"] = "daemon.py"
        (folder / "daemon.py").write_text(daemon)
    if page:
        body["page"] = "page.js"
        (folder / "page.js").write_text("export default function register(hage) {}\n")
    (folder / "extension.json").write_text(json.dumps(body))
    return folder


def statuses(host: ExtensionHost) -> dict[str, tuple[str, str | None]]:
    return {
        (r["id"] + (" (built-in)" if r["status"] == "shadowed" else "")): (r["status"], r["reason"])
        for r in host.rows()
    }


def host_for(paths: Paths, builtins: Path | None = None) -> ExtensionHost:
    return ExtensionHost(paths, builtins=builtins or paths.home / "no-builtins")


def test_a_local_extension_with_a_daemon_half_loads(paths: Paths):
    write_ext(paths.home / "extensions", "projects")
    host = host_for(paths)
    host.load()
    assert statuses(host) == {"projects": ("loaded", None)}


STOP_HOOK = (
    "def register(hage):\n    hage.on_stop(lambda: open(hage.home + '/stops', 'a').write('x'))\n"
)


def test_a_stop_hook_runs_when_its_copy_is_reloaded_and_when_the_host_closes(paths: Paths):
    write_ext(paths.home / "extensions", "stopper", daemon=STOP_HOOK)
    host = host_for(paths)
    host.load()
    assert not (paths.home / "stops").exists()
    host.load()
    assert (paths.home / "stops").read_text() == "x"
    asyncio.run(host.close())
    assert (paths.home / "stops").read_text() == "xx"


def test_a_local_copy_shadows_the_whole_built_in(paths: Paths, tmp_path: Path):
    builtins = tmp_path / "builtins"
    write_ext(builtins, "ledger", page=True)
    write_ext(paths.home / "extensions", "ledger", page=False)
    host = host_for(paths, builtins)
    host.load()
    rows = host.rows()
    assert [(r["id"], r["source"], r["status"], r["shadows"]) for r in rows] == [
        ("ledger", "local", "loaded", True),
        ("ledger", "built-in", "shadowed", False),
    ]
    assert rows[0]["halves"] == ["daemon"]


def test_an_extension_that_is_off_is_not_run(paths: Paths):
    write_ext(paths.home / "extensions", "projects", daemon="raise SystemError('ran')\n")
    host = host_for(paths)
    host.set_disabled("projects", True)
    host.load()
    assert statuses(host) == {"projects": ("off", None)}


def test_an_extension_that_needs_a_newer_api_is_skipped(paths: Paths):
    write_ext(paths.home / "extensions", "projects", api=API_LEVEL + 1)
    host = host_for(paths)
    host.load()
    assert statuses(host) == {
        "projects": ("skipped", f"needs API level {API_LEVEL + 1}; hage has {API_LEVEL}")
    }


def test_needs_load_first_and_order_breaks_ties_by_source_then_id(paths: Paths, tmp_path: Path):
    builtins = tmp_path / "builtins"
    write_ext(builtins, "zeta")
    write_ext(paths.home / "extensions", "alpha")
    write_ext(builtins, "beta", needs={"alpha": 1})
    host = host_for(paths, builtins)
    host.load()
    assert list(host.current.loaded) == ["zeta", "alpha", "beta"]


def test_a_failed_need_cascades_with_its_reason(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "base", daemon="def register(hage):\n    raise ValueError('boom')\n")
    write_ext(root, "mid", needs={"base": 1})
    write_ext(root, "top", needs={"mid": 1})
    write_ext(root, "lonely", needs={"nowhere": 1})
    host = host_for(paths)
    host.load()
    assert statuses(host) == {
        "base": ("failed", "register: ValueError: boom"),
        "mid": ("skipped", "needs base, which failed"),
        "top": ("skipped", "needs mid, which is skipped"),
        "lonely": ("skipped", "needs nowhere, which is not found"),
    }


def test_a_need_off_says_so(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "base")
    write_ext(root, "top", needs={"base": 1})
    host = host_for(paths)
    host.set_disabled("base", True)
    host.load()
    assert statuses(host)["top"] == ("skipped", "needs base, which is off")


def test_versions_follow_the_api_level_rule(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "projects", version=3, oldestVersion=2)
    write_ext(root, "fits", needs={"projects": 2})
    write_ext(root, "newer", needs={"projects": 4})
    write_ext(root, "older", needs={"projects": 1})
    host = host_for(paths)
    host.load()
    s = statuses(host)
    assert s["fits"] == ("loaded", None)
    assert s["newer"] == ("skipped", "needs projects 4, has 3")
    assert s["older"] == ("skipped", "needs projects 1; the oldest it supports is 2")


def test_every_member_of_a_needs_cycle_is_skipped_and_the_rest_load(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "a", needs={"b": 1})
    write_ext(root, "b", needs={"a": 1})
    write_ext(root, "c")
    host = host_for(paths)
    host.load()
    assert statuses(host) == {
        "a": ("skipped", "in a needs cycle: a → b → a"),
        "b": ("skipped", "in a needs cycle: a → b → a"),
        "c": ("loaded", None),
    }


def test_wants_load_after_the_wanted_one_when_it_is_there_and_drop_nothing_when_not(
    paths: Paths, tmp_path: Path
):
    builtins = tmp_path / "builtins"
    write_ext(builtins, "alpha", wants=["zeta", "nowhere"])
    write_ext(builtins, "zeta", wants=["alpha"])
    write_ext(builtins, "mail", wants=["zeta"])
    write_ext(builtins, "off", wants=["gone"])
    write_ext(builtins, "gone")
    host = host_for(paths, builtins)
    host.set_disabled("gone", True)
    host.load()
    assert list(host.current.loaded) == ["off", "alpha", "zeta", "mail"]
    assert statuses(host) == {
        "alpha": ("loaded", None),
        "zeta": ("loaded", None),
        "mail": ("loaded", None),
        "off": ("loaded", None),
        "gone": ("off", None),
    }
    assert {r["id"]: r["wants"] for r in host.rows()}["mail"] == ["zeta"]


def test_subagents_loads_after_background_jobs_so_its_node_marks_hang_under_the_job_rail(
    paths: Paths, tmp_path: Path
):
    """Page edges stack in load order: the subagent Tab and Rail sit under the job rail (#916)."""
    host = ExtensionHost(paths)
    host.load()
    loaded = list(host.current.loaded)
    assert loaded.index("background-jobs") < loaded.index("subagents")

    builtins = tmp_path / "builtins"
    shutil.copytree(BUILTINS / "subagents", builtins / "subagents")
    shutil.copytree(BUILTINS / "background-jobs", paths.home / "extensions" / "background-jobs")
    host = host_for(paths, builtins)
    host.load()
    assert list(host.current.loaded) == ["background-jobs", "subagents"]
    host.set_disabled("background-jobs", True)
    host.load()
    assert list(host.current.loaded) == ["subagents"]


def test_wants_is_a_list_of_ids(paths: Paths):
    write_ext(paths.home / "extensions", "mail", wants={"history": 1})
    host = host_for(paths)
    host.load()
    assert statuses(host) == {"mail": ("failed", 'wants is ["<id>", …]')}


def test_an_import_error_fails_only_that_extension(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "broken", daemon="import not_a_module_anywhere\n")
    write_ext(root, "fine")
    host = host_for(paths)
    host.load()
    s = statuses(host)
    assert s["broken"][0] == "failed" and s["broken"][1].startswith("import: ModuleNotFoundError")
    assert s["fine"] == ("loaded", None)


def test_a_bad_manifest_or_id_fails(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "Bad_Id")
    write_ext(root, "nohalf", daemon=None)
    host = host_for(paths)
    host.load()
    s = statuses(host)
    assert s["Bad_Id"] == ("failed", "bad id 'Bad_Id': lowercase letters, digits and -")
    assert s["nohalf"] == ("failed", "no half: give daemon, page or both")


def test_a_removed_extension_left_with_only_pycache_is_not_a_row(paths: Paths, tmp_path: Path):
    builtins = tmp_path / "builtins"
    write_ext(builtins, "kept")
    (builtins / "gone" / "__pycache__").mkdir(parents=True)
    (builtins / "gone" / "__pycache__" / "daemon.cpython-314.pyc").write_bytes(b"")
    (builtins / "broken" / "__pycache__").mkdir(parents=True)
    (builtins / "broken" / "daemon.py").write_text("")
    (paths.home / "extensions" / "old" / "__pycache__").mkdir(parents=True)
    host = host_for(paths, builtins)
    host.load()
    assert statuses(host) == {
        "kept": ("loaded", None),
        "broken": ("failed", "no extension.json"),
    }


def test_register_is_all_or_nothing(paths: Paths):
    write_ext(
        paths.home / "extensions",
        "half",
        daemon=(
            "def register(hage):\n"
            "    hage.rpc('ping', lambda p, c: None)\n"
            "    raise RuntimeError('after one registration')\n"
        ),
    )
    host = host_for(paths)
    host.load()
    assert statuses(host)["half"][0] == "failed"
    assert "half" not in host.current.loaded


def test_register_only_records(paths: Paths):
    write_ext(
        paths.home / "extensions",
        "eager",
        daemon=("def register(hage):\n    hage.state.put('k', 1)\n"),
    )
    host = host_for(paths)
    host.load()
    assert statuses(host)["eager"][1].startswith("register: NotInRegister")


def test_an_extension_imports_its_own_files_fresh_at_each_load(paths: Paths):
    folder = write_ext(
        paths.home / "extensions",
        "fresh",
        daemon=(
            "from . import helper\n"
            "def register(hage):\n"
            "    hage.rpc('which', lambda p, c: helper.WORD)\n"
        ),
    )
    (folder / "helper.py").write_text("WORD = 'one'\n")
    host = host_for(paths)
    host.load()
    assert host.current.loaded["fresh"].rpcs["which"].fn(None, None) == "one"
    (folder / "helper.py").write_text("WORD = 'two'\n")
    host.load()
    assert host.current.loaded["fresh"].rpcs["which"].fn(None, None) == "two"


def test_a_replaced_or_closed_copy_leaves_no_modules_behind(paths: Paths):
    folder = write_ext(
        paths.home / "extensions",
        "replaced",
        daemon="from . import helper\ndef register(hage):\n    pass\n",
    )
    (folder / "helper.py").write_text("WORD = 'one'\n")
    host = host_for(paths)

    def imported() -> list[str]:
        return sorted(k for k in sys.modules if k.startswith("hage.ext.replaced_"))

    host.load()
    host.load()
    assert len(imported()) == 2
    asyncio.run(host.close())
    assert imported() == []


def test_a_page_only_extension_loads_without_running_code(paths: Paths):
    write_ext(paths.home / "extensions", "view", daemon=None, page=True)
    host = host_for(paths)
    result = host.load()
    assert result["loaded"] == ["view"] and result["pageChanged"] is True
    assert host.rows()[0]["page"] == {"file": "page.js", "style": None}


def test_built_in_extensions_import_only_the_public_api():
    """The one API object is the only contract: no built-in reaches into hage's internals."""
    import ast
    import sys

    from hage import extension_host

    allowed = {"hage.extension_api", "hage.agent_api", "pydantic"}
    # The search extra's packages, imported only inside the functions that need them.
    extra = {"model2vec", "numpy"}
    wrong = []
    for path in sorted(extension_host.BUILTINS.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module]
            else:
                continue
            for name in names:
                top = name.split(".")[0]
                if path.parent.name == "search" and top in extra:
                    continue
                if name not in allowed and top not in sys.stdlib_module_names | {"pydantic"}:
                    wrong.append(f"{path.relative_to(extension_host.BUILTINS)}: {name}")
    assert wrong == []


def test_an_extension_reads_the_extensions_loaded_before_it_in_register(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "base", version=2)
    write_ext(
        root,
        "user",
        daemon=(
            "def register(hage):\n"
            "    seen = hage.extensions.get('base', version=2)\n"
            "    hage.rpc('seen', lambda p, c: seen)\n"
        ),
    )
    host = host_for(paths)
    host.load()
    assert host.current.loaded["user"].rpcs["seen"].fn(None, None)["version"] == 2


def test_a_daemon_only_edit_is_not_a_page_change(paths: Paths):
    folder = write_ext(paths.home / "extensions", "both", page=True)
    host = host_for(paths)
    host.load()
    (folder / "daemon.py").write_text("def register(hage):\n    pass  # edited\n")
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__" / "x.pyc").write_bytes(b"0")
    assert host.load()["pageChanged"] is False
    (folder / "page.js").write_text("// edited\n")
    assert host.load()["pageChanged"] is True


def test_an_extension_that_exits_or_has_a_folder_manifest_only_fails(paths: Paths):
    root = paths.home / "extensions"
    write_ext(root, "quitter", daemon="import sys\nsys.exit(3)\n")
    (root / "odd").mkdir()
    (root / "odd" / "extension.json").mkdir()
    host = host_for(paths)
    host.load()
    s = statuses(host)
    assert s["quitter"] == ("failed", "import: SystemExit: 3")
    assert s["odd"][0] == "failed"


def test_the_history_settings_are_core_settings_an_extension_reads(paths: Paths):
    host = host_for(paths)
    assert (host.core_setting("historyStyle"), host.core_setting("historyCount")) == ("list", 3)
    paths.web_settings.write_text(json.dumps({"historyStyle": "pairs"}))
    paths.settings.write_text(json.dumps({"history": {"count": 5}}))
    assert (host.core_setting("historyStyle"), host.core_setting("historyCount")) == ("pairs", 5)


def test_a_text_setting_defaults_to_empty_and_shows_this_os_placeholder(paths: Paths, monkeypatch):
    from hage import extension_host
    from hage.extension_host import read_manifest, setting_default, setting_error

    folder = write_ext(
        paths.home / "extensions",
        "texty",
        settings=[
            {
                "key": "cmd",
                "label": "Command",
                "says": "a command",
                "kind": "text",
                "placeholder": {
                    "darwin": "open",
                    "linux": "xdg-open",
                    "win32": "as a double-click",
                },
            }
        ],
    )
    monkeypatch.setattr(extension_host.sys, "platform", "linux")
    decl = read_manifest(folder, "local").settings[0]
    assert decl["placeholder"] == "xdg-open"
    assert setting_default(decl) == ""
    assert setting_error(decl, "code --wait") is None
    assert setting_error(decl, 3) == "cmd is text"
    monkeypatch.setattr(extension_host.sys, "platform", "sunos5")
    assert read_manifest(folder, "local").settings[0]["placeholder"] == ""


def test_a_text_setting_s_default_and_placeholder_are_text(paths: Paths):
    from hage.extension_host import BadManifest, read_manifest

    folder = write_ext(
        paths.home / "extensions",
        "texty",
        settings=[{"key": "cmd", "label": "C", "says": "s", "kind": "text", "default": 1}],
    )
    with pytest.raises(BadManifest, match="a text setting's default and placeholder are text"):
        read_manifest(folder, "local")


def test_a_setting_may_be_hidden_and_hidden_is_true_or_false(paths: Paths):
    from hage.extension_host import BadManifest, read_manifest

    flag = {"key": "trail", "label": "T", "says": "s", "kind": "switch", "default": True}
    home = paths.home / "extensions"
    ok = write_ext(home, "flags", settings=[{**flag, "hidden": True}])
    assert read_manifest(ok, "local").settings[0]["hidden"] is True
    bad = write_ext(home, "flagz", settings=[{**flag, "hidden": "yes"}])
    with pytest.raises(BadManifest, match="hidden is true or false"):
        read_manifest(bad, "local")


def test_an_older_extension_with_human_only_on_a_setting_still_loads(paths: Paths):
    from hage.extension_host import read_manifest

    setting = {"key": "k", "label": "K", "says": "s", "kind": "switch", "default": False}
    folder = write_ext(
        paths.home / "extensions", "older", api=50, settings=[{**setting, "humanOnly": "yes"}]
    )
    assert read_manifest(folder, "local").settings[0]["key"] == "k"


def test_a_number_setting_may_take_a_step_that_its_range_and_default_keep(paths: Paths):
    from hage.extension_host import BadManifest, read_manifest, setting_error

    cut = {"key": "cut", "label": "C", "says": "s", "kind": "number", "min": 45, "max": 70}
    home = paths.home / "extensions"
    ok = write_ext(home, "stepped", settings=[{**cut, "step": 5, "default": 50}])
    decl = read_manifest(ok, "local").settings[0]
    assert decl["step"] == 5
    assert setting_error(decl, 55) is None
    assert setting_error(decl, 52) == "cut is a number from 45 to 70, in steps of 5"
    zero = write_ext(home, "zero", settings=[{**cut, "step": 0, "default": 50}])
    with pytest.raises(BadManifest, match="step is a number above 0"):
        read_manifest(zero, "local")
    off = write_ext(home, "off", settings=[{**cut, "step": 5, "default": 52}])
    with pytest.raises(BadManifest, match="default is not on the step"):
        read_manifest(off, "local")


def test_a_manifest_declares_the_session_data_it_needs(paths: Paths):
    from hage.extension_host import BadManifest, read_manifest

    home = paths.home / "extensions"
    ok = write_ext(home, "beads", api=API_LEVEL, sessionData=["skills", "skills"])
    assert read_manifest(ok, "local").session_data == ("skills",)
    assert read_manifest(write_ext(home, "plain", api=API_LEVEL), "local").session_data == ()
    for name, body in (
        ("other", {"api": API_LEVEL, "sessionData": ["subagents"]}),
        ("text", {"api": API_LEVEL, "sessionData": "skills"}),
        ("older", {"api": 140, "sessionData": ["skills"]}),
    ):
        with pytest.raises(BadManifest, match="sessionData"):
            read_manifest(write_ext(home, name, **body), "local")


def test_a_row_names_its_session_data(paths: Paths):
    write_ext(paths.home / "extensions", "beads", api=API_LEVEL, sessionData=["skills"])
    host = host_for(paths)
    host.load()
    assert [r["sessionData"] for r in host.rows()] == [["skills"]]


def test_the_built_in_skill_beads_needs_skill_uses_and_keeps_its_rules_in_a_hidden_setting(
    paths: Paths,
):
    from hage.extension_host import read_manifest

    manifest = read_manifest(BUILTINS / "skill-beads", "built-in")
    assert manifest.session_data == ("skills",)
    (rules,) = manifest.settings
    assert (rules["key"], rules["kind"], rules["default"], rules["hidden"]) == (
        "rules",
        "text",
        "",
        True,
    )
