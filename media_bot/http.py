"""Reuse one httpx client per request signature instead of a new TLS handshake.

Provider calls used to open a fresh ``httpx.AsyncClient`` for every attempt. The
clients below are cached per event loop and per connection signature (timeout,
redirect policy, default headers, cookies, transport), so repeated calls to the
same provider keep their HTTP connection alive.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx

_CLIENTS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, httpx.AsyncClient]] = weakref.WeakKeyDictionary()
_MAX_CLIENTS = 64


def _timeout_key(timeout: Any) -> tuple:
    if isinstance(timeout, httpx.Timeout):
        return ("timeout", timeout.connect, timeout.read, timeout.write, timeout.pool)
    try:
        return ("seconds", float(timeout))
    except (TypeError, ValueError):
        return ("repr", repr(timeout))


def _cookies_key(cookies: Any) -> tuple:
    if cookies is None:
        return ()
    try:
        return tuple(sorted((str(key), str(value)) for key, value in cookies.items()))
    except (AttributeError, TypeError):
        return (repr(cookies),)


def _transport_key(transport: Any) -> tuple:
    if transport is None:
        return ()
    pool = getattr(transport, "_pool", None)
    retries = getattr(pool, "_retries", getattr(transport, "_retries", None))
    proxy = getattr(pool, "_proxy_url", getattr(transport, "_proxy", None))
    return (type(transport).__name__, retries,
            getattr(transport, "_verify", None), str(proxy) if proxy is not None else None)


def _signature(*, timeout: Any, follow_redirects: bool, headers: Mapping[str, str] | None,
               cookies: Any, trust_env: bool, transport: Any, kwargs: dict[str, Any]) -> str:
    parts = (
        _timeout_key(timeout),
        bool(follow_redirects),
        tuple(sorted((str(key).lower(), str(value)) for key, value in (headers or {}).items())),
        _cookies_key(cookies),
        bool(trust_env),
        _transport_key(transport),
        tuple(sorted((str(key), repr(value)) for key, value in kwargs.items())),
    )
    return repr(parts)


def _bucket() -> dict[str, httpx.AsyncClient]:
    loop = asyncio.get_running_loop()
    clients = _CLIENTS.get(loop)
    if clients is None:
        clients = {}
        _CLIENTS[loop] = clients
    return clients


@asynccontextmanager
async def shared_client(*, timeout: Any = 5.0, follow_redirects: bool = False,
                        headers: Mapping[str, str] | None = None, cookies: Any = None,
                        trust_env: bool = True, transport: Any = None,
                        retries: int | None = None, isolated_cookies: bool = False,
                        **kwargs: Any) -> AsyncIterator[httpx.AsyncClient]:
    """Yield a cached client; the client is closed by :func:`close_shared_clients`.

    When ``isolated_cookies=True``, yields a short-lived client with its own
    cookie jar so concurrent CSRF/session form flows never clobber each other.
    """
    if isolated_cookies:
        actual_transport = transport
        if actual_transport is None and retries is not None:
            actual_transport = httpx.AsyncHTTPTransport(retries=int(retries))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=follow_redirects,
                                     headers=headers, cookies=cookies, trust_env=trust_env,
                                     transport=actual_transport, **kwargs) as fresh:
            yield fresh
        return
    if retries is not None and transport is None:
        kwargs_key = {**kwargs, "_retries": int(retries)}
    else:
        kwargs_key = kwargs
    key = _signature(timeout=timeout, follow_redirects=follow_redirects, headers=headers,
                     cookies=cookies, trust_env=trust_env, transport=transport, kwargs=kwargs_key)
    clients = _bucket()
    client = clients.get(key)
    if client is None or client.is_closed:
        if len(clients) >= _MAX_CLIENTS:
            oldest_key = next(iter(clients))
            oldest = clients.pop(oldest_key, None)
            if oldest is not None and not oldest.is_closed:
                try:
                    await oldest.aclose()
                except Exception:
                    pass
        actual_transport = transport
        if actual_transport is None and retries is not None:
            actual_transport = httpx.AsyncHTTPTransport(retries=int(retries))
        client = httpx.AsyncClient(timeout=timeout, follow_redirects=follow_redirects,
                                   headers=headers, cookies=cookies, trust_env=trust_env,
                                   transport=actual_transport, **kwargs)
        clients[key] = client
    yield client


async def close_shared_clients() -> None:
    """Close clients belonging to the running loop (safe to call more than once)."""
    try:
        clients = _CLIENTS.pop(asyncio.get_running_loop(), {})
    except RuntimeError:
        return
    for client in clients.values():
        try:
            await client.aclose()
        except Exception:
            pass
