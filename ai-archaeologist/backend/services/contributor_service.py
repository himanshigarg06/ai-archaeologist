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
    Some commits are made by people who didn't link their email to a
    GitHub account.  The API returns these with type="Anonymous" and
    no "login" field — only "name" and "email" from the Git config.

    Problem: Two anonymous contributors could share the same name
    (e.g. two people both using "John" in their Git config).  Using
    just the name as the username would merge them into one record.

    Solution: We build a composite identifier for anonymous contributors:
        "anon:<email>"  if an email is available (emails are unique)
        "anon:<name>"   if only a name is available (best effort)
    This keeps them distinguishable while avoiding collisions with
    normal GitHub usernames (which cannot start with "anon:").

    If neither name nor email is available, we skip that entry.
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
    def _resolve_username(item: dict) -> str | None:
        """
        Determine a unique, stable username for a contributor item.

        Regular contributors (type="User" or "Bot") have a "login" field.
        Anonymous contributors (type="Anonymous") only have "name" and
        "email" fields from their Git config.

        Returns:
            A non-empty string to use as the username, or None if the
            contributor cannot be identified.
        """
        # Regular contributors — use their GitHub login
        login = item.get("login")
        if login:
            return login

        # Anonymous contributors — build a composite identifier
        email = item.get("email", "")
        name = item.get("name", "")

        if email:
            return f"anon:{email}"
        if name:
            return f"anon:{name}"

        # No identifying information at all
        return None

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
        result = self.github.get_contributors(
            repository.owner,
            repository.name,
        )

        if not result.get("success"):
            return {
                "success": False,
                "error": result.get("error", "Could not fetch contributors."),
            }

        # -----------------------------------------------------------------
        # Step 2: Unpack the response
        # -----------------------------------------------------------------
        # GitHubService.get_contributors() uses make_success():
        #   make_success({"data": items, "warning": error})
        # which produces:
        #   {"success": True, "data": [...], "warning": "..." or None}
        #
        # The "data" key holds the raw list of contributor dicts directly.
        # However, we also handle the case where "data" is wrapped in
        # another dict (defensive programming for future changes).
        payload = result.get("data", [])
        warning = result.get("warning")

        if isinstance(payload, dict):
            contributors = payload.get("data", [])
            warning = payload.get("warning", warning)
        elif isinstance(payload, list):
            contributors = payload
        else:
            contributors = []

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
                        "login, name, or email: %s",
                        item,
                    )
                    skipped += 1
                    continue

                contributor_type = item.get("type", "User")

                # -------------------------------------------------------
                # Check for existing record (upsert logic)
                # -------------------------------------------------------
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

                # -------------------------------------------------------
                # Populate / update fields
                # -------------------------------------------------------
                # For regular users these come from the API response.
                # For anonymous contributors these will be None.
                contributor.github_id = item.get("id")
                contributor.avatar_url = item.get("avatar_url")
                contributor.profile_url = item.get("html_url")
                contributor.contributions = item.get("contributions", 0)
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
