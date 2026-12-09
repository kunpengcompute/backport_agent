# -*- coding: utf-8 -*-
"""Unified BackportFacade with lazy per-domain service instantiation."""

from typing import Optional

from backport_agent.infra.git_client import GitClient
from backport_agent.infra.http_client import HttpClient


class BackportFacade:
    """Single entry point to all domain services with lazy initialization."""

    def __init__(
        self,
        *,
        git: Optional[GitClient] = None,
        http: Optional[HttpClient] = None,
    ) -> None:
        self._git = git
        self._http = http
        self._patch = None
        self._message_rewriter = None
        self._pr = None
        self._file_check = None
        self._excel = None
        self._spec = None
        self._branch = None

    @property
    def git(self) -> GitClient:
        if self._git is None:
            self._git = GitClient()
        return self._git

    @property
    def http(self) -> HttpClient:
        if self._http is None:
            self._http = HttpClient()
        return self._http

    @property
    def patch(self):
        if self._patch is None:
            from backport_agent.services.patch.service import PatchService

            self._patch = PatchService(git=self.git)
        return self._patch

    @property
    def message_rewriter(self):
        if self._message_rewriter is None:
            from backport_agent.services.patch.message_rewriter import (
                MessageRewriteService,
            )

            self._message_rewriter = MessageRewriteService(git=self.git)
        return self._message_rewriter

    @property
    def pr(self):
        if self._pr is None:
            from backport_agent.services.pr.service import PRService

            self._pr = PRService(http=self.http)
        return self._pr

    @property
    def file_check(self):
        if self._file_check is None:
            from backport_agent.services.file_check.service import FileCheckService

            self._file_check = FileCheckService()
        return self._file_check

    @property
    def excel(self):
        if self._excel is None:
            from backport_agent.services.excel.service import ExcelService

            self._excel = ExcelService()
        return self._excel

    @property
    def spec(self):
        if self._spec is None:
            from backport_agent.services.spec.service import SpecDepsService

            self._spec = SpecDepsService()
        return self._spec

    @property
    def branch(self):
        if self._branch is None:
            from backport_agent.services.branch.service import BranchService

            self._branch = BranchService(git=self.git)
        return self._branch
