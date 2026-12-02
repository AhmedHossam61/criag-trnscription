import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.comics import DELETED, add_comic, change_comic, delete_comic, load_comics

from conftest import FakeEmbedder, FakeLLM, FakeReranker


def make_comic(root, folder, pages, toml=None):
    d = root / "assets" / "comics" / folder
    d.mkdir(parents=True)
    for name in pages:
        (d / name).write_bytes(name.encode())
    if toml is not None:
        (d / "comic.toml").write_text(toml, encoding="utf-8")
    return d


def test_pages_read_in_number_order_and_settings(tmp_path):
    make_comic(tmp_path, "Two Minutes", ["10.png", "2.png", "1.jpeg", "notes.txt"],
               'title = "Two Minutes"\nsummary = "It isn\'t even lit."\ncharacters = ["Arnok", "Kael"]\n')
    make_comic(tmp_path, "empty", [])
    [comic] = load_comics(tmp_path / "assets" / "comics")
    assert [p.name for p in comic.pages] == ["1.jpeg", "2.png", "10.png"]
    assert comic.id == "two-minutes" and comic.summary == "It isn't even lit."
    make_comic(tmp_path, "WhatsApp", ["Image at 3.10 PM (1).jpeg", "Image at 3.10 PM.jpeg"])
    whatsapp = load_comics(tmp_path / "assets" / "comics")[1]
    assert [p.name for p in whatsapp.pages] == ["Image at 3.10 PM.jpeg", "Image at 3.10 PM (1).jpeg"]


def test_comics_endpoints(archive):
    (archive.root / "config").mkdir()
    (archive.root / "config" / "party.toml").write_text(
        '[[character]]\nname = "Arnok"\nrole = "main"\naliases = ["Noob"]\n', encoding="utf-8")
    make_comic(archive.root, "B side", ["01.png", "02.png"], 'title = "Two Minutes"\ncharacters = ["noob", "Kael"]\n')
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    with TestClient(create_app(engine, warm_up=False)) as c:
        [comic] = c.get("/api/comics").json()["comics"]
        assert [p.split("?")[0] for p in comic["pages"]] == ["/api/comics/two-minutes/pages/1",
                                                              "/api/comics/two-minutes/pages/2"]
        # A nickname finds the character's page; someone not in the roster is still listed.
        assert comic["characters"] == [{"name": "Arnok", "id": "arnok"}, {"name": "Kael", "id": None}]
        assert c.get("/api/comics/two-minutes/pages/2").content == b"02.png"
        assert c.get("/api/comics/two-minutes/pages/3").status_code == 404

        (archive.root / "assets" / "comics" / "B side" / "comic.toml").write_text('author = "x"\n', encoding="utf-8")
        assert c.get("/api/comics").status_code == 422


def picture(color=(200, 40, 40), kind="PNG") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (60, 80), color).save(out, kind)
    return out.getvalue()


def pdf(*colors) -> bytes:
    """A PDF with one picture on each page, as a scan or an export from a drawing app makes."""
    out = io.BytesIO()
    first, *rest = [Image.new("RGB", (60, 80), c) for c in colors]
    first.save(out, "PDF", save_all=True, append_images=rest)
    return out.getvalue()


def blank_pdf() -> bytes:
    w = PdfWriter()
    w.add_blank_page(100, 100)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def colors(comic):
    return [Image.open(p).convert("RGB").getpixel((5, 5)) for p in comic.pages]


RED, GREEN, BLUE = (200, 40, 40), (40, 200, 40), (40, 40, 200)


def test_a_comic_made_on_the_site_from_pictures_or_a_pdf(tmp_path):
    root = tmp_path / "comics"
    folder = add_comic(root, "Two Minutes", [("b.png", picture(GREEN)), ("a.png", picture(RED))],
                       summary="It isn't even lit.", date="2026-11-24", characters=["Arnok", "Kael"])
    [comic] = load_comics(root)
    assert (folder, comic.title, comic.date, comic.characters) == ("Two Minutes", "Two Minutes", "2026-11-24", ["Arnok", "Kael"])
    assert [p.name for p in comic.pages] == ["01.png", "02.png"] and colors(comic) == [GREEN, RED]   # in the order sent

    assert add_comic(root, "Two Minutes", [("book.pdf", pdf(BLUE, RED, GREEN))]) == "Two Minutes 2"
    second = load_comics(root)[1]
    assert len(second.pages) == 3 and [c[2] > 150 for c in colors(second)] == [True, False, False]
    with pytest.raises(ValueError, match="PyMuPDF"):
        add_comic(root, "Text only", [("text.pdf", blank_pdf())])
    with pytest.raises(ValueError):
        add_comic(root, "Broken", [("x.png", b"not a picture")])
    with pytest.raises(ValueError):
        add_comic(root, "", [("a.png", picture())])
    with pytest.raises(ValueError):
        add_comic(root, "Dated", [("a.png", picture())], date="yesterday")
    assert sorted(d.name for d in root.iterdir()) == ["Two Minutes", "Two Minutes 2"]    # nothing half made is left

    # the pages put in another order, one taken out, one more added after
    change_comic(comic, order=[2], uploads=[("c.jpg", picture(BLUE, "JPEG"))], fields={"summary": "Lit now."})
    [comic, _] = load_comics(root)
    assert [p.name for p in comic.pages] == ["01.png", "02.jpg"] and colors(comic)[0] == RED
    assert comic.summary == "Lit now." and comic.title == "Two Minutes" and comic.characters == ["Arnok", "Kael"]
    assert len(list((comic.folder / DELETED).iterdir())) == 1
    with pytest.raises(ValueError):
        change_comic(comic, order=[])
    with pytest.raises(ValueError):
        change_comic(comic, order=[1, 1])

    delete_comic(root, comic)
    assert [c.title for c in load_comics(root)] == ["Two Minutes"] and (root / DELETED / "Two Minutes").is_dir()


def test_the_dm_adds_comics_and_players_read_them(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password"))
                                                        for n, role in (("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())

    def client(name):
        c = TestClient(create_app(engine, warm_up=False))
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    seif, rica = client("Seif"), client("Rica")
    files = [("files", ("1.png", picture(RED), "image/png")), ("files", ("2.png", picture(GREEN), "image/png"))]
    assert seif.post("/api/comics", data={"title": "Nope"}, files=files).status_code == 403
    made = rica.post("/api/comics", data={"title": "Two Minutes", "date": "2026-11-24", "characters": ["Kael"]}, files=files).json()
    assert made["id"] == "two-minutes" and len(made["comics"][0]["pages"]) == 2
    assert rica.post("/api/comics", data={"title": "Bad"}, files=[("files", ("x.pdf", blank_pdf(), "application/pdf"))]).status_code == 422

    assert seif.put("/api/comics/two-minutes", json={"order": [2, 1]}).status_code == 403
    renamed = rica.put("/api/comics/two-minutes", json={"title": "Three Minutes", "order": [2, 1]}).json()
    assert renamed["id"] == "three-minutes"                      # the title makes the id; the folder stays
    assert seif.get(renamed["comics"][0]["pages"][0]).status_code == 200
    more = rica.post("/api/comics/three-minutes/pages", files=[("files", ("3.png", picture(BLUE), "image/png"))]).json()
    assert len(more["comics"][0]["pages"]) == 3
    assert seif.delete("/api/comics/three-minutes").status_code == 403
    assert rica.delete("/api/comics/three-minutes").json()["comics"] == []
