from __future__ import annotations

import httpx2


class PooledClient:
    """Base for HTTP clients that own a long-lived `httpx2.AsyncClient` pool.

    Subclasses set `self._client = None` via __init__ and call `start()`/`close()`
    from the app lifespan. Headers are provided by `_headers()`.
    """

    _client: httpx2.AsyncClient | None = None

    async def start(self, timeout: float = 30) -> None:
        self._client = httpx2.AsyncClient(timeout=timeout, headers=self._headers())

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _headers(self) -> dict[str, str]:
        raise NotImplementedError

    def _client_or_raise(self) -> httpx2.AsyncClient:
        if self._client is None:
            raise RuntimeError(f"{type(self).__name__}.start() must be called before use")
        return self._client
