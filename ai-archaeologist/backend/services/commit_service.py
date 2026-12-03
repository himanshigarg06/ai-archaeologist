"""Fetch and persist repository commit history."""

import logging

from backend.models import db
from backend.models.commit import Commit
from backend.services.github_service import GitHubService

logger = logging.getLogger(__name__)


class CommitService:
    """Collect GitHub commits and save them without creating duplicates."""

    MAX_DETAIL_REQUESTS = 20

    def __init__(self, github_service=None):
        self.github = github_service or GitHubService()

    def collect_commits(self, repository):
        """Save commit summaries and selectively enrich commit statistics."""

        result = self.github.get_commits(
            repository.owner,
            repository.name,
        )

        if not result.get("success"):
            return {
                "success": False,
                "error": result.get("error", "Could not fetch commits."),
            }

        # Handle the response structure returned by GitHubService.
        payload = result.get("data", [])
        warning = None

        if isinstance(payload, dict):
            commits = payload.get("data", [])
            warning = payload.get("warning")
        elif isinstance(payload, list):
            commits = payload
        else:
            commits = []

        if not isinstance(commits, list):
            return {
                "success": False,
                "error": "GitHub returned an invalid commit list.",
            }

        saved = 0
        updated = 0
        details_enriched = 0
        skipped = 0

        try:
            for item in commits:
                if not isinstance(item, dict):
                    skipped += 1
                    continue

                sha = item.get("sha")
                if not sha:
                    skipped += 1
                    continue

                existing = Commit.query.filter_by(
                    repository_id=repository.id,
                    sha=sha,
                ).first()

                commit_data = item.get("commit") or {}
                author_data = commit_data.get("author") or {}
                committer_data = commit_data.get("committer") or {}
                github_author = item.get("author") or {}

                if existing is None:
                    commit_record = Commit(
                        repository_id=repository.id,
                        sha=sha,
                    )
                    db.session.add(commit_record)
                    saved += 1
                else:
                    commit_record = existing
                    updated += 1

                # GitHub account details and Git commit author details
                # are different, so store them in their appropriate fields.
                commit_record.message = commit_data.get("message")
                commit_record.author_username = github_author.get("login")
                commit_record.author_name = (
                    author_data.get("name")
                    or committer_data.get("name")
                )
                commit_record.author_email = (
                    author_data.get("email")
                    or committer_data.get("email")
                )
                commit_record.committed_at = (
                    author_data.get("date")
                    or committer_data.get("date")
                )

                # Detailed requests are limited to avoid excessive API calls.
                needs_details = (
                    commit_record.additions is None
                    and commit_record.deletions is None
                    and commit_record.total_changes is None
                    and commit_record.files_changed is None
                )

                if (
                    needs_details
                    and details_enriched < self.MAX_DETAIL_REQUESTS
                ):
                    detail_result = self.github.get_commit_detail(
                        repository.owner,
                        repository.name,
                        sha,
                    )

                    if detail_result.get("success"):
                        detail = detail_result.get("data", {})
                        stats = detail.get("stats") or {}
                        files = detail.get("files") or []

                        commit_record.additions = stats.get("additions")
                        commit_record.deletions = stats.get("deletions")
                        commit_record.total_changes = stats.get("total")
                        commit_record.files_changed = len(files)
                        details_enriched += 1
                    else:
                        logger.warning(
                            "Could not enrich commit %s: %s",
                            sha[:8],
                            detail_result.get("error", "Unknown error"),
                        )

            db.session.commit()

        except Exception:
            db.session.rollback()
            logger.exception(
                "Failed to save commits for %s/%s",
                repository.owner,
                repository.name,
            )
            return {
                "success": False,
                "error": "Could not save commit history.",
            }

        return {
            "success": True,
            "data": {
                "fetched": len(commits),
                "newly_saved": saved,
                "already_existing": updated,
                "details_enriched": details_enriched,
                "skipped": skipped,
                "warning": warning,
            },
        }

    def enrich_missing_stats(self, repository, batch_size=20):
        """Fetch detailed statistics for commits that are missing them."""
        missing_commits = (
            Commit.query
            .filter_by(repository_id=repository.id)
            .filter(
                db.or_(
                    Commit.additions.is_(None),
                    Commit.deletions.is_(None),
                    Commit.total_changes.is_(None),
                    Commit.files_changed.is_(None),
                )
            )
            .order_by(Commit.committed_at.desc())
            .limit(batch_size)
            .all()
        )

        enriched = 0
        failed = 0

        for commit in missing_commits:
            result = self.github.get_commit_detail(
                repository.owner,
                repository.name,
                commit.sha,
            )

            if not result.get("success"):
                failed += 1
                logger.warning(
                    "Could not enrich commit %s: %s",
                    commit.sha[:8],
                    result.get("error", "Unknown error"),
                )
                continue

            detail = result.get("data", {})
            stats = detail.get("stats") or {}
            files = detail.get("files") or []

            if not all(key in stats for key in ("additions", "deletions", "total")):
                failed += 1
                logger.warning(
                    "Commit statistics unavailable for %s",
                    commit.sha[:8],
                )
                continue

            commit.additions = stats["additions"]
            commit.deletions = stats["deletions"]
            commit.total_changes = stats["total"]
            commit.files_changed = len(files)
            enriched += 1

        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception("Failed to save enriched commit statistics")
            return {
                "success": False,
                "error": "Could not save enriched commit statistics.",
            }

        return {
            "success": True,
            "data": {
                "attempted": len(missing_commits),
                "enriched": enriched,
                "failed": failed,
                "remaining_estimate": max(
                    0,
                    Commit.query.filter_by(
                        repository_id=repository.id
                    ).filter(
                        db.or_(
                            Commit.additions.is_(None),
                            Commit.deletions.is_(None),
                            Commit.total_changes.is_(None),
                            Commit.files_changed.is_(None),
                        )
                    ).count(),
                ),
            },
        }

    @staticmethod
    def collect_contributors(repo_id, repo_name, owner):
        """
        Collect contributors for a repository and save them to the database.
        """
        github_service = GitHubService()
        contributors = github_service.get_contributors(owner, repo_name)

        for contributor_data in contributors:
            username = contributor_data.get("login")
            if not username:
                # Handle anonymous contributors
                unique_id = contributor_data.get("id")
                if not unique_id:
                    logger.warning("Skipping contributor with no username or ID")
                    continue
                username = f"anonymous-{unique_id}"

            # Check if contributor already exists
            contributor = Contributor.query.filter_by(username=username).first()
            if not contributor:
                contributor = Contributor(
                    username=username,
                    email=contributor_data.get("email"),
                    name=contributor_data.get("name"),
                    avatar_url=contributor_data.get("avatar_url"),
                )
                db.session.add(contributor)

            # Associate contributor with repository
            repo = Repository.query.get(repo_id)
            if repo and contributor not in repo.contributors:
                repo.contributors.append(contributor)

            # Update contribution stats
            contribution_count = contributor_data.get("contributions", 0)
            repo_contribution = next(
                (rc for rc in repo.contributions if rc.contributor_id == contributor.id),
                None,
            )
            if repo_contribution:
                repo_contribution.contribution_count = contribution_count
            else:
                repo.contributions.append(
                    Repository.Contribution(
                        contributor_id=contributor.id,
                        contribution_count=contribution_count,
                    )
                )

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            logger.exception("Failed to save contributors")

    @staticmethod
    def migrate_schema():
        """
        Perform a safe schema migration to add new columns to the Contributor model.
        """
        with db.engine.connect() as connection:
            if not connection.dialect.has_table(connection, "contributor"):
                logger.error("Contributor table does not exist")
                return

            # Check and add missing columns
            for column in ["email", "name", "avatar_url", "bio"]:
                if not connection.dialect.has_column(connection, "contributor", column):
                    connection.execute(
                        f"ALTER TABLE contributor ADD COLUMN {column} TEXT"
                    )

