import json
import re
from typing import Any

import pytest
from rest_framework.test import APIClient


@pytest.fixture
def schema(db: None) -> Any:
    response = APIClient().get("/api/schema/", {"format": "json"})
    assert response.status_code == 200
    return json.loads(response.content)


def test_swagger_ui_is_public(db: None) -> None:
    response = APIClient().get("/api/docs/")

    assert response.status_code == 200
    assert "/api/schema/" in response.content.decode()


def test_swagger_ui_files_come_from_one_exact_release(db: None) -> None:
    # The page shares the origin of the admin, so a new release must not run by itself.
    page = APIClient().get("/api/docs/").content.decode()

    versions = re.findall(r"swagger-ui-dist@([^/\"']+)/([\w.-]+)", page)
    assert {name for _, name in versions} >= {
        "swagger-ui.css",
        "swagger-ui-bundle.js",
        "favicon-32x32.png",
    }
    assert all(re.fullmatch(r"\d+\.\d+\.\d+", version) for version, _ in versions)


def test_only_the_endpoint_create_response_has_the_secret(schema: Any) -> None:
    with_secret = {
        name
        for name, component in schema["components"]["schemas"].items()
        if "secret" in component.get("properties", {})
    }
    responses_with_it = [
        (path, method, code)
        for path, operations in schema["paths"].items()
        for method, operation in operations.items()
        for code, response in operation["responses"].items()
        for name in with_secret
        if f'/{name}"' in json.dumps(response)
    ]

    assert len(with_secret) == 1
    assert responses_with_it == [("/api/v1/endpoints/", "post", "201")]


def test_event_create_documents_the_key_header_and_every_answer(schema: Any) -> None:
    operation = schema["paths"]["/api/v1/events/"]["post"]

    assert set(operation["responses"]) == {"200", "201", "400", "409"}
    header = next(item for item in operation["parameters"] if item["name"] == "Idempotency-Key")
    assert header["in"] == "header"
    assert header["schema"]["maxLength"] == 255
