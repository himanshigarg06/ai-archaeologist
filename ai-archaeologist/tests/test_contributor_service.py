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

import sys
import os
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.app import create_app
from backend.models import db
from backend.models.repository import Repository
from backend.models.contributor import Contributor
from backend.services.contributor_service import ContributorService


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def app():
    """Create a Flask app configured for testing with an in-memory database."""
    # Override the database URL BEFORE create_app() so the app is built
    # with the in-memory database from the start.
    import os
    os.environ["DATABASE_URL"] = "sqlite:///:memory:"

    app = create_app()
    app.config["TESTING"] = True

    with app.app_context():
        yield app
        db.session.remove()
        db.drop_all()

    # Clean up the environment override
    os.environ.pop("DATABASE_URL", None)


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
