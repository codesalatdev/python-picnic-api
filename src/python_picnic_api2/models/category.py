"""Category model, parsed from category pages and article deep-links."""

import re
from urllib.parse import urlencode

from .base import PicnicModel
from .pml import find, walk

# Deep-link on a product's category button, e.g.
# ``app.picnic://categories/1000/l2/2000/l3/3000``.
_CATEGORY_DEEPLINK = re.compile(
    r"app\.picnic://categories/(\d+)/l2/(\d+)/l3/(\d+)"
)
# Deep-link to the category overview on an RSC product page, e.g.
# ``app.picnic://store/page;id=category-product-overview,category_id=2000,...``.
_OVERVIEW_DEEPLINK = re.compile(
    r"app\.picnic://store/page;id=(category-product-overview),(.+)"
)
_L3_FACET_PREFIX = "category_level_3."


class Category(PicnicModel):
    """A Picnic category identified by its L2/L3 ids."""

    l2_id: int | None = None
    l3_id: int | None = None
    name: str | None = None

    @classmethod
    def parse_deeplink(cls, target: str) -> tuple[int, int, int] | None:
        """Extract ``(l1_id, l2_id, l3_id)`` from a category deep-link target."""
        match = _CATEGORY_DEEPLINK.match(target or "")
        if not match:
            return None
        return tuple(int(group) for group in match.groups())  # type: ignore[return-value]

    @staticmethod
    def parse_overview_deeplink(target: str) -> tuple[int, str] | None:
        """Return ``(l2_id, page path)`` for a category-overview deep-link."""
        match = _OVERVIEW_DEEPLINK.match(target or "")
        if not match:
            return None
        params = dict(pair.partition("=")[::2] for pair in match.group(2).split(","))
        if not params.get("category_id", "").isdigit():
            return None
        path = f"/pages/{match.group(1)}?{urlencode(params)}"
        return int(params["category_id"]), path

    @classmethod
    def from_rsc_overview(cls, data, l2_id: int) -> "Category | None":
        """Build a :class:`Category` from an RSC ``category-product-overview`` page.

        The page preselects the product's L3 category as the facet
        ``category_level_3.<l3_id>``; the facet entry with that id carries the
        category name.
        """
        holder = next(
            (node for node in walk(data)
             if isinstance(node.get("initialSelectedFacetId"), str)),
            None,
        )
        if holder is None:
            return None
        facet_id = holder["initialSelectedFacetId"]
        l3_id = facet_id.removeprefix(_L3_FACET_PREFIX)
        if l3_id == facet_id or not l3_id.isdigit():
            return None
        facet = find(data, match={"facetId": facet_id, "name": None})
        return cls(
            l2_id=l2_id,
            l3_id=int(l3_id),
            name=facet["name"] if facet else None,
            raw=data,
        )


__all__ = ["Category"]
