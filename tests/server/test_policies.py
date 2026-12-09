# Starlette's TestClient is typed against httpx2, which isn't installed (we use httpx),
# so pyright can't see its response types here.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false
import json

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from agentwatch.policyfile import default_policy_text

GOOD = """\
format: 1
mode: enforce
default: allow
rules:
  - id: protect-keys
    actions: [read]
    paths: ["~/secrets/**"]
    decision: deny
    message: Keys are off limits.
"""

BAD = """\
format: 1
mode: enforce
default: allow
rules:
  - id: Bad_Id
    actions: [read, launch]
    paths: ["relative/path"]
    decision: deny
"""


def _save(client: TestClient, yaml_text: str, note: str = "first rules") -> int:
    response = client.post("/policies/new", data={"yaml_text": yaml_text, "note": note, "action": "save"})
    assert response.status_code == 303, response.text
    return int(response.headers["location"].rsplit("/", 1)[1])


def test_empty_history_offers_the_default_policy(logged_in: TestClient) -> None:
    page = logged_in.get("/policies").text
    assert "No policy saved yet" in page
    editor = logged_in.get("/policies/new").text
    first_rule_id = next(line for line in default_policy_text().splitlines() if "- id:" in line)
    assert first_rule_id.strip() in editor


def test_save_stores_a_version_with_author_note_and_compiled_policy(
    logged_in: TestClient, engine: Engine
) -> None:
    version = _save(logged_in, GOOD, note="Block keys for S2")
    assert version == 1
    with engine.connect() as conn:
        row = conn.execute(text("SELECT author, note, yaml_text, compiled_json FROM policies")).one()
    assert (row.author, row.note, row.yaml_text) == ("priya", "Block keys for S2", GOOD)
    compiled = json.loads(row.compiled_json)
    assert compiled["revision"] == "1"
    assert compiled["rules"][0]["id"] == "protect-keys"


def test_each_save_is_a_new_version_and_history_lists_them_newest_first(logged_in: TestClient) -> None:
    _save(logged_in, GOOD, note="first")
    _save(logged_in, GOOD.replace("Keys are off limits.", "No keys."), note="second")
    page = logged_in.get("/policies").text
    assert page.index("second") < page.index("first")
    assert "priya" in page


def test_editor_starts_from_the_latest_version(logged_in: TestClient) -> None:
    _save(logged_in, GOOD)
    assert "Keys are off limits." in logged_in.get("/policies/new").text


def test_version_page_shows_its_yaml(logged_in: TestClient) -> None:
    version = _save(logged_in, GOOD, note="first rules")
    page = logged_in.get(f"/policies/{version}")
    assert page.status_code == 200
    assert "protect-keys" in page.text
    assert "first rules" in page.text


def test_unknown_version_is_404(logged_in: TestClient) -> None:
    assert logged_in.get("/policies/99").status_code == 404


def test_check_lists_every_error_and_saves_nothing(logged_in: TestClient, engine: Engine) -> None:
    response = logged_in.post("/policies/new", data={"yaml_text": BAD, "note": "n", "action": "check"})
    assert response.status_code == 422
    assert "Bad_Id" in response.text
    assert "launch" in response.text
    assert "relative/path" in response.text
    assert BAD.splitlines()[4] in response.text  # the YAML stays in the editor
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM policies")).scalar_one() == 0


def test_check_of_valid_yaml_says_so_and_saves_nothing(logged_in: TestClient, engine: Engine) -> None:
    response = logged_in.post("/policies/new", data={"yaml_text": GOOD, "note": "", "action": "check"})
    assert response.status_code == 200
    assert "No problems found" in response.text
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM policies")).scalar_one() == 0


def test_save_of_invalid_yaml_is_refused(logged_in: TestClient, engine: Engine) -> None:
    response = logged_in.post("/policies/new", data={"yaml_text": BAD, "note": "n", "action": "save"})
    assert response.status_code == 422
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM policies")).scalar_one() == 0


def test_save_without_a_note_is_refused(logged_in: TestClient) -> None:
    response = logged_in.post("/policies/new", data={"yaml_text": GOOD, "note": "  ", "action": "save"})
    assert response.status_code == 422
    assert "note" in response.text.lower()


def test_yaml_is_escaped_in_pages(logged_in: TestClient) -> None:
    hostile = GOOD.replace("Keys are off limits.", "'<script>alert(1)</script>'")
    version = _save(logged_in, hostile)
    page = logged_in.get(f"/policies/{version}").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_oversized_form_is_refused(logged_in: TestClient) -> None:
    response = logged_in.post(
        "/policies/new", data={"yaml_text": "x" * 2_000_000, "note": "n", "action": "save"}
    )
    assert response.status_code == 413
