"""What the product is, and what it is not.

The product is presented in inDrive's visual language, so it has to say, on
every surface a person or a client can reach, that it is a personal concept
and not an inDrive service. The wording lives here once; the pages, the API
headers, and the API description all carry the same statement, and the test
suite checks that none of them drops it.
"""

from __future__ import annotations

PRODUCT_NAME = "inDrive Open API Nigeria"

#: The short form, for a response header and a page banner.
CONCEPT_NOTICE = (
    "Personal concept project. Not an inDrive product, and not affiliated "
    "with or endorsed by inDrive."
)

#: The long form, for the API description and the documentation.
CONCEPT_STATEMENT = (
    "This is a personal project by an independent developer. It shows how "
    "inDrive could offer a public API to developers in Nigeria. It is not an "
    "inDrive product, it is not affiliated with or endorsed by inDrive, and no "
    "inDrive system is connected to it: every ride, driver, courier, and price "
    "is produced by a local simulation. The inDrive name and logo are "
    "trademarks of their owner and are used here only to illustrate the "
    "concept."
)

#: The response header that carries the short form on every response.
CONCEPT_HEADER = "X-Concept-Notice"
