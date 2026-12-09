# -*- coding: utf-8 -*-
"""Thread-safe HTTP GET & pagination client built on Python stdlib urllib."""

import json
import urllib.error
import urllib.request
from typing import Any, List, Optional, Tuple

DEFAULT_PER_PAGE = 100


def _decode_body(data: Optional[bytes]) -> str:
    return (data or b"").decode("utf-8", errors="replace").strip()


class HttpClient:
    """Stateless, thread-safe HTTP client for PR platform REST APIs."""

    def __init__(self, user_agent: str = "backport-agent/2.0") -> None:
        self.user_agent = user_agent

    def get(
        self,
        url: str,
        *,
        token: Optional[str] = None,
        timeout: int = 15,
        use_private_token: bool = False,
    ) -> Tuple[int, str]:
        """Issue an HTTP GET request and return (status_code, response_body)."""
        headers = {
            "Accept": "application/json",
            "User-Agent": self.user_agent,
        }
        request_url = url
        if token:
            if use_private_token:
                headers["private-token"] = token
            else:
                sep = "&" if "?" in request_url else "?"
                request_url = f"{request_url}{sep}access_token={token}"

        try:
            req = urllib.request.Request(request_url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return (resp.status, _decode_body(resp.read()))
        except urllib.error.HTTPError as exc:
            return (exc.code, _decode_body(exc.read()))
        except urllib.error.URLError as exc:
            return (-1, f"url_error: {exc.reason}")
        except TimeoutError:
            return (-1, "timeout")
        except Exception as exc:
            return (-1, f"unknown_error: {exc}")

    def fetch_all_pages(
        self,
        base_url: str,
        *,
        token: Optional[str] = None,
        timeout: int = 15,
        use_private_token: bool = False,
        per_page: int = DEFAULT_PER_PAGE,
    ) -> Tuple[bool, List[Any], str]:
        """Paginate through a list endpoint until exhausted."""
        all_items: List[Any] = []
        page = 1
        while True:
            sep = "&" if "?" in base_url else "?"
            url = f"{base_url}{sep}per_page={per_page}&page={page}"
            status, body = self.get(
                url,
                token=token,
                timeout=timeout,
                use_private_token=use_private_token,
            )
            if status != 200:
                if page == 1:
                    return (
                        False,
                        [],
                        f"API failed: status={status}, body={body[:200]}",
                    )
                break
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                if page == 1:
                    return (False, [], f"JSON parse error: {body[:200]}")
                break
            if not isinstance(data, list):
                if page == 1:
                    return (
                        False,
                        [],
                        f"unexpected response type: {type(data).__name__}",
                    )
                break
            all_items.extend(data)
            if len(data) != per_page:
                break
            page += 1
        return (True, all_items, "")
