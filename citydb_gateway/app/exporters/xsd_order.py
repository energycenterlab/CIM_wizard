"""Put an element's children in the order its XSD content model requires.

ADE properties hook into CityGML through substitution groups at fixed positions (e.g.
`core:_GenericApplicationPropertyOfCityObject` sits before `bldg:class`), and ADE types
have their own sequences. Rather than hand-coding those orders, the rank of each child
is read from the compiled CityGML + Energy ADE schema (xmlschema), counting a
substitution-group member at its head's position. Sorting is stable, so repeated
elements keep their order.
"""

from __future__ import annotations

from functools import lru_cache

from lxml import etree

from app.validation.xsd import xmlschema_schema


@lru_cache(maxsize=None)
def _rank_table(parent_tag: str) -> dict[str, int] | None:
    declaration = xmlschema_schema().maps.elements.get(parent_tag)
    if declaration is None:
        return None
    content = getattr(declaration.type, "content", None)
    if content is None or not hasattr(content, "iter_elements"):
        return None
    ranks: dict[str, int] = {}
    for index, model_element in enumerate(content.iter_elements()):
        ranks.setdefault(model_element.name, index)
        for substitute in model_element.iter_substitutes():
            ranks.setdefault(substitute.name, index)
    return ranks


def sort_children(element: etree._Element) -> None:
    ranks = _rank_table(element.tag)
    if not ranks:
        return
    children = list(element)
    ordered = sorted(children, key=lambda child: ranks.get(child.tag, len(ranks)))
    if ordered != children:
        element[:] = ordered
