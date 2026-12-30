"""The web page, as the container image serves it."""

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.main import serve_ui


@pytest.fixture
def client(tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    ui = tmp_path / "ui"
    (ui / "assets").mkdir(parents=True)
    (ui / "index.html").write_text("the page")
    (ui / "assets" / "app.js").write_text("the script")
    application = FastAPI()
    serve_ui(application, ui)
    return AsyncClient(transport=ASGITransport(app=application), base_url="http://test")


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/", "the page"),
        ("/ontologies/new", "the page"),
        ("/assets/app.js", "the script"),
        ("/..%2Fsecret.txt", "the page"),
        ("/assets/..%2F..%2Fsecret.txt", "the page"),
    ],
)
async def test_paths(client, path, body):
    response = await client.get(path)
    assert (response.status_code, response.text) == (200, body)


async def test_an_unknown_api_path_is_not_the_page(client):
    assert (await client.get("/api/nothing")).status_code == 404
