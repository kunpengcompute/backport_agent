# -*- coding: utf-8 -*-
"""Application runtime context with lazy Facade initialization."""

from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from backport_agent.services.facade import BackportFacade


class AppContext:
    """Holds shared CLI runtime flags and lazily constructs BackportFacade."""

    def __init__(
        self,
        *,
        output_format: str = "text",
        verbose: bool = False,
        facade: Optional["BackportFacade"] = None,
    ) -> None:
        self.output_format = output_format
        self.verbose = verbose
        self._facade = facade

    @property
    def facade(self) -> "BackportFacade":
        if self._facade is None:
            from backport_agent.services.facade import BackportFacade

            self._facade = BackportFacade()
        return self._facade
