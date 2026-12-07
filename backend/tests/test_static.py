from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import mount_frontend


def make_client(tmp_path) -> TestClient:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>app</html>")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    app = FastAPI()

    @app.get("/api/ping")
    def ping() -> dict:
        return {"ok": True}

    mount_frontend(app, tmp_path)
    return TestClient(app)


def test_client_routes_fall_back_to_index(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/symbols/MU?period=day").text == "<html>app</html>"
    assert client.get("/").text == "<html>app</html>"
    assert client.get("/valuation").headers["cache-control"] == "no-cache"


def test_index_is_revalidated_after_each_build(tmp_path):
    client = make_client(tmp_path)
    for path in ("/", "/valuation"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_built_files_are_served(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/favicon.svg").text == "<svg/>"


def test_api_routes_are_not_swallowed(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/api/ping").json() == {"ok": True}
    assert client.get("/api/missing").status_code == 404


def test_paths_outside_the_build_are_not_served(tmp_path):
    (tmp_path.parent / "secret.txt").write_text("secret")
    client = make_client(tmp_path)
    assert "secret" not in client.get("/../secret.txt").text
    assert "secret" not in client.get("/%2e%2e/secret.txt").text
