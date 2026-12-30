"""Follow an LDES stream: ``python -m kgg_core.ldes_client http://127.0.0.1:8000/ldes``.

Builds the graph only from the stream, then prints every new change until it is
stopped with Ctrl+C. The number of triples is printed next to the number from
``GET /triples`` of the same server, so both can be compared.
"""

import argparse
import json
import sys
import time
from collections.abc import Iterator
from http.client import HTTPException
from itertools import islice
from urllib.error import HTTPError
from urllib.parse import urljoin
from urllib.request import HTTPRedirectHandler, build_opener

from kgg_core.ldes_reader import LdesReader
from kgg_core.model import Changeset

SECONDS_BETWEEN_REQUESTS = 1
MAX_LINES = 10


class _NoRedirect(HTTPRedirectHandler):
    # A redirect could lead past the address check in open_stream, so it becomes an error.
    def redirect_request(self, *args):
        return None


_open = build_opener(_NoRedirect).open


def open_stream(stream: str) -> LdesReader:
    """Return a reader for the stream at the address *stream*; nothing is loaded yet."""

    def fetch(page: str) -> bytes:
        # The address of the next page comes from the server, so check it.
        if not page.startswith(f"{stream}?"):
            raise ValueError(f"the stream links to another address: {page}")
        return _load(page)

    return LdesReader(fetch, f"{stream}?page=1")


def new_lines(reader: LdesReader, stream: str, *, first: bool = False) -> Iterator[str]:
    """Load what is new and describe it. With *first*, do not list the old changes."""
    changesets = reader.update()
    if first:
        yield f"read {reader.position} changes"
    else:
        for changeset in changesets:
            yield from _describe(changeset)
    if first or changesets:
        in_api = len(json.loads(_load(urljoin(stream, "triples"))))
        yield f"{len(reader.store)} triples from the stream, {in_api} from GET /triples"


def _load(address: str) -> bytes:
    with _open(address, timeout=30) as response:
        return response.read()


def _describe(changeset: Changeset) -> Iterator[str]:
    added, removed = changeset.added, changeset.removed
    yield (
        f"{changeset.timestamp.astimezone():%H:%M:%S} {changeset.author}: "
        f"{len(added)} added, {len(removed)} removed"
    )
    lines = [f"  - {t.n3()}" for t in removed] + [f"  + {t.n3()}" for t in added]
    lines = [line.replace("\n", "\\n") for line in lines]
    yield from islice(lines, MAX_LINES)
    if len(lines) > MAX_LINES:
        yield f"  ... and {len(lines) - MAX_LINES} more"


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m kgg_core.ldes_client",
        description="Build the graph from an LDES stream and print every new change.",
    )
    parser.add_argument("stream", help="address of the stream, e.g. http://127.0.0.1:8000/ldes")
    stream = parser.parse_args().stream.partition("?")[0]
    # Output to a file may use an encoding without some characters of the data.
    sys.stdout.reconfigure(errors="backslashreplace")

    reader = open_stream(stream)
    first, problem = True, None
    while True:
        try:
            for line in new_lines(reader, stream, first=first):
                print(line, flush=True)
            first, problem = False, None
        except (OSError, HTTPException) as error:  # e.g. the server restarts
            if isinstance(error, HTTPError) and error.code < 500:  # e.g. a wrong address
                sys.exit(f"cannot follow the stream: {error}")
            if str(error) != problem:
                problem = str(error)
                print(f"cannot load the stream, trying again: {problem}", flush=True)
        except (ValueError, SyntaxError) as error:  # trying again does not help
            sys.exit(f"cannot follow the stream: {error}")
        time.sleep(SECONDS_BETWEEN_REQUESTS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
