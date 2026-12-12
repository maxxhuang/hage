"""The viewer pane's reads: `artifacts.file` in the daemon, and hage web's file route by id."""

from __future__ import annotations

import hashlib
import hmac
import threading
from pathlib import Path

import pytest
from conftest import call
from test_web import TOKEN, browser

from hage import artifact_view, web
from hage import daemon as daemon_module
from hage.cli import RemoteError
from hage.daemon import Daemon
from hage.paths import Paths


async def _file(daemon: Daemon, paths: Paths, path: Path, media: str | None, **kw) -> int:
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    found = {"value": str(path), "kind": kw.pop("kind", "file"), "how": "written", **kw}
    if media:
        found["mediaType"] = media
    daemon.store.put_artifacts("artifacts.file", sid, [found], at=10.0)
    [row] = [a for a in daemon.store.list_artifacts(session_id=sid, status=None)]
    return row.id


async def test_a_markdown_file_reads_as_markdown_with_its_size_and_text(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    md = tmp_path / "plan.md"
    md.write_text("# Plan\n\nstep one\n")
    aid = await _file(daemon, paths, md, "text/markdown")
    got = await call(paths, "artifacts.file", {"id": aid, "read": 1000})
    assert got["viewer"] == "markdown"
    assert got["exists"] is True
    assert got["size"] == md.stat().st_size
    assert got["path"] == str(md)
    assert got["text"] == "# Plan\n\nstep one\n"


async def test_the_file_read_never_runs_on_the_daemon_loop(
    daemon: Daemon, paths: Paths, tmp_path: Path, monkeypatch
):
    md = tmp_path / "plan.md"
    md.write_text("# Plan\n")
    aid = await _file(daemon, paths, md, "text/markdown")
    loop_thread = threading.get_ident()
    ran_on: list[int] = []
    look, read = artifact_view.look, artifact_view.read_text
    monkeypatch.setattr(
        artifact_view, "look", lambda *a: ran_on.append(threading.get_ident()) or look(*a)
    )
    monkeypatch.setattr(
        artifact_view, "read_text", lambda *a: ran_on.append(threading.get_ident()) or read(*a)
    )
    assert (await call(paths, "artifacts.file", {"id": aid, "read": 1000}))["text"] == "# Plan\n"
    assert ran_on and loop_thread not in ran_on


async def test_a_text_file_over_the_read_limit_gives_no_text_and_says_too_large(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    log = tmp_path / "run.log"
    log.write_text("x" * 50)
    aid = await _file(daemon, paths, log, "text/plain")
    got = await call(paths, "artifacts.file", {"id": aid, "read": 49})
    assert (got["viewer"], got["size"], got.get("tooLarge")) == ("text", 50, True)
    assert "text" not in got
    assert (await call(paths, "artifacts.file", {"id": aid, "read": 50}))["text"] == "x" * 50


async def test_the_daemon_reads_no_more_than_the_text_viewer_limit_whatever_the_caller_asks(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    await call(paths, "settings.set", {"extensions": {"artifacts": {"textLimit": 1}}})
    log = tmp_path / "big.log"
    log.write_text("x" * (1024 * 1024 + 1))
    aid = await _file(daemon, paths, log, "text/plain")
    got = await call(paths, "artifacts.file", {"id": aid, "read": 50 * 1024 * 1024})
    assert got.get("tooLarge") is True and "text" not in got


@pytest.mark.parametrize(
    ("name", "content", "media", "viewer"),
    [
        ("page.html", b"<script>alert(1)</script>", "text/html", "html"),
        ("chart.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml", "image"),
        ("shot.png", b"\x89PNG\r\n\x1a\n\0\0", "image/png", "image"),
        ("doc.pdf", b"%PDF-1.4\n", "application/pdf", "pdf"),
        ("conf.json", b"{}", "application/json", "text"),
        ("main.go", b"package main\n", None, "text"),
        ("app.ts", b"export const a = 1;\n", "video/mp2t", "text"),
        ("blob.bin", b"\0\1\2\3", None, None),
        ("clip.mp4", b"\0\0\0 ftyp", "video/mp4", None),
    ],
)
async def test_the_viewer_comes_from_the_media_type_or_else_from_a_look_at_the_bytes(
    daemon: Daemon, paths: Paths, tmp_path: Path, name, content, media, viewer
):
    f = tmp_path / name
    f.write_bytes(content)
    aid = await _file(daemon, paths, f, media)
    assert (await call(paths, "artifacts.file", {"id": aid}))["viewer"] == viewer


async def test_html_reads_as_its_source_text(daemon: Daemon, paths: Paths, tmp_path: Path):
    page = tmp_path / "page.html"
    page.write_text("<h1>hi</h1><script>alert(1)</script>")
    aid = await _file(daemon, paths, page, "text/html")
    got = await call(paths, "artifacts.file", {"id": aid, "read": 1000})
    assert got["text"] == "<h1>hi</h1><script>alert(1)</script>"


async def test_a_gone_file_says_so_and_has_no_viewer(daemon: Daemon, paths: Paths, tmp_path: Path):
    aid = await _file(daemon, paths, tmp_path / "gone.md", "text/markdown")
    got = await call(paths, "artifacts.file", {"id": aid, "read": 1000})
    assert (got["exists"], got["viewer"], got["size"]) == (False, None, None)
    assert "text" not in got


async def test_only_a_file_artifact_is_read(daemon: Daemon, paths: Paths):
    aid = await _file(daemon, paths, Path("https://example.com/a"), None, kind="url")
    with pytest.raises(RemoteError, match="not a file"):
        await call(paths, "artifacts.file", {"id": aid})
    with pytest.raises(RemoteError):
        await call(paths, "artifacts.file", {"id": "../etc/passwd"})


# -- hage web: the file by id ---------------------------------------------------------------


async def _view(b, aid: int) -> dict:
    reply = await b.post(
        "/api/rpc", json={"method": "artifacts.file", "params": {"id": aid}}, headers=TOKEN
    )
    assert reply.status_code == 200
    return reply.json()["result"]


async def test_an_image_is_served_by_id_at_the_url_its_token_holder_got(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    png = tmp_path / "shot.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    aid = await _file(daemon, paths, png, "image/png")
    async with browser(paths) as b:
        url = (await _view(b, aid))["url"]
        assert url.startswith(f"/artifact/{aid}/")
        got = await b.get(url)
        forged = await b.get(f"/artifact/{aid}/guess")
        other = await b.get(url.replace(f"/artifact/{aid}/", f"/artifact/{aid + 1}/"))
    assert got.status_code == 200
    assert got.content == b"\x89PNG\r\n\x1a\nfake"
    assert got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert forged.status_code == 403 and other.status_code == 403


async def test_svg_is_served_only_in_a_sandbox(daemon: Daemon, paths: Paths, tmp_path: Path):
    svg = tmp_path / "chart.svg"
    svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")
    svg_id = await _file(daemon, paths, svg, "image/svg+xml")
    async with browser(paths) as b:
        as_image = await b.get((await _view(b, svg_id))["url"])
    assert as_image.headers["content-type"] == "image/svg+xml"
    csp = as_image.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "sandbox" in csp
    assert as_image.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    ("name", "media"),
    [("page.html", "text/html"), ("plan.md", "text/markdown"), ("run.log", "text/plain")],
)
async def test_a_text_viewer_gets_no_keyed_url_and_the_route_does_not_serve_it(
    daemon: Daemon, paths: Paths, tmp_path: Path, name: str, media: str
):
    f = tmp_path / name
    f.write_text("<script>alert(1)</script>")
    aid = await _file(daemon, paths, f, media)
    key = hmac.new(TOKEN["X-Hage-Token"].encode(), f"artifact {aid}".encode(), hashlib.sha256)
    async with browser(paths) as b:
        view = await _view(b, aid)
        served = await b.get(f"/artifact/{aid}/{key.hexdigest()}")
    assert "url" not in view
    assert served.status_code == 404


async def test_a_file_over_the_asked_limit_is_refused_and_no_viewer_is_not_served(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 100)
    blob = tmp_path / "blob.bin"
    blob.write_bytes(b"\0\1\2")
    pdf_id = await _file(daemon, paths, pdf, "application/pdf")
    blob_id = await _file(daemon, paths, blob, None)
    async with browser(paths) as b:
        url = (await _view(b, pdf_id))["url"]
        small = await b.get(url, params={"max": 50})
        whole = await b.get(url, params={"max": 1000})
        assert "url" not in await _view(b, blob_id)
    assert small.status_code == 413
    assert whole.status_code == 200 and whole.headers["content-type"] == "application/pdf"


async def test_page_halves_may_ask_what_the_viewer_shows():
    assert "artifacts.file" in web.PAGE_CORE


# -- hage web: an image beside a Markdown file (#505) ---------------------------------------

PNG = b"\x89PNG\r\n\x1a\nfake"


async def test_an_image_beside_a_markdown_file_is_served_under_its_base(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "x.png").write_bytes(PNG)
    md = tmp_path / "plan.md"
    md.write_text("![](img/x.png)")
    aid = await _file(daemon, paths, md, "text/markdown")
    async with browser(paths) as b:
        base = (await _view(b, aid))["base"]
        got = await b.get(base + "img/x.png")
    assert base.startswith(f"/artifact/{aid}/") and base.endswith("/")
    assert got.status_code == 200
    assert got.content == PNG
    assert got.headers["content-type"] == "image/png"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in got.headers["content-security-policy"]


def _md_beside(tmp_path: Path) -> Path:
    """docs/plan.md, with docs/img/x.png and x.png.gz in its folder, secret.png and notes.txt
    outside."""
    docs = tmp_path / "docs"
    (docs / "img").mkdir(parents=True)
    (docs / "img" / "x.png").write_bytes(PNG)
    (docs / "page.html").write_text("<script>alert(1)</script>")
    (docs / "fake.png.txt").write_text("not an image")
    (docs / "x.png.gz").write_bytes(PNG)
    (tmp_path / "secret.png").write_bytes(PNG)
    (tmp_path / "notes.txt").write_text("private")
    md = docs / "plan.md"
    md.write_text("# Plan")
    return md


@pytest.mark.parametrize(
    "rel",
    [
        "%2e%2e/secret.png",
        "img/%2e%2e/%2e%2e/secret.png",
        "%2e%2e%2fsecret.png",
        "..%5csecret.png",
        "%2Fetc%2Fpasswd",
        "page.html",
        "plan.md",
        "fake.png.txt",
        "x.png.gz",
        "img",
        "img/none.png",
        "link-out.png",
        "dir-out/secret.png",
        "png-to-text.png",
    ],
)
async def test_the_image_route_serves_nothing_out_of_the_folder_and_nothing_but_images(
    daemon: Daemon, paths: Paths, tmp_path: Path, rel: str
):
    md = _md_beside(tmp_path)
    (md.parent / "link-out.png").symlink_to(tmp_path / "secret.png")
    (md.parent / "dir-out").symlink_to(tmp_path)
    (md.parent / "png-to-text.png").symlink_to(md.parent / "page.html")
    aid = await _file(daemon, paths, md, "text/markdown")
    async with browser(paths) as b:
        base = (await _view(b, aid))["base"]
        assert (await b.get(base + "img/x.png")).status_code == 200
        got = await b.get(base + rel)
    assert got.status_code == 404, got.content


async def test_a_symlink_that_stays_in_the_folder_is_served(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    md = _md_beside(tmp_path)
    (md.parent / "alias.png").symlink_to(md.parent / "img" / "x.png")
    aid = await _file(daemon, paths, md, "text/markdown")
    async with browser(paths) as b:
        got = await b.get((await _view(b, aid))["base"] + "alias.png")
    assert got.status_code == 200 and got.content == PNG


async def test_the_image_route_needs_the_key_and_a_markdown_artifact(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    md = _md_beside(tmp_path)
    md_id = await _file(daemon, paths, md, "text/markdown")
    png_id = await _file(daemon, paths, md.parent / "img" / "x.png", "image/png")
    key = hmac.new(TOKEN["X-Hage-Token"].encode(), f"artifact {png_id}".encode(), hashlib.sha256)
    async with browser(paths) as b:
        base = (await _view(b, md_id))["base"]
        forged = await b.get(f"/artifact/{md_id}/guess/img/x.png")
        other_id = await b.get(
            base.replace(f"/artifact/{md_id}/", f"/artifact/{png_id}/") + "x.png"
        )
        from_image = await b.get(f"/artifact/{png_id}/{key.hexdigest()}/x.png")
        assert "base" not in await _view(b, png_id)
    assert forged.status_code == 403 and other_id.status_code == 403
    assert from_image.status_code == 404


async def test_an_image_beside_over_the_asked_limit_is_refused_and_a_gone_markdown_serves_none(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    md = _md_beside(tmp_path)
    aid = await _file(daemon, paths, md, "text/markdown")
    async with browser(paths) as b:
        base = (await _view(b, aid))["base"]
        small = await b.get(base + "img/x.png", params={"max": len(PNG) - 1})
        whole = await b.get(base + "img/x.png", params={"max": len(PNG)})
        md.unlink()
        gone = await b.get(base + "img/x.png")
    assert (small.status_code, whole.status_code, gone.status_code) == (413, 200, 404)


@pytest.mark.parametrize(
    ("rel", "served"),
    [
        ("img/x.png", True),
        ("./img/x.png", True),
        ("img//x.png", True),
        ("../secret.png", False),
        ("img/../../secret.png", False),
        ("img/../img/x.png", False),
        ("/abs/secret.png", False),
        ("img\\x.png", False),
        ("img/x.png\0", False),
        ("", False),
        ("notes.txt", False),
        ("x.png.gz", False),
    ],
)
def test_image_beside_keeps_to_the_markdown_files_folder(tmp_path: Path, rel: str, served: bool):
    md = _md_beside(tmp_path)
    got = artifact_view.image_beside(str(md), rel)
    if served:
        assert got == (str((md.parent / "img" / "x.png").resolve()), "image/png")
    else:
        assert got is None


def test_image_beside_follows_the_markdown_files_folder_through_a_symlink(tmp_path: Path):
    md = _md_beside(tmp_path)
    (tmp_path / "via").symlink_to(md.parent)
    assert artifact_view.image_beside(str(tmp_path / "via" / "plan.md"), "img/x.png") is not None
    assert artifact_view.image_beside(str(tmp_path / "via" / "plan.md"), "../secret.png") is None


async def test_a_markdown_file_lists_the_other_file_artifacts_of_its_session_as_link_targets(
    daemon: Daemon, paths: Paths, tmp_path: Path
):
    md = tmp_path / "plan.md"
    md.write_text("[spec](docs/spec.md)")
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    other = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    daemon.store.put_artifacts(
        "artifacts.file",
        sid,
        [
            {"value": str(md), "kind": "file", "how": "written", "mediaType": "text/markdown"},
            {"value": str(tmp_path / "docs/spec.md"), "kind": "file", "how": "written"},
            {"value": "https://example.com", "kind": "url", "how": "said"},
        ],
        at=10.0,
    )
    daemon.store.put_artifacts(
        "artifacts.file",
        other,
        [{"value": str(tmp_path / "docs/other.md"), "kind": "file", "how": "written"}],
        at=10.0,
    )
    rows = {a.value: a.id for a in daemon.store.list_artifacts(status=None)}
    got = await call(paths, "artifacts.file", {"id": rows[str(md)], "read": 1000})
    assert [(f["id"], f["value"], f["gone"]) for f in got["sessionFiles"]] == [
        (rows[str(tmp_path / "docs/spec.md")], str(tmp_path / "docs/spec.md"), True)
    ]
    spec = await call(paths, "artifacts.file", {"id": rows[str(tmp_path / "docs/spec.md")]})
    assert "sessionFiles" not in spec


async def test_the_viewer_gets_session_files_and_the_image_route_does_not_look_at_them(
    daemon: Daemon, paths: Paths, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    md = _md_beside(tmp_path)
    sid = (await call(paths, "session.new", {"agent": "fake", "cwd": "/tmp"}))["sessionId"]
    spec = tmp_path / "docs" / "spec.md"
    daemon.store.put_artifacts(
        "artifacts.file",
        sid,
        [
            {"value": str(md), "kind": "file", "how": "written", "mediaType": "text/markdown"},
            {"value": str(spec), "kind": "file", "how": "written"},
        ],
        at=10.0,
    )
    aid = next(a.id for a in daemon.store.list_artifacts(session_id=sid) if a.value == str(md))
    looked: list[str | None] = []
    still_there = daemon_module._still_there
    monkeypatch.setattr(daemon_module, "_still_there", lambda p: looked.append(p) or still_there(p))
    async with browser(paths) as b:
        view = await _view(b, aid)
        looked.clear()
        got = await b.get(view["base"] + "img/x.png")
    assert [f["value"] for f in view["sessionFiles"]] == [str(spec)]
    assert got.status_code == 200 and got.content == PNG
    assert looked == []
