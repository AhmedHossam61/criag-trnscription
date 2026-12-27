import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter

from craig_transcriber.rag.engine import RagEngine
from craig_transcriber.server.app import create_app
from craig_transcriber.server.auth import User, hash_password, save_users
from craig_transcriber.server.comics import (DELETED, WORDS, Rewritten, _when_free, add_comic, change_comic, delete_comic,
                                             load_comics, page_words, write_page)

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


# -- writing on the pages ---------------------------------------------------------------

def bubble(text="It isn't even lit.", **more) -> dict:
    return {"id": "a1", "kind": "speech", "text": text, "x": 400, "y": 300, "w": 260, "h": 120} | more


def test_words_on_a_page_can_be_changed_and_taken_off(tmp_path):
    root = tmp_path / "comics"
    add_comic(root, "Two Minutes", [("a.png", picture(RED)), ("b.png", picture(GREEN))])
    comic = load_comics(root)[0]
    clean = comic.pages[0].read_bytes()
    first = page_words(comic, comic.pages[0])
    assert first["items"] == [] and first["clean"] == comic.pages[0]

    write_page(comic, 1, [bubble()], picture(BLUE, "JPEG"), rev=first["rev"], by="Seif")
    comic = load_comics(root)[0]
    assert [p.name for p in comic.pages] == ["01.jpg", "02.png"]                 # the drawn page in its place
    now = page_words(comic, comic.pages[0])
    assert now["items"][0]["text"] == "It isn't even lit." and now["by"] == "Seif"
    assert now["clean"].read_bytes() == clean and comic.said() == "It isn't even lit."

    with pytest.raises(Rewritten):                                                # opened before Seif's words
        write_page(comic, 1, [bubble("Mine")], picture(GREEN, "JPEG"), rev=first["rev"], by="Rica")
    write_page(comic, 1, [bubble("It's lit.")], picture(GREEN, "JPEG"), rev=now["rev"], by="Rica")
    comic = load_comics(root)[0]
    assert comic.said() == "It's lit."
    assert len(list((comic.folder / WORDS).glob("*"))) == 2                       # one set of words, one clean picture

    # the words follow the page when the pages are put in another order, and a page taken out keeps its own
    change_comic(comic, order=[2, 1])
    comic = load_comics(root)[0]
    assert [bool(page_words(comic, p)["items"]) for p in comic.pages] == [False, True]

    write_page(comic, 2, [], None, rev=page_words(comic, comic.pages[1])["rev"])
    comic = load_comics(root)[0]
    assert comic.pages[1].read_bytes() == clean and comic.pages[1].name == "02.png" and comic.said() == ""
    assert [d.name for d in (comic.folder / WORDS).iterdir()] == [DELETED]        # the words, kept aside


def test_a_picture_that_isnt_the_page_is_refused(tmp_path):
    root = tmp_path / "comics"
    add_comic(root, "Two Minutes", [("a.png", picture(RED))])
    comic = load_comics(root)[0]
    rev, before = page_words(comic, comic.pages[0])["rev"], comic.pages[0].read_bytes()
    wide = io.BytesIO()
    Image.new("RGB", (200, 80)).save(wide, "JPEG")
    for bad in (wide.getvalue(), b"not a picture", None):
        with pytest.raises(ValueError):
            write_page(comic, 1, [bubble()], bad, rev=rev)
    assert comic.pages[0].read_bytes() == before and not (comic.folder / WORDS).exists()


def test_a_page_being_sent_to_someone_is_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr("craig_transcriber.server.comics.time.sleep", lambda s: None)
    calls = []

    def busy(times):
        def change():
            calls.append(1)
            if len(calls) <= times:
                raise PermissionError("in use")
        return change
    _when_free(busy(3))
    assert len(calls) == 4
    calls.clear()
    with pytest.raises(ValueError, match="opening this page"):
        _when_free(busy(99))


def test_drafts_and_writing_on_the_site(archive):
    (archive.root / "config").mkdir(exist_ok=True)
    save_users(archive.root / "config" / "users.toml", [User(n, role, hash_password("a-long-password")) for n, role in
                                                        (("Ahmed", "admin"), ("Rica", "dm"), ("Seif", "member"))])
    engine = RagEngine(archive, embedder=FakeEmbedder(), reranker=FakeReranker(), llm=FakeLLM())
    app = create_app(engine, warm_up=False)

    def client(name):
        c = TestClient(app)
        c.post("/login", data={"name": name, "password": "a-long-password"})
        return c

    ahmed, rica, seif = client("Ahmed"), client("Rica"), client("Seif")
    made = rica.post("/api/comics", data={"title": "Two Minutes", "draft": "true"},
                     files=[("files", ("1.png", picture(RED), "image/png"))]).json()
    assert made["comics"][0]["draft"] is True

    # players write on the comics too, until an admin turns it off
    [page] = seif.get("/api/comics/two-minutes/words").json()["pages"]
    assert seif.get(page["clean"]).content == picture(RED)

    def write(who, items, rev, drawn=picture(BLUE, "JPEG")):
        return who.post("/api/comics/two-minutes/pages/1/words", data={"words": json.dumps({"items": items}), "rev": rev},
                        files={"picture": ("page.jpg", drawn, "image/jpeg")})

    saved = write(seif, [bubble("Wait two minutes.", tail=[300, 500])], page["rev"]).json()
    assert saved["page"]["by"] == "Seif" and saved["page"]["items"][0]["tail"] == [300, 500]
    assert seif.get(saved["comics"][0]["pages"][0]).content == picture(BLUE, "JPEG")
    assert seif.get(saved["page"]["clean"]).content == picture(RED)
    assert write(rica, [bubble("Mine")], page["rev"]).status_code == 409
    for wrong in (bubble(kind="shape"), bubble(ink="red"), bubble(x="NaN"), bubble(extra=1), bubble("x" * 601)):
        assert write(rica, [wrong], saved["page"]["rev"]).status_code == 422

    # a draft isn't news, and those who don't make comics don't see it
    def comics_news(who):
        return [g for g in who.get("/api/news").json()["groups"] if g["kind"] == "comics"]
    for key in ("comics", "write_comics"):
        ahmed.put("/api/privileges", json={"role": "member", "privilege": key, "on": False})
    assert seif.get("/api/comics").json()["comics"] == [] and seif.get("/api/comics/two-minutes/pages/1").status_code == 404
    assert seif.get("/api/comics/two-minutes/words").status_code == 403
    assert write(seif, [bubble()], saved["page"]["rev"]).status_code == 403
    assert not seif.get("/api/search", params={"q": "wait minutes"}).json()["groups"]
    comics_news(seif)
    [group] = rica.get("/api/search", params={"q": "wait minutes"}).json()["groups"]
    assert group["kind"] == "comic" and "Wait two minutes" in group["items"][0]["sub"]      # found by a bubble's words

    assert rica.put("/api/comics/two-minutes", json={"draft": False}).json()["comics"][0]["draft"] is False
    assert [c["title"] for c in seif.get("/api/comics").json()["comics"]] == ["Two Minutes"]
    assert comics_news(seif)                                                               # new to Seif from now on
