"""
services/contributor_service.py — Contributor Data Collection
==============================================================
Purpose:
    Fetches the list of contributors for a repository from the GitHub
    REST API and persists them in the 'contributors' table.

    This service handles:
        - Paginated API responses (via GitHubService)
        - Anonymous contributors (those without a GitHub account)
        - Bots (Dependabot, github-actions[bot], etc.)
        - Duplicate prevention using (repository_id, username) constraint
        - Graceful updates on re-analysis (contributions count may change)

Design:
    Follows the same pattern as CommitService:
        1. Accepts a Repository ORM object (already saved to the database)
        2. Calls GitHubService.get_contributors() to fetch paginated data
        3. Loops through each contributor item
        4. Upserts (insert or update) each contributor record
        5. Commits all changes in a single transaction
        6. Returns a structured result dictionary

Student note — why upsert instead of insert-only?
    When you re-analyze a repository, the same contributors will appear
    again.  But their contributions count may have changed (they made
    more commits since last time).  So we UPDATE existing records rather
    than skipping them entirely.  The unique constraint on
    (repository_id, username) prevents true duplicates.

Student note — anonymous contributors:
    With anon=true, GitHub includes people who have no GitHub account.
    Those objects have no "login".  They usually include "name" and
    "email" from Git config, and they have no numeric "id".

    The contributors table requires a non-empty username, and
    (repository_id, username) is unique.  An empty string would either
    collide with every other unidentified entry or violate that
    constraint, so it is never used.

    Identity, in order:
        1. GitHub login, when it is a non-blank string
        2. Email, which separates two people who share a display name
        3. Name, when no email was returned (for example "John Doe")
        4. Numeric GitHub id, when one is present
    If none of those exist, the entry is skipped.  The same identity
    seen again — in one response or on a later analysis — updates the
    existing row instead of inserting a duplicate.
"""

import logging

from backend.models import db
from backend.models.contributor import Contributor
from backend.services.github_service import GitHubService

logger = logging.getLogger(__name__)


class ContributorService:
    """Collect GitHub contributors and save them without creating duplicates."""

    def __init__(self, github_service=None):
        """
        Initialise with an optional GitHubService instance.

        If none is provided, a new one is created.  In tests we pass
        a mocked instance so no real HTTP calls are made.
        """
        self.github = github_service or GitHubService()

    # -------------------------------------------------------------------
    # Internal helper: build a stable username for any contributor type
    # -------------------------------------------------------------------

    @staticmethod
    def _clean_text(value) -> str:
        """Return a stripped string, or an empty string for non-text values."""
        if not isinstance(value, str):
            return ""
        return value.strip()

    @staticmethod
    def _optional_int(value):
        """Return an int, or None when the API omitted or mangled the value."""
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, str) and not value.strip():
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _contributions(value) -> int:
        """Contribution totals are required; missing values become zero."""
        parsed = ContributorService._optional_int(value)
        if parsed is None or parsed < 0:
            return 0
        return parsed

    @staticmethod
    def _resolve_username(item: dict) -> str | None:
        """
        Determine a stable username without ever returning an empty string.

        Anonymous GitHub entries omit "login".  Email is preferred over
        display name so two people named "Pat" stay on separate rows.
        A name-only entry keeps that name (for example "John Doe").
        """
        login = ContributorService._clean_text(item.get("login"))
        if login:
            return login[:255]

        email = ContributorService._clean_text(item.get("email"))
        if email:
            return email[:255]

        name = ContributorService._clean_text(item.get("name"))
        if name:
            return name[:255]

        github_id = ContributorService._optional_int(item.get("id"))
        if github_id is not None and github_id > 0:
            return f"anonymous-{github_id}"

        return None

    @staticmethod
    def _contributor_type(item: dict, used_login: bool) -> str | None:
        """Keep GitHub's type when present; otherwise infer a safe label."""
        raw_type = ContributorService._clean_text(item.get("type"))
        if raw_type:
            return raw_type[:50]
        if used_login:
            return "User"
        return "Anonymous"

    def collect_contributors(self, repository):
        """
        Fetch contributors from GitHub and persist them to the database.

        Args:
            repository: A Repository ORM object (must already be saved
                        with a valid id, owner, and name).

        Returns:
            dict — always contains a "success" key:
                On success:
                    {
                        "success": True,
                        "data": {
                            "fetched": 42,
                            "newly_saved": 30,
                            "updated": 10,
                            "skipped": 2,
                            "warning": None
                        }
                    }
                On failure:
                    {
                        "success": False,
                        "error": "Human-readable error message"
                    }
        """
        # -----------------------------------------------------------------
        # Step 1: Fetch contributors from GitHub API
        # -----------------------------------------------------------------
        try:
            result = self.github.get_contributors(
                repository.owner,
                repository.name,
            )
        except Exception:
            logger.exception(
                "GitHub contributor request failed for %s/%s",
                repository.owner,
                repository.name,
            )
            return {
                "success": False,
                "error": "Could not fetch contributors.",
            }

        if not isinstance(result, dict) or not result.get("success"):
            error = result.get("error") if isinstance(result, dict) else None
            return {
                "success": False,
                "error": error or "Could not fetch contributors.",
            }

        # -----------------------------------------------------------------
        # Step 2: Unpack the response
        # -----------------------------------------------------------------
        # GitHubService.get_contributors() returns:
        #   make_success({"data": items, "warning": error})
        # and make_success merges that dict, so the real shape is:
        #   {"success": True, "data": [contributor, ...], "warning": ...}
        # "data" is the already-paginated list, not another wrapper.
        payload = result.get("data", [])
        warning = result.get("warning")

        if isinstance(payload, dict):
            contributors = payload.get("data", [])
            warning = payload.get("warning", warning)
        elif isinstance(payload, list):
            contributors = payload
        else:
            return {
                "success": False,
                "error": "GitHub returned an invalid contributor list.",
            }

        if not isinstance(contributors, list):
            return {
                "success": False,
                "error": "GitHub returned an invalid contributor list.",
            }

        # -----------------------------------------------------------------
        # Step 3: Process each contributor
        # -----------------------------------------------------------------
        saved = 0
        updated = 0
        skipped = 0
        # Rows touched in this call, including ones not flushed yet.
        # This keeps a repeated anonymous entry from inserting twice.
        pending = {}

        try:
            for item in contributors:
                if not isinstance(item, dict):
                    skipped += 1
                    continue

                # -------------------------------------------------------
                # Resolve the username
                # -------------------------------------------------------
                username = self._resolve_username(item)

                if not username:
                    logger.warning(
                        "Skipping contributor with no identifiable "
                        "login, name, email, or id: %s",
                        item,
                    )
                    skipped += 1
                    continue

                used_login = bool(self._clean_text(item.get("login")))
                contributor_type = self._contributor_type(item, used_login)

                # -------------------------------------------------------
                # Check for existing record (upsert logic)
                # -------------------------------------------------------
                key = (repository.id, username)
                existing = pending.get(key)
                if existing is None:
                    existing = Contributor.query.filter_by(
                        repository_id=repository.id,
                        username=username,
                    ).first()

                if existing is None:
                    contributor = Contributor(
                        repository_id=repository.id,
                        username=username,
                    )
                    db.session.add(contributor)
                    saved += 1
                else:
                    contributor = existing
                    updated += 1

                pending[key] = contributor

                # -------------------------------------------------------
                # Populate / update fields
                # -------------------------------------------------------
                # Optional profile fields are null for anonymous entries.
                # Counts stay on this repository row only.
                contributor.github_id = self._optional_int(item.get("id"))
                contributor.avatar_url = self._clean_text(item.get("avatar_url")) or None
                contributor.profile_url = self._clean_text(item.get("html_url")) or None
                contributor.contributions = self._contributions(item.get("contributions"))
                contributor.contributor_type = contributor_type

            # Commit all changes in a single transaction
            db.session.commit()

        except Exception:
            db.session.rollback()
            logger.exception(
                "Failed to save contributors for %s/%s",
                repository.owner,
                repository.name,
            )
            return {
                "success": False,
                "error": "Could not save contributor data.",
            }

        logger.info(
            "Contributors for %s/%s: %d fetched, %d new, %d updated, %d skipped",
            repository.owner,
            repository.name,
            len(contributors),
            saved,
            updated,
            skipped,
        )

        return {
            "success": True,
            "data": {
                "fetched": len(contributors),
                "newly_saved": saved,
                "updated": updated,
                "skipped": skipped,
                "warning": warning,
            },
        }
