"""Search-result models, parsed from the ``search-page-results`` page.

Older app versions get the results inside a PML page (:meth:`SearchResult.from_page`);
newer ones get them from a server action as an RSC tree
(:meth:`SearchResult.from_rsc`).
"""

import json
import re

from .base import PicnicModel
from .pml import find_all, walk
from .rsc import suffix_text

# ``sole_article_id`` is buried as a serialized string somewhere inside a tile.
_SOLE_ARTICLE_ID_PATTERN = re.compile(r'"sole_article_id":"(\w+)"')


class SearchResultItem(PicnicModel):
    """A single product tile in a search result.

    Picnic's tile payload only carries ``display_price`` (the price shown on the
    tile, in integer cents) — there is no separate ``price`` key — so that is the
    field to read. ``price_ranges`` is populated instead of ``display_price`` for
    some promotional tiles.
    """

    id: str
    name: str | None = None
    display_price: int | None = None
    image_id: str | None = None
    unit_quantity: str | None = None
    unit_quantity_sub: str | None = None
    max_count: int | None = None
    price_ranges: list | None = None
    sole_article_id: str | None = None
    decorators: list = []


class SearchResult(PicnicModel):
    """A search response: a collection of product tiles."""

    items: list[SearchResultItem] = []

    @classmethod
    def from_page(cls, data: dict) -> "SearchResult":
        """Build a :class:`SearchResult` from a ``search-page-results`` payload.

        Finds ``SELLING_UNIT_TILE`` nodes anywhere in the payload, merges each
        node's ``sellingUnit`` payload with its ``sole_article_id``. Newer app
        versions wrap the page in ``{"layout": ..., "script": ...}``, so the
        tiles are not searched for under a fixed path. A product can be listed
        more than once (e.g. in several sections); it is returned once, at its
        first position.
        """
        nodes = find_all(
            data, match={"type": "SELLING_UNIT_TILE", "sellingUnit": {}}
        )

        items: list[SearchResultItem] = []
        seen: set[str] = set()
        for node in nodes:
            fields = dict(node.get("sellingUnit", {}))
            if fields.get("id") in seen:
                continue
            seen.add(fields.get("id"))
            sole_ids = _SOLE_ARTICLE_ID_PATTERN.findall(json.dumps(node))
            if sole_ids:
                fields["sole_article_id"] = sole_ids[0]
            item = SearchResultItem.model_validate(fields)
            item.raw = node
            items.append(item)

        return cls(items=items, raw=data)

    @classmethod
    def from_rsc(cls, data) -> "SearchResult":
        """Build a :class:`SearchResult` from the RSC search-results tree.

        Each result is a ``"sellable"`` view model. Its ``name`` is composed as
        ``"<brand> <prefix><title>"`` like :attr:`Article.name`, from the short
        tile title the app shows: the view model has no full product name, so
        names can be shorter than those from :meth:`from_page`. ``price_ranges``
        use the same ``price``/``from_quantity`` keys as the PML tiles.
        ``max_count``, ``unit_quantity_sub`` and ``sole_article_id`` are not
        part of the view model and stay ``None``.

        Results are listed per store (supermarket, fresh market, ...) and a
        product can appear in several; each product is returned once, at its
        first position.
        """
        items: list[SearchResultItem] = []
        seen: set[str] = set()
        for node in walk(data):
            if node.get("type") != "sellable" or not isinstance(node.get("id"), str):
                continue
            if node["id"] in seen:
                continue
            seen.add(node["id"])
            title_parts = node.get("title") or {}
            title = ((title_parts.get("prefix") or "")
                     + (title_parts.get("title") or "")).strip()
            brand = (node.get("subtitle") or {}).get("text")
            price = node.get("price") or {}
            ranges = price.get("priceRanges")
            image = (node.get("images") or {}).get("primaryImage") or {}
            item = SearchResultItem(
                id=node["id"],
                name=" ".join(part for part in (brand, title) if part) or None,
                display_price=price.get("basePrice"),
                image_id=image.get("imageId"),
                unit_quantity=suffix_text(node.get("suffixes"), "TEXT"),
                price_ranges=[
                    {"price": entry["price"], "from_quantity": entry["fromQuantity"]}
                    for entry in ranges
                ] if ranges else None,
            )
            item.raw = node
            items.append(item)
        return cls(items=items, raw=data)


__all__ = ["SearchResult", "SearchResultItem"]
