"""Fetch and persist repository issues (excluding pull requests)."""

import json
import logging

from backend.models import db
from backend.models.issue import Issue
from backend.services.github_service import GitHubService

logger = logging.getLogger(__name__)


class IssueService:
    """Collect GitHub issues (open and closed) and persist them without duplicates."""

    def __init__(self, github_service=None):
        self.github = github_service or GitHubService()

    @staticmethod
    def _clean_text(value) -> str:
        """Return a stripped string, or an empty string for non-string values."""
        if not isinstance(value, str):
            return ""
        return value.strip()

    @staticmethod
    def _optional_int(value):
        """Parse an integer safely, returning None for missing or invalid values."""
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, str) and not value.strip():
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _non_negative_int(value, default: int = 0) -> int:
        """Parse a non-negative integer count, falling back to default."""
        parsed = IssueService._optional_int(value)
        if parsed is None or parsed < 0:
            return default
        return parsed

    @staticmethod
    def _extract_labels(raw_labels) -> list[str]:
        """Extract label names from GitHub's labels list."""
        if not isinstance(raw_labels, list):
            return []

        labels = []
        for label in raw_labels:
            if isinstance(label, dict):
                name = IssueService._clean_text(label.get("name"))
            elif isinstance(label, str):
                name = IssueService._clean_text(label)
            else:
                name = ""
            if name:
                labels.append(name)
        return labels

    @staticmethod
    def _extract_author(item: dict) -> str | None:
        """Extract the issue author's GitHub login if present."""
        user = item.get("user")
        if not isinstance(user, dict):
            return None
        login = IssueService._clean_text(user.get("login"))
        return login[:255] if login else None

    def collect_issues(self, repository):
        """
        Fetch open and closed issues for a repository and upsert them into SQLite.

        Pull requests returned by GitHub's /issues endpoint (identified by the
        presence of a non-null ``pull_request`` key) are excluded.
        """
        try:
            result = self.github.get_issues(
                repository.owner,
                repository.name,
            )
        except Exception:
            logger.exception(
                "GitHub issue request failed for %s/%s",
                repository.owner,
                repository.name,
            )
            return {
                "success": False,
                "error": "Could not fetch issues.",
            }

        if not isinstance(result, dict) or not result.get("success"):
            error = result.get("error") if isinstance(result, dict) else None
            return {
                "success": False,
                "error": error or "Could not fetch issues.",
            }

        payload = result.get("data", [])
        warning = result.get("warning")

        if isinstance(payload, dict):
            items = payload.get("data", [])
            warning = payload.get("warning", warning)
        elif isinstance(payload, list):
            items = payload
        else:
            return {
                "success": False,
                "error": "GitHub returned an invalid issue list.",
            }

        if not isinstance(items, list):
            return {
                "success": False,
                "error": "GitHub returned an invalid issue list.",
            }

        saved = 0
        updated = 0
        pr_excluded = 0
        skipped = 0
        pending = {}

        try:
            for item in items:
                if not isinstance(item, dict):
                    skipped += 1
                    continue

                # GitHub's /issues endpoint includes pull requests; exclude them.
                if "pull_request" in item and item["pull_request"] is not None:
                    pr_excluded += 1
                    continue

                issue_number = self._optional_int(item.get("number"))
                if issue_number is None or issue_number <= 0:
                    logger.warning("Skipping issue with missing/invalid number: %s", item)
                    skipped += 1
                    continue

                key = (repository.id, issue_number)
                existing = pending.get(key)
                if existing is None:
                    existing = Issue.query.filter_by(
                        repository_id=repository.id,
                        issue_number=issue_number,
                    ).first()

                if existing is None:
                    issue = Issue(
                        repository_id=repository.id,
                        issue_number=issue_number,
                    )
                    db.session.add(issue)
                    saved += 1
                else:
                    issue = existing
                    updated += 1

                pending[key] = issue

                title = item.get("title")
                body = item.get("body")
                state = self._clean_text(item.get("state"))
                url = self._clean_text(item.get("html_url"))
                created_at = self._clean_text(item.get("created_at"))
                updated_at = self._clean_text(item.get("updated_at"))
                closed_at = self._clean_text(item.get("closed_at"))
                labels = self._extract_labels(item.get("labels"))

                issue.github_id = self._optional_int(item.get("id"))
                issue.title = title if isinstance(title, str) else None
                issue.body = body if isinstance(body, str) else None
                issue.state = state[:30] if state else None
                issue.author_username = self._extract_author(item)
                issue.labels_json = json.dumps(labels)
                issue.url = url[:512] if url else None
                issue.created_at = created_at[:50] if created_at else None
                issue.updated_at = updated_at[:50] if updated_at else None
                issue.closed_at = closed_at[:50] if closed_at else None
                issue.comments = self._non_negative_int(item.get("comments"), default=0)

            db.session.commit()

        except Exception:
            db.session.rollback()
            logger.exception(
                "Failed to save issues for %s/%s",
                repository.owner,
                repository.name,
            )
            return {
                "success": False,
                "error": "Could not save issue data.",
            }

        logger.info(
            "Issues for %s/%s: %d fetched, %d new, %d updated, %d PRs excluded, %d skipped",
            repository.owner,
            repository.name,
            len(items),
            saved,
            updated,
            pr_excluded,
            skipped,
        )

        return {
            "success": True,
            "data": {
                "fetched": len(items),
                "newly_saved": saved,
                "updated": updated,
                "pull_requests_excluded": pr_excluded,
                "skipped": skipped,
                "warning": warning,
            },
        }
