# -*- coding: utf-8 -*-
"""Unified exception hierarchy and semantic CLI exit codes."""

from typing import Any, Dict, Optional

EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_VALIDATION_ERROR = 2
EXIT_CONFLICT = 3


class BackportError(Exception):
    """Base exception for all backport_agent domain and runtime errors."""

    exit_code: int = EXIT_RUNTIME_ERROR

    def __init__(
        self,
        message: str,
        *,
        exit_code: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if exit_code is not None:
            self.exit_code = exit_code
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "error": self.message,
            "error_type": self.__class__.__name__,
            "exit_code": self.exit_code,
        }
        if self.details:
            payload["details"] = self.details
        return payload


class ValidationError(BackportError):
    """Invalid CLI arguments, configuration, or input format."""

    exit_code = EXIT_VALIDATION_ERROR


class GitError(BackportError):
    """Git command execution or repository state error."""

    exit_code = EXIT_RUNTIME_ERROR


class ConflictError(BackportError):
    """Non-interactive cherry-pick conflict pause."""

    exit_code = EXIT_CONFLICT


class NetworkError(BackportError):
    """HTTP or remote API communication failure."""

    exit_code = EXIT_RUNTIME_ERROR


class DependencyError(BackportError):
    """Missing optional runtime dependency (e.g., openpyxl, git-filter-repo)."""

    exit_code = EXIT_RUNTIME_ERROR
