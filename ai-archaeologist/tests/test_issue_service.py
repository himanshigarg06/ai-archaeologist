"""Tests for IssueService, Issue model migration, endpoint, and analysis integration."""

import os
import sqlite3
import sys
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.app import create_app
from backend.config import Config
from backend.models import db
from backend.models.issue import Issue
from backend.models.repository import Repository
from backend.services.github_service import GitHubService
from backend.services.issue_service import IssueService
from backend.services.repository_service import RepositoryService
from backend.utils.db_migrations import run_migrations
from backend.utils.github_helpers import make_success


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Create a Flask app bound to an isolated temporary SQLite file."""
    db_path = tmp_path / "issue_test.db"
    url = "sqlite:///" + str(db_path)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setattr(Config, "DATABASE_URL", url)

    application = create_app()
    application.config["TESTING"] = True

    with application.app_context():
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    """Flask test client."""
    return app.test_client()


@pytest.fixture
def sample_repository(app):
    """Create and persist a sample repository."""
    with app.app_context():
        repo = Repository(
            owner="testowner",
            name="testrepo",
            full_name="testowner/testrepo",
        )
        db.session.add(repo)
        db.session.commit()
        db.session.refresh(repo)
        return repo


@pytest.fixture
def mock_github_service():
    """Mocked GitHubService."""
    return MagicMock()


def make_issue(
    number: int,
    *,
    issue_id: int | None = None,
    title: str = "Bug report",
    body: str | None = "Something broke",
    state: str = "open",
    author: str | None = "alice",
    labels: list[str] | None = None,
    comments: int = 2,
    created_at: str = "2024-01-01T10:00:00Z",
    updated_at: str = "2024-01-02T10:00:00Z",
    closed_at: str | None = None,
    is_pr: bool = False,
):
    """Build a fake GitHub /issues API payload item."""
    item = {
        "id": issue_id if issue_id is not None else 5000 + number,
        "number": number,
        "title": title,
        "body": body,
        "state": state,
        "user": {"login": author} if author is not None else None,
        "labels": [{"name": name} for name in (labels or [])],
        "html_url": f"https://github.com/testowner/testrepo/issues/{number}",
        "created_at": created_at,
        "updated_at": updated_at,
        "closed_at": closed_at,
        "comments": comments,
    }
    if is_pr:
        item["pull_request"] = {
            "url": f"https://api.github.com/repos/testowner/testrepo/pulls/{number}",
            "html_url": f"https://github.com/testowner/testrepo/pull/{number}",
        }
    return item


class TestCollectIssues:
    """Core IssueService.collect_issues() behavior."""

    def test_open_and_closed_issues_saved(self, app, sample_repository, mock_github_service):
        """Open and closed issues are persisted with all fields."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    make_issue(
                        1,
                        title="Open bug",
                        body="Stack trace here",
                        state="open",
                        author="alice",
                        labels=["bug", "high-priority"],
                        comments=3,
                    ),
                    make_issue(
                        2,
                        title="Closed feature",
                        body="Implemented",
                        state="closed",
                        author="bob",
                        labels=["enhancement"],
                        comments=5,
                        closed_at="2024-01-05T12:00:00Z",
                    ),
                ],
                "warning": None,
            })

            result = IssueService(github_service=mock_github_service).collect_issues(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 2
            assert result["data"]["newly_saved"] == 2
            assert result["data"]["updated"] == 0
            assert result["data"]["pull_requests_excluded"] == 0
            assert result["data"]["skipped"] == 0

            open_issue = Issue.query.filter_by(repository_id=repo.id, issue_number=1).one()
            assert open_issue.github_id == 5001
            assert open_issue.title == "Open bug"
            assert open_issue.body == "Stack trace here"
            assert open_issue.state == "open"
            assert open_issue.author_username == "alice"
            assert open_issue.url == "https://github.com/testowner/testrepo/issues/1"
            assert open_issue.comments == 3
            assert open_issue.closed_at is None
            assert open_issue.to_dict()["labels"] == ["bug", "high-priority"]

            closed_issue = Issue.query.filter_by(repository_id=repo.id, issue_number=2).one()
            assert closed_issue.state == "closed"
            assert closed_issue.closed_at == "2024-01-05T12:00:00Z"
            assert closed_issue.to_dict()["labels"] == ["enhancement"]

    def test_pull_requests_are_excluded(self, app, sample_repository, mock_github_service):
        """Items containing a pull_request object must not be saved as issues."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    make_issue(10, title="Real issue"),
                    make_issue(11, title="Actually a PR", is_pr=True),
                    make_issue(12, title="Another real issue", state="closed", closed_at="2024-02-01T00:00:00Z"),
                    {**make_issue(13, title="PR with empty dict"), "pull_request": {}},
                ],
                "warning": None,
            })

            result = IssueService(github_service=mock_github_service).collect_issues(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 4
            assert result["data"]["newly_saved"] == 2
            assert result["data"]["pull_requests_excluded"] == 2

            numbers = [i.issue_number for i in Issue.query.filter_by(repository_id=repo.id).all()]
            assert sorted(numbers) == [10, 12]

    def test_empty_issue_response(self, app, sample_repository, mock_github_service):
        """An empty list returns success with zero counts."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_issues.return_value = make_success({
                "data": [],
                "warning": None,
            })

            result = IssueService(github_service=mock_github_service).collect_issues(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 0
            assert result["data"]["newly_saved"] == 0
            assert Issue.query.filter_by(repository_id=repo.id).count() == 0

    def test_duplicate_prevention_and_updates(self, app, sample_repository, mock_github_service):
        """Re-collecting issues updates existing rows instead of duplicating them."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    make_issue(1, title="Initial", state="open", comments=1, labels=["bug"]),
                    # Duplicate in the same payload should update, not fail unique constraint
                    make_issue(1, title="Updated in same payload", state="open", comments=2, labels=["bug"]),
                ],
                "warning": None,
            })

            service = IssueService(github_service=mock_github_service)
            first = service.collect_issues(repo)
            assert first["success"] is True
            assert first["data"]["newly_saved"] == 1
            assert first["data"]["updated"] == 1

            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    make_issue(
                        1,
                        title="Fixed issue",
                        state="closed",
                        comments=7,
                        labels=["bug", "resolved"],
                        closed_at="2024-03-01T00:00:00Z",
                    ),
                ],
                "warning": None,
            })

            second = service.collect_issues(repo)
            assert second["success"] is True
            assert second["data"]["newly_saved"] == 0
            assert second["data"]["updated"] == 1

            rows = Issue.query.filter_by(repository_id=repo.id).all()
            assert len(rows) == 1
            assert rows[0].title == "Fixed issue"
            assert rows[0].state == "closed"
            assert rows[0].comments == 7
            assert rows[0].closed_at == "2024-03-01T00:00:00Z"
            assert rows[0].to_dict()["labels"] == ["bug", "resolved"]

    def test_same_issue_number_across_multiple_repositories(self, app, mock_github_service):
        """Issue #1 in two repositories stays isolated per repository."""
        with app.app_context():
            repo1 = Repository(owner="owner1", name="repo1", full_name="owner1/repo1")
            repo2 = Repository(owner="owner2", name="repo2", full_name="owner2/repo2")
            db.session.add_all([repo1, repo2])
            db.session.commit()

            mock_github_service.get_issues.side_effect = [
                make_success({"data": [make_issue(1, title="Repo1 issue", comments=2)], "warning": None}),
                make_success({"data": [make_issue(1, title="Repo2 issue", comments=9)], "warning": None}),
            ]

            service = IssueService(github_service=mock_github_service)
            assert service.collect_issues(repo1)["success"] is True
            assert service.collect_issues(repo2)["success"] is True

            i1 = Issue.query.filter_by(repository_id=repo1.id, issue_number=1).one()
            i2 = Issue.query.filter_by(repository_id=repo2.id, issue_number=1).one()
            assert i1.title == "Repo1 issue"
            assert i2.title == "Repo2 issue"
            assert i1.comments == 2
            assert i2.comments == 9

    def test_missing_optional_fields_and_invalid_items(self, app, sample_repository, mock_github_service):
        """Missing optional fields default safely; malformed items are skipped."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    {
                        "number": 42,
                        "title": "Minimal issue",
                        "user": None,
                        "labels": None,
                        "comments": None,
                    },
                    "not-a-dict",
                    {"title": "Missing number"},
                    {"number": -1, "title": "Invalid number"},
                ],
                "warning": None,
            })

            result = IssueService(github_service=mock_github_service).collect_issues(repo)

            assert result["success"] is True
            assert result["data"]["newly_saved"] == 1
            assert result["data"]["skipped"] == 3

            issue = Issue.query.filter_by(repository_id=repo.id, issue_number=42).one()
            assert issue.github_id is None
            assert issue.body is None
            assert issue.author_username is None
            assert issue.url is None
            assert issue.comments == 0
            assert issue.to_dict()["labels"] == []

    def test_api_failure_and_rate_limit(self, app, sample_repository, mock_github_service):
        """GitHub API errors and rate limits return structured errors without saving partial data."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            service = IssueService(github_service=mock_github_service)

            mock_github_service.get_issues.return_value = {
                "success": False,
                "error": "Failed to fetch issues",
                "details": "Status 500",
            }
            fail_res = service.collect_issues(repo)
            assert fail_res["success"] is False
            assert "error" in fail_res

            mock_github_service.get_issues.return_value = {
                "success": False,
                "error": "GitHub API rate limit reached",
                "details": "Exceeded",
            }
            rate_res = service.collect_issues(repo)
            assert rate_res["success"] is False
            assert "rate limit" in rate_res["error"].lower()

            mock_github_service.get_issues.side_effect = RuntimeError("connection reset")
            exc_res = service.collect_issues(repo)
            assert exc_res["success"] is False

            assert Issue.query.filter_by(repository_id=repo.id).count() == 0

    def test_database_rollback_on_commit_error(self, app, sample_repository, mock_github_service, monkeypatch):
        """Database commit error triggers rollback and returns failure."""
        with app.app_context():
            repo = db.session.merge(sample_repository)
            mock_github_service.get_issues.return_value = make_success({
                "data": [make_issue(1, title="Will fail commit")],
                "warning": None,
            })
            monkeypatch.setattr(db.session, "commit", MagicMock(side_effect=RuntimeError("db locked")))

            result = IssueService(github_service=mock_github_service).collect_issues(repo)

            assert result["success"] is False
            assert "save" in result["error"].lower()


class TestIssuePagination:
    """Multi-page Link header pagination through GitHubService.get_issues()."""

    @staticmethod
    def _mock_response(status_code, json_data, headers=None):
        resp = MagicMock()
        resp.status_code = status_code
        resp.ok = 200 <= status_code < 300
        resp.headers = headers or {}
        resp.text = str(json_data)
        resp.json.return_value = json_data
        return resp

    def test_paginated_issues_exclude_prs_across_pages(self, app, sample_repository, mocker):
        """GitHubService.get_issues follows Link rel='next' and persists issues across pages."""
        page1 = [
            make_issue(1, title="Issue 1"),
            make_issue(2, title="PR 2", is_pr=True),
        ]
        page2 = [
            make_issue(3, title="Issue 3", state="closed", closed_at="2024-01-10T00:00:00Z"),
        ]

        mock_session = MagicMock()
        mock_session.get.side_effect = [
            self._mock_response(
                200,
                page1,
                headers={"Link": '<https://api.github.com/repos/testowner/testrepo/issues?page=2>; rel="next"'},
            ),
            self._mock_response(200, page2, headers={"Link": ""}),
        ]
        mocker.patch("backend.services.github_service.requests.Session", return_value=mock_session)

        with app.app_context():
            repo = db.session.merge(sample_repository)
            gh = GitHubService()
            gh.per_page = 2

            result = IssueService(github_service=gh).collect_issues(repo)

            assert result["success"] is True
            assert result["data"]["fetched"] == 3
            assert result["data"]["newly_saved"] == 2
            assert result["data"]["pull_requests_excluded"] == 1
            assert mock_session.get.call_count == 2
            assert Issue.query.filter_by(repository_id=repo.id).count() == 2


class TestExistingIssueDatabaseCompatibility:
    """Existing SQLite issues table must be migrated safely."""

    def test_app_startup_migrates_legacy_issues_table(self, tmp_path, monkeypatch):
        """create_app runs ALTER TABLE to add new nullable columns to an existing issues table."""
        db_file = tmp_path / "legacy_issues.db"
        conn = sqlite3.connect(db_file)
        conn.execute(
            """
            CREATE TABLE repositories (
                id INTEGER PRIMARY KEY,
                owner VARCHAR(255) NOT NULL,
                name VARCHAR(255) NOT NULL
            )
            """
        )
        conn.execute("INSERT INTO repositories (id, owner, name) VALUES (1, 'old', 'repo')")
        conn.execute(
            """
            CREATE TABLE issues (
                id INTEGER PRIMARY KEY,
                repository_id INTEGER NOT NULL,
                issue_number INTEGER NOT NULL,
                title TEXT,
                state VARCHAR(30),
                author_username VARCHAR(255),
                created_at VARCHAR(50),
                updated_at VARCHAR(50),
                closed_at VARCHAR(50),
                comments INTEGER DEFAULT 0,
                CONSTRAINT uq_issue_repo_number UNIQUE (repository_id, issue_number)
            )
            """
        )
        conn.execute(
            "INSERT INTO issues (repository_id, issue_number, title, state, comments) "
            "VALUES (1, 99, 'Legacy issue', 'open', 3)"
        )
        conn.commit()
        conn.close()

        url = "sqlite:///" + str(db_file)
        monkeypatch.setenv("DATABASE_URL", url)
        monkeypatch.setattr(Config, "DATABASE_URL", url)

        application = create_app()
        with application.app_context():
            info = db.session.execute(text("PRAGMA table_info(issues)")).all()
            cols = {row[1] for row in info}
            assert {"github_id", "body", "labels_json", "url"} <= cols

            legacy = Issue.query.filter_by(repository_id=1, issue_number=99).one()
            assert legacy.title == "Legacy issue"
            assert legacy.comments == 3
            assert legacy.github_id is None
            assert legacy.to_dict()["labels"] == []

            # Migration idempotency check
            run_migrations(db)
            db.session.remove()


class TestIssueEndpoint:
    """Tests for GET /api/repositories/<owner>/<repo>/issues."""

    def test_get_issues_returns_ordered_issues(self, app, client, sample_repository):
        with app.app_context():
            repo = db.session.merge(sample_repository)
            db.session.add_all([
                Issue(repository_id=repo.id, issue_number=1, title="First", state="closed", labels_json='["bug"]'),
                Issue(repository_id=repo.id, issue_number=5, title="Latest", state="open", labels_json='["docs"]'),
            ])
            db.session.commit()

        resp = client.get("/api/repositories/testowner/testrepo/issues")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["success"] is True
        assert body["count"] == 2
        assert [item["issue_number"] for item in body["data"]] == [5, 1]
        assert body["data"][0]["labels"] == ["docs"]

    def test_get_issues_empty_repo(self, app, client, sample_repository):
        resp = client.get("/api/repositories/testowner/testrepo/issues")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body == {"success": True, "count": 0, "data": []}

    def test_get_issues_nonexistent_repo(self, app, client):
        resp = client.get("/api/repositories/ghost/missing/issues")
        assert resp.status_code == 404
        assert resp.get_json()["success"] is False


class TestIssueAnalysisIntegration:
    """RepositoryService.analyze_repository() integration with IssueService."""

    @staticmethod
    def _metadata():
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
                "open_issues": 1,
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

    def test_repeated_analysis_collects_and_updates_issues(self, app, mock_github_service):
        with app.app_context():
            mock_github_service.get_repository.return_value = self._metadata()
            mock_github_service.get_languages.return_value = {"success": True, "data": {"Python": 100}}
            mock_github_service.get_commits.return_value = make_success({"data": [], "warning": None})
            mock_github_service.get_contributors.return_value = make_success({"data": [], "warning": None})
            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    make_issue(1, title="Bug", state="open", comments=1),
                    make_issue(2, title="PR", is_pr=True),
                ],
                "warning": None,
            })

            service = RepositoryService(github_service=mock_github_service)
            first = service.analyze_repository("https://github.com/testowner/testrepo")
            assert first["success"] is True

            repo = Repository.query.filter_by(owner="testowner", name="testrepo").one()
            assert Issue.query.filter_by(repository_id=repo.id).count() == 1

            mock_github_service.get_issues.return_value = make_success({
                "data": [
                    make_issue(1, title="Bug", state="closed", comments=4, closed_at="2024-04-01T00:00:00Z"),
                ],
                "warning": None,
            })
            second = service.analyze_repository("https://github.com/testowner/testrepo")
            assert second["success"] is True
            assert Issue.query.filter_by(repository_id=repo.id).count() == 1
            issue = Issue.query.filter_by(repository_id=repo.id, issue_number=1).one()
            assert issue.state == "closed"
            assert issue.comments == 4

    def test_issue_api_failure_does_not_fail_analysis(self, app, mock_github_service):
        with app.app_context():
            mock_github_service.get_repository.return_value = self._metadata()
            mock_github_service.get_languages.return_value = {"success": True, "data": {"Python": 100}}
            mock_github_service.get_commits.return_value = make_success({"data": [], "warning": None})
            mock_github_service.get_contributors.return_value = make_success({"data": [], "warning": None})
            mock_github_service.get_issues.return_value = {
                "success": False,
                "error": "GitHub API rate limit reached",
            }

            result = RepositoryService(
                github_service=mock_github_service
            ).analyze_repository("https://github.com/testowner/testrepo")

            assert result["success"] is True
            assert Repository.query.filter_by(owner="testowner", name="testrepo").count() == 1
            assert Issue.query.count() == 0
