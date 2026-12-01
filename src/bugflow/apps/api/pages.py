"""What every page this server serves shares: its stylesheet, the
operator's theme over it, the name the pages are headed with and the
icon a browser shows for them.

``GET /pages.css`` is the stylesheet every page loads, and
``GET /theme.css`` the one each loads after it. The theme is the file
``PAGES_THEME`` names, read when the API starts, and is empty where
none is named, so the pages look as the stylesheet makes them. A rule
in the theme overrides the stylesheet's, so an operator restyles the
pages without changing them.

``PAGES_BRAND`` is the name each page's navigation begins with, or none
where it is not set.

``PAGES_ICON`` names an SVG file, read when the API starts, which
``GET /icon.svg`` serves and each page names as its icon. Where none is
named, the route is not found and the pages name no icon. None of the
three needs a token: none holds data.
"""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from html import escape
from importlib.resources import files
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import PlainTextResponse, Response

from bugflow.apps.api.sign_in import sign_in_routes
from bugflow.shared.domain.values.caller import Caller

#: The stylesheet every page loads, kept beside this module.
STYLE = "pages.css"
#: Where a page's navigation puts the brand.
BRAND_MARK = "<!-- brand -->"
#: The link to the theme in a page's head, and where it is beside the
#: server's root, which the link to the icon follows.
THEME_LINK = re.compile(r'<link rel="stylesheet" href="([^"]*)theme\.css">')


@dataclass(frozen=True)
class PageLook:
    """How an operator dresses the pages: a stylesheet loaded after the
    pages' own, the name their navigation begins with, and the SVG a
    browser shows as their icon."""

    theme: str = ""
    brand: str = ""
    icon: str = ""


#: The pages as the package makes them: no theme, no brand and no icon.
PLAIN = PageLook()


def look_from(environ: Mapping[str, str]) -> PageLook:
    """The look ``PAGES_THEME``, ``PAGES_BRAND`` and ``PAGES_ICON``
    name. A theme or an icon that cannot be read stops the API, rather
    than serve the pages without it."""
    path = environ.get("PAGES_THEME", "")
    icon = environ.get("PAGES_ICON", "")
    return PageLook(
        theme=Path(path).read_text(encoding="utf-8") if path else "",
        brand=environ.get("PAGES_BRAND", "").strip(),
        icon=Path(icon).read_text(encoding="utf-8") if icon else "",
    )


def page(name: str, look: PageLook) -> str:
    """One of the pages, kept beside this module, with the brand put
    where its navigation marks and the icon named after the theme."""
    brand = ""
    if look.brand:
        brand = f'<span class="brand">{escape(look.brand)}</span>'
    text = files("bugflow.apps.api").joinpath(name).read_text()
    if look.icon:
        text = THEME_LINK.sub(
            lambda link: (
                f'{link[0]}\n<link rel="icon" type="image/svg+xml"'
                f' href="{link[1]}icon.svg">'
            ),
            text,
            count=1,
        )
    return text.replace(BRAND_MARK, brand)


def page_routes(
    app: FastAPI, caller: Callable[..., Caller], look: PageLook
) -> None:
    """Serve what every page loads: the stylesheet, the theme, the
    sign-in script and who a token names.

    Each set of routes that serves a page adds these, so an API built of
    some of the package's routes, as a tenant's may be, serves its pages
    whole. They are added once, by the first set that asks, dressed as
    that set's ``look`` says.
    """
    if any(getattr(one, "path", None) == "/pages.css" for one in app.routes):
        return
    sign_in_routes(app, caller)

    @app.get("/pages.css")
    def pages_style() -> Response:
        return Response(
            files("bugflow.apps.api").joinpath(STYLE).read_text(),
            media_type="text/css",
        )

    @app.get("/theme.css")
    def theme_style() -> Response:
        return Response(look.theme, media_type="text/css")

    @app.get("/icon.svg")
    def icon() -> Response:
        if not look.icon:
            return PlainTextResponse("Not found", status_code=404)
        return Response(look.icon, media_type="image/svg+xml")
