"""
tests/test_contributor_service.py — Tests for ContributorService
==================================================================
Purpose:
    Comprehensive tests for contributor collection, database persistence,
    duplicate prevention, and the GET /contributors API endpoint.

    All GitHub API calls are mocked — these tests run without network.

How to run:
    pytest tests/test_contributor_service.py -v
"""

import sqlite3
import sys
import os
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.app import create_app
from backend.config import Config
from backend.models import db
from backend.models.repository import Repository
from backend.models.contributor import Contributor
from backend.services.contributor_service import ContributorService
from backend.services.repository_service import RepositoryService
from backend.utils.db_migrations import run_migrations
from backend.utils.github_helpers import make_success


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def app(tmp_path, monkeypatch):
    """Create a Flask app bound to a temporary SQLite file.

    Config.DATABASE_URL is captured when the config module is imported, so
    setting the environment variable alone is too late.  Patch the class
    attribute before create_app() reads it.
    """
    db_path = tmp_path / "test.db"
    url = "sqlite:///" + str(db_path)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(Config, "DATABASE_URL", url)

    app = create_app()
    app.config["TESTING"] = True

    with app.app_context():
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    """Flask test client for making HTTP requests."""
    return app.test_client()


@pytest.fixture
def sample_repository(app):
    """Create and return a sample repository in the database."""
    with app.app_context():
        repo = Repository(
            owner="testowner",
            name="testrepo",
            full_name="testowner/testrepo",
        )
        db.session.add(repo)
        db.session.commit()
        # Refresh to ensure id is loaded
        db.session.refresh(repo)
        return repo


@pytest.fixture
def mock_github_service():
    """Create a mocked GitHubService."""
    return MagicMock()


# ---------------------------------------------------------------------------
# Helper: build fake contributor API responses
# ---------------------------------------------------------------------------

def make_contributor(login, id_, contributions=10, type_="User"):
    """Build a fake contributor dict as returned by the GitHub API."""
    return {
        "login": login,
        "id": id_,
        "avatar_url": f"https://avatars.githubusercontent.com/u/{id_}",
        "html_url": f"https://github.com/{login}",
        "contributions": contributions,
        "type": type_,
    }


def make_anonymous_contributor(name, contributions=5):
    """Build a fake anonymous contributor (no GitHub account)."""
    return {
        "name": name,
        "contributions": contributions,
        "type": "Anonymous",
    }


# ===========================================================================
# TESTS: ContributorService.collect_contributors()
# ===========================================================================

class TestCollectContributors:
    """Tests for the core contributor collection logic."""

    def test_successful_contributor_collection(self, app, sample_repository, mock_github_service):
        """Contributors should be fetched and saved to the database."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("alice", 1001, contributions=50),
                    make_contributor("bob", 1002, contributions=30),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 2
            assert result["data"]["newly_saved"] == 2
            assert result["data"]["updated"] == 0
            assert result["data"]["skipped"] == 0

            # Verify database records
            contributors = Contributor.query.filter_by(
                repository_id=repo.id
            ).all()
            assert len(contributors) == 2

    def test_multiple_contributors(self, app, sample_repository, mock_github_service):
        """Multiple contributors should all be saved with correct data."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("alice", 1001, contributions=100),
                    make_contributor("bob", 1002, contributions=50),
                    make_contributor("charlie", 1003, contributions=25),
                    make_contributor("diana", 1004, contributions=10),
                    make_contributor("eve", 1005, contributions=5),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 5
            assert result["data"]["newly_saved"] == 5

            # Verify correct data was persisted
            alice = Contributor.query.filter_by(
                repository_id=repo.id, username="alice"
            ).first()
            assert alice is not None
            assert alice.github_id == 1001
            assert alice.contributions == 100
            assert alice.contributor_type == "User"
            assert alice.avatar_url == "https://avatars.githubusercontent.com/u/1001"
            assert alice.profile_url == "https://github.com/alice"

    def test_empty_contributor_response(self, app, sample_repository, mock_github_service):
        """An empty contributor list should succeed with zero counts."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 0
            assert result["data"]["newly_saved"] == 0

    def test_duplicate_contributor_prevention(self, app, sample_repository, mock_github_service):
        """Running collection twice should update existing records, not duplicate them."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            contributors_data = [
                make_contributor("alice", 1001, contributions=50),
                make_contributor("bob", 1002, contributions=30),
            ]
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": contributors_data,
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)

            # First collection
            result1 = service.collect_contributors(repo)
            assert result1["success"] is True
            assert result1["data"]["newly_saved"] == 2
            assert result1["data"]["updated"] == 0

            # Second collection — same contributors with updated contributions
            updated_data = [
                make_contributor("alice", 1001, contributions=75),  # more commits
                make_contributor("bob", 1002, contributions=45),
            ]
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": updated_data,
                "warning": None,
            }

            result2 = service.collect_contributors(repo)
            assert result2["success"] is True
            assert result2["data"]["newly_saved"] == 0
            assert result2["data"]["updated"] == 2

            # Verify only 2 records exist (not 4)
            contributors = Contributor.query.filter_by(
                repository_id=repo.id
            ).all()
            assert len(contributors) == 2

            # Verify the contributions were updated
            alice = Contributor.query.filter_by(
                repository_id=repo.id, username="alice"
            ).first()
            assert alice.contributions == 75

    def test_same_contributor_multiple_repositories(self, app, mock_github_service):
        """The same GitHub user can be a contributor to different repositories."""
        with app.app_context():
            repo1 = Repository(owner="owner1", name="repo1", full_name="owner1/repo1")
            repo2 = Repository(owner="owner2", name="repo2", full_name="owner2/repo2")
            db.session.add_all([repo1, repo2])
            db.session.commit()

            alice_data = [make_contributor("alice", 1001, contributions=50)]
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": alice_data,
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)

            # Collect for repo1
            result1 = service.collect_contributors(repo1)
            assert result1["success"] is True
            assert result1["data"]["newly_saved"] == 1

            # Collect for repo2 — same user
            result2 = service.collect_contributors(repo2)
            assert result2["success"] is True
            assert result2["data"]["newly_saved"] == 1

            # Alice should appear in both repos (2 total records)
            all_alice = Contributor.query.filter_by(username="alice").all()
            assert len(all_alice) == 2

            # Each repo has exactly 1 contributor
            assert Contributor.query.filter_by(repository_id=repo1.id).count() == 1
            assert Contributor.query.filter_by(repository_id=repo2.id).count() == 1

    def test_github_api_failure(self, app, sample_repository, mock_github_service):
        """GitHub API failure should return a clean error without crashing."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": False,
                "error": "Failed to fetch contributors",
                "details": "GitHub returned status 500.",
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is False
            assert "error" in result

    def test_rate_limit_response(self, app, sample_repository, mock_github_service):
        """Rate-limited response should return a clean error."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": False,
                "error": "GitHub API rate limit reached",
                "details": "You have exceeded the GitHub API rate limit.",
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is False
            assert "rate limit" in result["error"].lower()

    def test_anonymous_contributors(self, app, sample_repository, mock_github_service):
        """Anonymous contributors (no GitHub account) should be stored by name."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("alice", 1001, contributions=50),
                    make_anonymous_contributor("John Doe", contributions=20),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 2
            assert result["data"]["newly_saved"] == 2

            # Anonymous contributor stored by name
            john = Contributor.query.filter_by(
                repository_id=repo.id, username="John Doe"
            ).first()
            assert john is not None
            assert john.contributor_type == "Anonymous"
            assert john.contributions == 20

    def test_bot_contributors(self, app, sample_repository, mock_github_service):
        """Bot contributors should be stored with type='Bot'."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("dependabot[bot]", 2001, contributions=100, type_="Bot"),
                    make_contributor("alice", 1001, contributions=50),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 2

            bot = Contributor.query.filter_by(
                repository_id=repo.id, username="dependabot[bot]"
            ).first()
            assert bot is not None
            assert bot.contributor_type == "Bot"
            assert bot.contributions == 100

    def test_malformed_contributor_items_skipped(self, app, sample_repository, mock_github_service):
        """Non-dict items or items without login/name should be skipped."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("alice", 1001, contributions=50),
                    "not-a-dict",           # should be skipped
                    42,                      # should be skipped
                    {},                      # no login or name — skipped
                    None,                    # should be skipped
                    make_contributor("bob", 1002, contributions=30),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 2
            assert result["data"]["skipped"] == 4  # the 4 invalid items

    def test_database_persistence(self, app, sample_repository, mock_github_service):
        """Data should persist across separate queries."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("alice", 1001, contributions=50),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)
            assert result["success"] is True

            # Query in a fresh context — data should still be there
            contributors = Contributor.query.all()
            assert len(contributors) == 1
            assert contributors[0].username == "alice"
            assert contributors[0].contributions == 50
            assert contributors[0].github_id == 1001

    def test_pagination_warning_passed_through(self, app, sample_repository, mock_github_service):
        """Pagination warnings from GitHubService should be included in result."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [make_contributor("alice", 1001)],
                "warning": "Reached MAX_PAGES limit (50).",
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["warning"] is not None
            assert "MAX_PAGES" in result["data"]["warning"]


# ===========================================================================
# TESTS: Contributor model
# ===========================================================================

class TestContributorModel:
    """Tests for the Contributor ORM model."""

    def test_to_dict_returns_all_fields(self, app, sample_repository):
        """to_dict() should include all expected fields."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            contributor = Contributor(
                repository_id=repo.id,
                username="alice",
                github_id=1001,
                avatar_url="https://avatars.githubusercontent.com/u/1001",
                profile_url="https://github.com/alice",
                contributions=50,
                contributor_type="User",
            )
            db.session.add(contributor)
            db.session.commit()

            d = contributor.to_dict()
            assert d["username"] == "alice"
            assert d["github_id"] == 1001
            assert d["avatar_url"] == "https://avatars.githubusercontent.com/u/1001"
            assert d["profile_url"] == "https://github.com/alice"
            assert d["contributions"] == 50
            assert d["contributor_type"] == "User"
            assert "id" in d
            assert "repository_id" in d

    def test_repr(self, app, sample_repository):
        """__repr__ should return a readable string."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            contributor = Contributor(
                repository_id=repo.id,
                username="alice",
            )
            assert "alice" in repr(contributor)


# ===========================================================================
# TESTS: GET /api/repositories/<owner>/<repo>/contributors endpoint
# ===========================================================================

class TestContributorEndpoint:
    """Tests for the contributor retrieval API endpoint."""

    def test_get_contributors_returns_data(self, app, client, sample_repository, mock_github_service):
        """GET /contributors should return stored contributors."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            # Pre-populate contributors
            c1 = Contributor(
                repository_id=repo.id,
                username="alice",
                github_id=1001,
                contributions=50,
                contributor_type="User",
            )
            c2 = Contributor(
                repository_id=repo.id,
                username="bob",
                github_id=1002,
                contributions=30,
                contributor_type="User",
            )
            db.session.add_all([c1, c2])
            db.session.commit()

        response = client.get("/api/repositories/testowner/testrepo/contributors")
        assert response.status_code == 200

        data = response.get_json()
        assert data["success"] is True
        assert data["count"] == 2
        assert len(data["data"]) == 2
        # Should be ordered by contributions descending
        assert data["data"][0]["username"] == "alice"
        assert data["data"][1]["username"] == "bob"

    def test_get_contributors_nonexistent_repo(self, app, client):
        """GET /contributors for a non-existent repo should return 404."""
        response = client.get("/api/repositories/ghost/nonexistent/contributors")
        assert response.status_code == 404

        data = response.get_json()
        assert data["success"] is False
        assert "not found" in data["error"].lower()

    def test_get_contributors_empty_list(self, app, client, sample_repository):
        """GET /contributors for a repo with no contributors should return empty list."""
        response = client.get("/api/repositories/testowner/testrepo/contributors")
        assert response.status_code == 200

        data = response.get_json()
        assert data["success"] is True
        assert data["count"] == 0
        assert data["data"] == []

    def test_contributors_ordered_by_contributions(self, app, client, sample_repository):
        """Contributors should be returned in descending order of contributions."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            for name, contribs in [("low", 5), ("high", 100), ("mid", 50)]:
                db.session.add(Contributor(
                    repository_id=repo.id,
                    username=name,
                    contributions=contribs,
                ))
            db.session.commit()

        response = client.get("/api/repositories/testowner/testrepo/contributors")
        data = response.get_json()

        assert data["data"][0]["username"] == "high"
        assert data["data"][1]["username"] == "mid"
        assert data["data"][2]["username"] == "low"


# ===========================================================================
# TESTS: Repeated analysis (idempotency)
# ===========================================================================

class TestRepeatedAnalysis:
    """Tests that re-analyzing a repository handles contributors correctly."""

    def test_repeated_analysis_does_not_duplicate(self, app, sample_repository, mock_github_service):
        """Running collect_contributors twice should not create duplicate records."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": [
                    make_contributor("alice", 1001, contributions=50),
                ],
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)

            # Run three times
            service.collect_contributors(repo)
            service.collect_contributors(repo)
            service.collect_contributors(repo)

            # Still only 1 record
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 1


# ===========================================================================
# TESTS: anonymous contributors, missing fields, and real API shape
# ===========================================================================

class TestAnonymousAndMissingFields:
    """Anonymous entries must be stored without breaking the unique key."""

    def test_empty_login_is_not_stored_as_blank_username(
        self, app, sample_repository, mock_github_service
    ):
        """A blank login must not become an empty username."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = make_success({
                "data": [
                    {
                        "login": "   ",
                        "name": "Ghost Writer",
                        "contributions": 8,
                        "type": "Anonymous",
                    },
                    {
                        "login": "",
                        "contributions": 4,
                        "type": "Anonymous",
                    },
                ],
                "warning": None,
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 1
            assert result["data"]["skipped"] == 1

            rows = Contributor.query.filter_by(repository_id=repo.id).all()
            assert len(rows) == 1
            assert rows[0].username == "Ghost Writer"
            assert rows[0].contributions == 8
            assert all(row.username for row in rows)

    def test_same_name_different_emails_stay_separate(
        self, app, sample_repository, mock_github_service
    ):
        """Email keeps two anonymous people from sharing one contribution count."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = make_success({
                "data": [
                    {
                        "name": "Pat",
                        "email": "pat.one@example.com",
                        "contributions": 4,
                        "type": "Anonymous",
                    },
                    {
                        "name": "Pat",
                        "email": "pat.two@example.com",
                        "contributions": 11,
                        "type": "Anonymous",
                    },
                ],
                "warning": None,
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 2

            first = Contributor.query.filter_by(
                repository_id=repo.id, username="pat.one@example.com"
            ).one()
            second = Contributor.query.filter_by(
                repository_id=repo.id, username="pat.two@example.com"
            ).one()
            assert first.contributions == 4
            assert second.contributions == 11
            assert first.github_id is None
            assert first.avatar_url is None
            assert first.profile_url is None

    def test_repeated_anonymous_entries_do_not_duplicate(
        self, app, sample_repository, mock_github_service
    ):
        """The same anonymous identity in one payload and on a later run is one row."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = make_success({
                "data": [
                    {"name": "John Doe", "contributions": 5, "type": "Anonymous"},
                    {"name": "John Doe", "contributions": 9, "type": "Anonymous"},
                ],
                "warning": None,
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 1
            assert result["data"]["updated"] == 1
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 1
            john = Contributor.query.filter_by(
                repository_id=repo.id, username="John Doe"
            ).one()
            assert john.contributions == 9

            mock_github_service.get_contributors.return_value = make_success({
                "data": [
                    {"name": "John Doe", "contributions": 12, "type": "Anonymous"},
                ],
                "warning": None,
            })
            again = service.collect_contributors(repo)
            assert again["success"] is True
            assert again["data"]["newly_saved"] == 0
            assert again["data"]["updated"] == 1
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 1
            assert john.contributions == 12

    def test_missing_optional_fields(
        self, app, sample_repository, mock_github_service
    ):
        """Missing profile fields and a null contribution count are stored safely."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = make_success({
                "data": [
                    {"login": "carol"},
                    {
                        "login": "erin",
                        "id": None,
                        "avatar_url": None,
                        "html_url": "",
                        "contributions": None,
                        "type": None,
                    },
                ],
                "warning": None,
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 2

            carol = Contributor.query.filter_by(
                repository_id=repo.id, username="carol"
            ).one()
            assert carol.github_id is None
            assert carol.avatar_url is None
            assert carol.profile_url is None
            assert carol.contributions == 0
            assert carol.contributor_type == "User"

            erin = Contributor.query.filter_by(
                repository_id=repo.id, username="erin"
            ).one()
            assert erin.contributions == 0
            assert erin.github_id is None
            assert erin.profile_url is None

    def test_numeric_id_preserves_anonymous_without_name_or_email(
        self, app, sample_repository, mock_github_service
    ):
        """A numeric id is enough to keep the contribution row."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = make_success({
                "data": [{"id": 77, "contributions": 6}],
                "warning": None,
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            row = Contributor.query.filter_by(repository_id=repo.id).one()
            assert row.username == "anonymous-77"
            assert row.contributions == 6
            assert row.github_id == 77

    def test_actual_make_success_response_shape(
        self, app, sample_repository, mock_github_service
    ):
        """Collection reads the flat list returned by GitHubService."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = make_success({
                "data": [make_contributor("alice", 1001, contributions=3)],
                "warning": None,
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 1
            mock_github_service.get_contributors.assert_called_once_with(
                "testowner", "testrepo"
            )

    def test_paginated_contributor_list_is_stored(
        self, app, sample_repository, mock_github_service
    ):
        """A list already combined from several API pages is saved in full."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            contributors = [
                make_contributor(f"user{index}", 3000 + index, contributions=index + 1)
                for index in range(150)
            ]
            mock_github_service.get_contributors.return_value = make_success({
                "data": contributors,
                "warning": "Reached MAX_PAGES limit (50).",
            })

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 150
            assert result["data"]["newly_saved"] == 150
            assert "MAX_PAGES" in result["data"]["warning"]
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 150
            top = Contributor.query.filter_by(
                repository_id=repo.id, username="user149"
            ).one()
            assert top.contributions == 150

    def test_repository_specific_counts_are_not_merged(
        self, app, mock_github_service
    ):
        """The same account keeps a separate total in each repository."""
        with app.app_context():
            repo1 = Repository(owner="owner1", name="repo1", full_name="owner1/repo1")
            repo2 = Repository(owner="owner2", name="repo2", full_name="owner2/repo2")
            db.session.add_all([repo1, repo2])
            db.session.commit()

            mock_github_service.get_contributors.side_effect = [
                make_success({
                    "data": [make_contributor("alice", 1001, contributions=10)],
                    "warning": None,
                }),
                make_success({
                    "data": [make_contributor("alice", 1001, contributions=80)],
                    "warning": None,
                }),
            ]

            service = ContributorService(github_service=mock_github_service)
            assert service.collect_contributors(repo1)["success"] is True
            assert service.collect_contributors(repo2)["success"] is True

            first = Contributor.query.filter_by(
                repository_id=repo1.id, username="alice"
            ).one()
            second = Contributor.query.filter_by(
                repository_id=repo2.id, username="alice"
            ).one()
            assert first.contributions == 10
            assert second.contributions == 80
            assert first.id != second.id

    def test_github_exception_returns_error(
        self, app, sample_repository, mock_github_service
    ):
        """An unexpected client failure becomes a structured error."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.side_effect = RuntimeError("network down")

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is False
            assert "error" in result
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 0

    def test_invalid_payload_returns_error(
        self, app, sample_repository, mock_github_service
    ):
        """A non-list payload is rejected instead of being partially saved."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_contributors.return_value = {
                "success": True,
                "data": "not-a-list",
                "warning": None,
            }

            service = ContributorService(github_service=mock_github_service)
            result = service.collect_contributors(repo)

            assert result["success"] is False
            assert Contributor.query.count() == 0


class TestExistingDatabaseCompatibility:
    """New nullable columns must be added to a database that already exists."""

    def test_migration_adds_nullable_columns_to_legacy_table(self, tmp_path):
        """ALTER TABLE adds the four columns; create_all is not required for that."""
        db_file = tmp_path / "legacy.db"
        connection = sqlite3.connect(db_file)
        connection.execute(
            """
            CREATE TABLE contributors (
                id INTEGER PRIMARY KEY,
                repository_id INTEGER NOT NULL,
                username VARCHAR(255) NOT NULL,
                contributions INTEGER NOT NULL DEFAULT 0,
                CONSTRAINT uq_contributor_repo_username UNIQUE (repository_id, username)
            )
            """
        )
        connection.execute(
            "INSERT INTO contributors (repository_id, username, contributions) "
            "VALUES (1, 'kept', 7)"
        )
        connection.commit()
        before = {
            row[1] for row in connection.execute("PRAGMA table_info(contributors)")
        }
        connection.close()

        assert "github_id" not in before
        assert "avatar_url" not in before
        assert "profile_url" not in before
        assert "contributor_type" not in before

        engine = create_engine("sqlite:///" + str(db_file))

        class _Database:
            pass

        legacy = _Database()
        legacy.engine = engine
        run_migrations(legacy)
        run_migrations(legacy)

        with engine.connect() as conn:
            info = list(conn.execute(text("PRAGMA table_info(contributors)")))
            stored = conn.execute(
                text(
                    "SELECT username, contributions, github_id, avatar_url, "
                    "profile_url, contributor_type FROM contributors"
                )
            ).one()

        columns = {row[1]: row for row in info}
        for column_name in (
            "github_id",
            "avatar_url",
            "profile_url",
            "contributor_type",
        ):
            assert column_name in columns
            assert columns[column_name][3] == 0

        assert stored.username == "kept"
        assert stored.contributions == 7
        assert stored.github_id is None
        assert stored.avatar_url is None
        assert stored.profile_url is None
        assert stored.contributor_type is None

    def test_app_startup_migrates_existing_sqlite_file(self, tmp_path, monkeypatch):
        """create_app must alter an existing contributors table, not only create new ones."""
        db_file = tmp_path / "startup.db"
        connection = sqlite3.connect(db_file)
        connection.execute(
            """
            CREATE TABLE repositories (
                id INTEGER PRIMARY KEY,
                owner VARCHAR(255) NOT NULL,
                name VARCHAR(255) NOT NULL
            )
            """
        )
        connection.execute(
            "INSERT INTO repositories (id, owner, name) VALUES (1, 'old', 'repo')"
        )
        connection.execute(
            """
            CREATE TABLE contributors (
                id INTEGER PRIMARY KEY,
                repository_id INTEGER NOT NULL,
                username VARCHAR(255) NOT NULL,
                contributions INTEGER NOT NULL DEFAULT 0,
                CONSTRAINT uq_contributor_repo_username UNIQUE (repository_id, username)
            )
            """
        )
        connection.execute(
            "INSERT INTO contributors (repository_id, username, contributions) "
            "VALUES (1, 'kept', 4)"
        )
        connection.commit()
        connection.close()

        url = "sqlite:///" + str(db_file)
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setattr(Config, "DATABASE_URL", url)

        application = create_app()
        with application.app_context():
            info = db.session.execute(text("PRAGMA table_info(contributors)")).all()
            names = {row[1] for row in info}
            assert {
                "github_id",
                "avatar_url",
                "profile_url",
                "contributor_type",
            } <= names

            kept = Contributor.query.filter_by(username="kept").one()
            assert kept.contributions == 4
            assert kept.github_id is None

            kept.avatar_url = "https://example.test/a.png"
            kept.contributor_type = "User"
            db.session.commit()
            db.session.refresh(kept)
            assert kept.avatar_url == "https://example.test/a.png"
            db.session.remove()


class TestRepositoryAnalysisIntegration:
    """Repository analysis collects contributors through ContributorService."""

    def _metadata(self):
        return {
            "success": True,
            "data": {
                "name": "testrepo",
                "full_name": "testowner/testrepo",
                "description": "demo",
                "url": "https://github.com/testowner/testrepo",
                "default_branch": "main",
                "language": "Python",
                "stars": 1,
                "forks": 0,
                "watchers": 0,
                "open_issues": 0,
                "size_kb": 1,
                "license": None,
                "created_at": "2020-01-01T00:00:00Z",
                "updated_at": "2020-01-02T00:00:00Z",
                "pushed_at": "2020-01-03T00:00:00Z",
                "is_archived": False,
                "is_fork": False,
                "topics": [],
            },
        }

    def test_analyze_repository_saves_contributors(
        self, app, mock_github_service
    ):
        """A normal analysis stores contributors returned by GitHubService."""
        with app.app_context():
            mock_github_service.get_repository.return_value = self._metadata()
            mock_github_service.get_languages.return_value = {
                "success": True,
                "data": {"Python": 100},
            }
            mock_github_service.get_commits.return_value = make_success({
                "data": [],
                "warning": None,
            })
            mock_github_service.get_contributors.return_value = make_success({
                "data": [
                    make_contributor("alice", 1001, contributions=15),
                    {"name": "John Doe", "contributions": 2, "type": "Anonymous"},
                ],
                "warning": None,
            })

            result = RepositoryService(
                github_service=mock_github_service
            ).analyze_repository("https://github.com/testowner/testrepo")

            assert result["success"] is True
            repo = Repository.query.filter_by(owner="testowner", name="testrepo").one()
            rows = {
                row.username: row.contributions
                for row in Contributor.query.filter_by(repository_id=repo.id)
            }
            assert rows == {"alice": 15, "John Doe": 2}

            mock_github_service.get_contributors.return_value = make_success({
                "data": [make_contributor("alice", 1001, contributions=18)],
                "warning": None,
            })
            second = RepositoryService(
                github_service=mock_github_service
            ).analyze_repository("https://github.com/testowner/testrepo")
            assert second["success"] is True
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 2
            alice = Contributor.query.filter_by(
                repository_id=repo.id, username="alice"
            ).one()
            assert alice.contributions == 18

    def test_contributor_api_failure_does_not_fail_analysis(
        self, app, mock_github_service
    ):
        """A contributor fetch failure leaves the saved repository in place."""
        with app.app_context():
            mock_github_service.get_repository.return_value = self._metadata()
            mock_github_service.get_languages.return_value = {
                "success": True,
                "data": {"Python": 10},
            }
            mock_github_service.get_commits.return_value = make_success({
                "data": [],
                "warning": None,
            })
            mock_github_service.get_contributors.return_value = {
                "success": False,
                "error": "Failed to fetch contributors",
                "details": "GitHub returned status 502.",
            }

            result = RepositoryService(
                github_service=mock_github_service
            ).analyze_repository("https://github.com/testowner/testrepo")

            assert result["success"] is True
            assert Repository.query.filter_by(owner="testowner", name="testrepo").count() == 1
            assert Contributor.query.count() == 0


class TestGitHubPaginationIntegration:
    """Tests GitHubService.get_contributors() multi-page Link pagination into ContributorService."""

    @staticmethod
    def _mock_response(status_code, json_data, headers=None):
        resp = MagicMock()
        resp.status_code = status_code
        resp.ok = 200 <= status_code < 300
        resp.headers = headers or {}
        resp.text = str(json_data)
        resp.json.return_value = json_data
        return resp

    def test_multi_page_link_pagination_persists_all_contributors(
        self, app, sample_repository, mocker
    ):
        """GitHubService.get_contributors follows Link rel='next' across pages."""
        from backend.services.github_service import GitHubService

        page1 = [
            make_contributor("alice", 1001, contributions=50),
            make_contributor("bob", 1002, contributions=30),
        ]
        page2 = [
            {"name": "Pat", "email": "pat@example.com", "contributions": 10, "type": "Anonymous"},
        ]

        mock_session = MagicMock()
        mock_session.get.side_effect = [
            self._mock_response(
                200,
                page1,
                headers={
                    "Link": '<https://api.github.com/repos/testowner/testrepo/contributors?page=2>; rel="next"'
                },
            ),
            self._mock_response(200, page2, headers={"Link": ""}),
        ]
        mocker.patch("backend.services.github_service.requests.Session", return_value=mock_session)

        with app.app_context():
            repo = db.session.merge(sample_repository)
            gh = GitHubService()
            gh.per_page = 2

            result = ContributorService(github_service=gh).collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 3
            assert result["data"]["newly_saved"] == 3
            assert result["data"]["warning"] is None
            assert mock_session.get.call_count == 2
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 3

    def test_page_two_rate_limit_preserves_first_page_with_warning(
        self, app, sample_repository, mocker
    ):
        """Rate limit on page 2 saves page 1 contributors and surfaces a warning."""
        from backend.services.github_service import GitHubService

        page1 = [
            make_contributor("alice", 1001, contributions=50),
            make_contributor("bob", 1002, contributions=30),
        ]

        mock_session = MagicMock()
        mock_session.get.side_effect = [
            self._mock_response(
                200,
                page1,
                headers={
                    "Link": '<https://api.github.com/repos/testowner/testrepo/contributors?page=2>; rel="next"'
                },
            ),
            self._mock_response(
                403,
                {"message": "API rate limit exceeded"},
                headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1700000000"},
            ),
        ]
        mocker.patch("backend.services.github_service.requests.Session", return_value=mock_session)

        with app.app_context():
            repo = db.session.merge(sample_repository)
            gh = GitHubService()
            gh.per_page = 2

            result = ContributorService(github_service=gh).collect_contributors(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 2
            assert result["data"]["newly_saved"] == 2
            assert result["data"]["warning"] is not None
            assert "rate limit" in result["data"]["warning"].lower()
            assert Contributor.query.filter_by(repository_id=repo.id).count() == 2
