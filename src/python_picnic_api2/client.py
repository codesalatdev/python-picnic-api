import json
import secrets
from hashlib import md5
from urllib.parse import quote

import typing_extensions

from .exceptions import PicnicAPIError, PicnicParseError
from .helper import _url_generator
from .models import (
    Article,
    Cart,
    Category,
    Delivery,
    DeliverySlots,
    DeliverySummary,
    SearchResult,
    User,
    pml,
    rsc,
)
from .session import (
    Picnic2FAError,
    Picnic2FARequired,
    PicnicAPISession,
    PicnicAuthError,
)

DEFAULT_URL = "https://storefront-prod.{}.picnicinternational.com/api/{}"
DEFAULT_COUNTRY_CODE = "NL"
DEFAULT_API_VERSION = "15"
# Pinned to an app version that still gets the /pages/ endpoints as PML JSON.
# Newer agents get them as a {"layout", "script"} wrapper (1.224-1.246) or as
# React Server Components (1.247+). Both are parsed too, chosen by the response's
# content type, but RSC search depends on _SEARCH_ACTION.
_PICNIC_AGENT = "30100;1.206.1-#15408"
# Server action the app calls to load search results when the search page is
# served as React Server Components.
_SEARCH_ACTION = "act_fetchSearchResults_169995c7443462f7"


def _is_rsc(response) -> bool:
    return response.headers.get("content-type", "").startswith(rsc.CONTENT_TYPE)


class PicnicAPI:
    def __init__(
        self,
        username: str = None,
        password: str = None,
        country_code: str = DEFAULT_COUNTRY_CODE,
        auth_token: str = None,
        device_id: str | None = None,
    ):
        self._country_code = country_code
        self._base_url = _url_generator(
            DEFAULT_URL, self._country_code, DEFAULT_API_VERSION
        )

        # Picnic seems to start blocking static device ids
        self._device_id = device_id or secrets.token_hex(8).upper()
        self._picnic_headers = {
            "x-picnic-agent": _PICNIC_AGENT,
            "x-picnic-did": self._device_id,
        }

        self.session = PicnicAPISession(auth_token=auth_token)

        # Login if not authenticated
        if not self.session.authenticated and username and password:
            self.login(username, password)

    @property
    def device_id(self) -> str:
        """The ``x-picnic-did`` value sent to Picnic; persist it to reuse it."""
        return self._device_id

    @staticmethod
    def _parse_json(response, url: str):
        """Decode a response body, raising a descriptive error if it is not JSON.

        Picnic's edge can answer with an HTML or plain-text page instead of the
        expected JSON (e.g. an HTTP 403 on ``/cart``). Without this the body
        error surfaces as a bare ``JSONDecodeError`` that hides the status code.
        """
        try:
            return response.json()
        except ValueError as error:
            body = response.text[:200]
            raise PicnicAPIError(
                "Picnic API returned a non-JSON response "
                f"(HTTP {response.status_code}) for {url}: {body!r}",
                status_code=response.status_code,
                body=body,
            ) from error

    def _get(self, path: str, add_picnic_headers=False):
        url = self._base_url + path

        # Make the request, add special picnic headers if needed
        headers = self._picnic_headers if add_picnic_headers else None
        response = self.session.get(url, headers=headers)
        return self._checked_json(response, url)

    def _checked_json(self, response, url: str):
        body = self._parse_json(response, url)
        if self._contains_auth_error(body):
            raise PicnicAuthError("Picnic authentication error")
        return body

    @staticmethod
    def _decode_rsc(response, url: str):
        if response.status_code >= 400:
            body = response.text[:200]
            raise PicnicAPIError(
                f"Picnic API returned HTTP {response.status_code} for {url}: {body!r}",
                status_code=response.status_code,
                body=body,
            )
        return rsc.decode(response.content)

    def _get_page(self, path: str) -> tuple[object, bool]:
        """GET a ``/pages/`` endpoint and return ``(data, is_rsc)``.

        Newer app versions get some pages as React Server Components
        (``text/x-component``) instead of PML JSON; those are decoded with
        :func:`rsc.decode`.
        """
        url = self._base_url + path
        response = self.session.get(url, headers=self._picnic_headers)
        if _is_rsc(response):
            return self._decode_rsc(response, url), True
        return self._checked_json(response, url), False

    def _run_action(self, action_id: str, params: dict):
        """Call an RSC server action the way the app does and decode its result."""
        url = f"{self._base_url}/pages/action/{action_id}"
        response = self.session.post(
            url, json={"params": json.dumps([params])}, headers=self._picnic_headers
        )
        if _is_rsc(response):
            return self._decode_rsc(response, url)
        body = str(self._checked_json(response, url))[:200]
        raise PicnicAPIError(
            f"Picnic server action {action_id} returned no RSC payload: {body!r}",
            status_code=response.status_code,
            body=body,
        )

    def _post(
        self, path: str, data=None, base_url_override=None, add_picnic_headers=False
    ):
        url = (base_url_override if base_url_override else self._base_url) + path
        kwargs = {"json": data}
        if add_picnic_headers:
            kwargs["headers"] = self._picnic_headers
        response = self.session.post(url, **kwargs)
        body = self._parse_json(response, url)

        if self._contains_auth_error(body):
            raise PicnicAuthError(
                f"Picnic authentication error: {body['error'].get('message')}"
            )

        return body

    @staticmethod
    def _contains_auth_error(response):
        if not isinstance(response, dict):
            return False

        error_code = response.get("error", {}).get("code")
        return error_code == "AUTH_ERROR" or error_code == "AUTH_INVALID_CRED"

    @staticmethod
    def _requires_2fa(response):
        if not isinstance(response, dict):
            return False

        return "second_factor_authentication_required" in response \
        and response["second_factor_authentication_required"] is True

    def login(self, username: str, password: str):
        path = "/user/login"
        secret = md5(password.encode("utf-8")).hexdigest()
        data = {"key": username, "secret": secret, "client_id": 30100}

        response = self._post(path, data, add_picnic_headers=True)

        if self._requires_2fa(response):
            raise Picnic2FARequired(
                message=response.get("error", {}).get(
                    "message", "Two-factor authentication required"
                ),
                response=response,
            )

        return response

    def _post_2fa(self, path: str, data=None):
        """POST for 2FA endpoints that may return empty (204) or JSON error bodies."""
        url = self._base_url + path
        response = self.session.post(url, json=data, headers=self._picnic_headers)

        if response.status_code == 204 or not response.content:
            return None

        json_body = self._parse_json(response, url)

        # This should not happen because password auth is already done
        # at this point, but just in case.
        if self._contains_auth_error(json_body):
            raise PicnicAuthError(
                f"Picnic authentication error: {json_body['error'].get('message')}"
            )

        error = json_body.get("error", {})
        if error.get("code"):
            raise Picnic2FAError(
                message=error.get("message", "Two-factor authentication failed"),
                code=error["code"],
            )

        return json_body

    def generate_2fa_code(self, channel: str = "SMS"):
        """Request a 2FA code to be sent via the specified channel.

        Args:
            channel: The delivery channel ("SMS" or "EMAIL").

        Raises:
            Picnic2FAError: If the server returns an error (e.g. invalid channel).
        """
        path = "/user/2fa/generate"
        data = {"channel": channel}
        self._post_2fa(path, data)

    def verify_2fa_code(self, code: str):
        """Verify the 2FA code to complete authentication.

        Args:
            code: The OTP code received via SMS or email.

        Raises:
            Picnic2FAError: If the OTP code is invalid.
        """
        path = "/user/2fa/verify"
        data = {"otp": code}
        self._post_2fa(path, data)

    def logged_in(self):
        return self.session.authenticated

    def get_user(self) -> User:
        return User.from_api(self._get("/user"))

    def search(self, term: str) -> SearchResult:
        path = f"/pages/search-page-results?search_term={quote(term)}"
        data, is_rsc = self._get_page(path)
        if not is_rsc:
            return SearchResult.from_page(data)

        # The RSC page only renders the search shell; the app loads the results
        # through a server action, using the ids the page assigned to the search.
        params = next(
            (node for node in pml.walk(data) if "searchSessionId" in node), None
        )
        if params is None:
            raise PicnicParseError(
                "Could not find the search parameters",
                endpoint="search-page-results",
            )
        results = self._run_action(_SEARCH_ACTION, {
            "requestedSorting": "RELEVANCE",
            "searchId": params["searchId"],
            "searchQuery": term,
            "searchSessionId": params["searchSessionId"],
        })
        return SearchResult.from_rsc(results)

    def get_cart(self) -> Cart:
        return Cart.from_api(self._get("/cart", add_picnic_headers=True))

    def get_article(self, article_id: str, add_category=False) -> Article | None:
        path = f"/pages/product-details-page-root?id={article_id}" + \
            "&show_category_action=true"
        data, is_rsc = self._get_page(path)

        parse = Article.from_rsc if is_rsc else Article.from_page
        article = parse(data, article_id)
        if article is None:
            return None

        if add_category:
            article.category = (
                self._rsc_article_category(data, article_id) if is_rsc
                else self._page_article_category(data)
            )
            if article.category is None:
                raise PicnicParseError(
                    f"Could not extract category from article with id {article_id}",
                    endpoint="product-details-page-root",
                )

        return article

    def _page_article_category(self, data) -> Category | None:
        cat_ids = Article.category_ids_from_page(data)
        if cat_ids is None:
            return None
        _, l2_id, l3_id = cat_ids
        return self.get_category_by_ids(l2_id, l3_id)

    def _rsc_article_category(self, data, article_id: str) -> Category | None:
        deeplink = Article.category_deeplink_from_rsc(data, article_id)
        cat_ids = Category.parse_deeplink(deeplink)
        if cat_ids is not None:
            _, l2_id, l3_id = cat_ids
            return self.get_category_by_ids(l2_id, l3_id)
        overview = Category.parse_overview_deeplink(deeplink)
        if overview is None:
            return None
        l2_id, path = overview
        overview_data, _ = self._get_page(path)
        return Category.from_rsc_overview(overview_data, l2_id)

    def get_article_category(self, article_id: str):
        """Return the raw category payload for an article.

        Not modelled: this endpoint appears to have been removed by Picnic (it
        returns an error object, like ``get_categories``). Kept for backwards
        compatibility; returns the raw dict. Use ``get_article(id,
        add_category=True)`` to resolve an article's category instead.
        """
        path = "/articles/" + article_id + "/category"
        return self._get(path)

    def add_product(self, product_id: str, count: int = 1) -> Cart:
        data = {"product_id": product_id, "count": count}
        return Cart.from_api(self._post("/cart/add_product", data,
                                        add_picnic_headers=True))

    def remove_product(self, product_id: str, count: int = 1) -> Cart:
        data = {"product_id": product_id, "count": count}
        return Cart.from_api(self._post("/cart/remove_product", data,
                                        add_picnic_headers=True))

    def clear_cart(self) -> Cart:
        return Cart.from_api(self._post("/cart/clear", add_picnic_headers=True))

    def get_delivery_slots(self) -> DeliverySlots:
        return DeliverySlots.from_api(self._get("/cart/delivery_slots"))

    def get_delivery(self, delivery_id: str) -> Delivery:
        path = "/deliveries/" + delivery_id
        return Delivery.from_api(self._get(path))

    def get_delivery_scenario(self, delivery_id: str):
        """Return the raw driving-scenario payload for a delivery.

        Not modelled: it is only populated while a delivery is en route, so
        there is no stable sample to build a model against. Returns the raw dict.
        """
        path = "/deliveries/" + delivery_id + "/scenario"
        return self._get(path, add_picnic_headers=True)

    def get_delivery_position(self, delivery_id: str):
        """Return the raw driver-position payload for a delivery.

        Not modelled: only populated while a delivery is en route (otherwise
        empty). Returns the raw dict.
        """
        path = "/deliveries/" + delivery_id + "/position"
        return self._get(path, add_picnic_headers=True)

    @typing_extensions.deprecated(
        """The option to show unsummarized deliveries was removed by picnic.
        The optional parameter 'summary' will be removed in the future and default
        to True.
        You can ignore this warning if you do not pass the 'summary' argument to
        this function."""
    )
    def get_deliveries(
        self, summary: bool = True, data: list = None
    ) -> list[DeliverySummary]:
        data = [] if data is None else data
        if not summary:
            raise NotImplementedError()
        raw = self._post("/deliveries/summary", data=data)
        return [DeliverySummary.from_api(item) for item in raw]

    def get_current_deliveries(self) -> list[DeliverySummary]:
        return self.get_deliveries(data=["CURRENT"])

    def get_categories(self, depth: int = 0):
        raise NotImplementedError("This endpoint has been removed by picnic\
        and is no longer functional.")

    def get_category_by_ids(self, l2_id: int, l3_id: int) -> Category:
        path = "/pages/L2-category-page-root" + \
            f"?category_id={l2_id}&l3_category_id={l3_id}"
        data = self._get(path, add_picnic_headers=True)
        node = pml.find(
            data, id=f"vertical-article-tiles-sub-header-{l3_id}")
        if node is None:
            raise PicnicParseError(
                "Could not find category with specified IDs",
                endpoint="L2-category-page-root",
            )
        return Category(
            l2_id=l2_id, l3_id=l3_id,
            name=pml.accessibility_label(node), raw=data)

    def get_article_by_gtin(self, etan: str, maxRedirects: int = 5):
        # Finds the article ID for a gtin/ean (barcode).

        url = "https://picnic.app/" + self._country_code.lower() + "/qr/gtin/" + etan
        while maxRedirects > 0:
            if url == "http://picnic.app/nl/link/store/storefront":
                # gtin unknown
                return None
            r = self.session.get(
                url, headers=self._picnic_headers, allow_redirects=False
            )
            maxRedirects -= 1
            if ";id=" in r.url:
                # found the article id
                return self.get_article(r.url.split(";id=", 1)[1])
            if "Location" not in r.headers:
                # article id not found but also no futher redirect
                return None
            url = r.headers["Location"]
        return None


__all__ = ["PicnicAPI"]
