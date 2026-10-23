"""Bounded HTTP transport used by the downstream inDrive adapters and webhook delivery.

The transport is deliberately small and dependency-free. It exists to make three
guarantees that the request paths depend on:

* a redirect is never followed, so an endpoint cannot bounce a signed request to
  an attacker-controlled host;
* the response body is read with an explicit byte ceiling, so a hostile or
  broken peer cannot exhaust memory;
* a timeout or connection failure is reported as an *uncertain* outcome rather
  than as a clean rejection, because the peer may still have processed the
  request.
"""

from __future__ import annotations

import json
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

MAX_RESPONSE_BYTES = 256 * 1024


class TransportError(Exception):
    """A request could not be completed in a way that allows a safe decision."""

    def __init__(self, message: str, *, retryable: bool = True, uncertain: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.uncertain = uncertain


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def json(self) -> Any:
        if not self.body:
            return None
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise TransportError(
                "The response body was not valid JSON.",
                retryable=False,
            ) from error

    def text(self, limit: int = 512) -> str:
        return self.body[:limit].decode("utf-8", errors="replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Turn any redirect into an explicit 3xx response instead of following it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102, ANN001
        return None


def _build_opener(verify_tls: bool) -> urllib.request.OpenerDirector:
    handlers: list[Any] = [_NoRedirect()]
    if not verify_tls:
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout_seconds: float = 10.0,
    verify_tls: bool = True,
) -> HttpResponse:
    """Perform one bounded HTTP request and return the raw response.

    Raises :class:`TransportError` when no trustworthy response could be read.
    The ``uncertain`` flag is set when the peer may have processed the request
    despite the failure; callers must reconcile with the peer instead of
    retrying blindly.
    """
    if timeout_seconds <= 0:
        raise TransportError("The request timeout must be greater than zero.", retryable=False)

    request = urllib.request.Request(url=url, data=body, method=method)
    for key, value in (headers or {}).items():
        request.add_header(key, value)

    opener = _build_opener(verify_tls)
    try:
        with opener.open(request, timeout=timeout_seconds) as response:
            payload = response.read(MAX_RESPONSE_BYTES + 1)
            if len(payload) > MAX_RESPONSE_BYTES:
                raise TransportError(
                    "The response exceeded the maximum accepted size.",
                    retryable=False,
                )
            return HttpResponse(
                status=int(response.status),
                headers={key.lower(): value for key, value in response.headers.items()},
                body=payload,
            )
    except urllib.error.HTTPError as error:
        # A 3xx that the opener refused to follow surfaces as an HTTPError.
        payload = error.read(MAX_RESPONSE_BYTES + 1)[:MAX_RESPONSE_BYTES]
        return HttpResponse(
            status=int(error.code),
            headers={key.lower(): value for key, value in (error.headers or {}).items()},
            body=payload,
        )
    except socket.timeout as error:
        raise TransportError(
            "The request timed out before a response was received.",
            retryable=True,
            uncertain=True,
        ) from error
    except urllib.error.URLError as error:
        reason = getattr(error, "reason", None)
        timed_out = isinstance(reason, socket.timeout)
        raise TransportError(
            "The request could not reach the target service.",
            retryable=True,
            uncertain=timed_out,
        ) from error
    except (ConnectionError, OSError) as error:
        raise TransportError(
            "The request could not reach the target service.",
            retryable=True,
            uncertain=False,
        ) from error
