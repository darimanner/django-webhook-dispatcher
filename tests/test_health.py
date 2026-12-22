import pytest
from django.test import Client
from pytest_django import DjangoAssertNumQueries


# django_assert_num_queries needs database access to count the zero queries.
@pytest.mark.django_db
def test_live_returns_ok_without_database_queries(
    client: Client, django_assert_num_queries: DjangoAssertNumQueries
) -> None:
    with django_assert_num_queries(0):
        response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
