"""Integration tests against the live Picnic API.

Configured through the environment (or a local ``.env``):

- ``AUTH_TOKEN``: token of the account to test with.
- ``COUNTRY_CODE``: ``DE`` or ``NL``; picks the reference data below.
- ``PICNIC_AGENT`` (optional): ``x-picnic-agent`` to send instead of the
  library's pinned one. Newer app versions get some ``/pages/`` endpoints in
  other formats (e.g. React Server Components in NL), so this exercises those
  parsers.

Tests marked ``cart`` change the account's shopping cart; deselect them with
``-m "not cart"`` on accounts that are in use.
"""

import os
import time

import pytest
from dotenv import load_dotenv

from python_picnic_api2 import (
    Article,
    Cart,
    Delivery,
    DeliverySlots,
    DeliverySummary,
    PicnicAPI,
    SearchResult,
    User,
)

load_dotenv()

auth_token = os.getenv("AUTH_TOKEN")
country_code = os.getenv("COUNTRY_CODE", "NL").upper()
agent = os.getenv("PICNIC_AGENT")

picnic = PicnicAPI(auth_token=auth_token, country_code=country_code)
if agent:
    picnic._picnic_headers["x-picnic-agent"] = agent

# A product per storefront with its name and L3 category, a barcode with the
# article it resolves to, and a search term.
_REFERENCE = {
    "DE": {
        "search": "kaffee",
        "article_id": "s1018620",
        "article_name": "Gut&Günstig H-Vollmilch 3,5%",
        "category_name": "H-Milch",
        "gtin": "4311501044209",
        "gtin_article_id": "s1018620",
    },
    "NL": {
        "search": "koffie",
        "article_id": "s1016222",
        "article_name": "Picnic Aromatico filterkoffie",
        "category_name": "Regular",
        "gtin": "8710398500373",
        "gtin_article_id": "s1001414",
    },
}
ref = _REFERENCE[country_code]
article_id = ref["article_id"]


@pytest.fixture(autouse=True)
def slow_down_tests():
    yield
    time.sleep(2)


def _get_amount(cart: Cart, product_id: str):
    items = cart.items[0].items
    product = next((item for item in items if item.id == product_id), None)
    quantities = [d.quantity for d in product.decorators if d.type == "QUANTITY"]
    return quantities[0]


def test_auth_token_valid():
    assert picnic.logged_in(), (
        f"Auth token is invalid or expired — renew the {country_code} token secret"
    )


def test_get_user():
    response = picnic.get_user()
    assert isinstance(response, User)
    assert response.contact_email


def test_search():
    response = picnic.search(ref["search"])
    assert isinstance(response, SearchResult)
    assert response.items
    ids = [item.id for item in response.items]
    assert all(ids)
    assert len(ids) == len(set(ids)), "search returned a product more than once"
    assert all(isinstance(item.display_price, int) for item in response.items)


def test_get_article():
    response = picnic.get_article(article_id)
    assert isinstance(response, Article)
    assert response.id == article_id
    assert response.name == ref["article_name"]
    assert isinstance(response.price, int)


def test_get_article_with_category_name():
    response = picnic.get_article(article_id, add_category=True)
    assert isinstance(response, Article)
    assert response.category is not None
    assert response.category.name == ref["category_name"]


def test_get_article_by_gtin():
    response = picnic.get_article_by_gtin(ref["gtin"])
    assert isinstance(response, Article)
    assert response.id == ref["gtin_article_id"]
    assert response.name


def test_get_article_by_gtin_unknown():
    response = picnic.get_article_by_gtin("4311501040000")
    assert response is None


def test_get_cart():
    response = picnic.get_cart()
    assert isinstance(response, Cart)
    assert response.id == "shopping_cart"


@pytest.mark.cart
def test_add_product():
    # need a clear cart for reproducibility
    picnic.clear_cart()
    response = picnic.add_product(article_id, count=2)

    assert isinstance(response, Cart)
    assert any(item.id == article_id for item in response.items[0].items)
    assert _get_amount(response, article_id) == 2


@pytest.mark.cart
def test_remove_product():
    # need a clear cart for reproducibility
    picnic.clear_cart()
    # add two so we can remove 1
    picnic.add_product(article_id, count=2)

    response = picnic.remove_product(article_id, count=1)
    amount = _get_amount(response, article_id)

    assert isinstance(response, Cart)
    assert amount == 1


@pytest.mark.cart
def test_clear_cart():
    # need a clear cart for reproducibility
    picnic.clear_cart()
    # add two so we can clear it
    picnic.add_product(article_id, count=2)

    response = picnic.clear_cart()

    assert isinstance(response, Cart)
    assert len(response.items) == 0


def test_get_delivery_slots():
    response = picnic.get_delivery_slots()
    assert isinstance(response, DeliverySlots)
    assert isinstance(response.delivery_slots, list)


def _require_deliveries(summaries: list) -> None:
    if not summaries:
        pytest.skip(f"the {country_code} test account has no deliveries")


def test_get_deliveries():
    response = picnic.get_deliveries()

    assert isinstance(response, list)
    _require_deliveries(response)
    assert isinstance(response[0], DeliverySummary)
    assert response[0].status == "COMPLETED"


def test_get_delivery():
    # get a id to test against
    summaries = picnic.get_deliveries()
    _require_deliveries(summaries)
    deliveryId = summaries[0].delivery_id

    response = picnic.get_delivery(deliveryId)
    assert isinstance(response, Delivery)
    assert response.status == "COMPLETED"
    assert response.id == deliveryId


def test_get_current_deliveries():
    response = picnic.get_current_deliveries()
    assert isinstance(response, list)
