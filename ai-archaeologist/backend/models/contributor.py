"""
models/contributor.py — Contributor Database Model
====================================================
Purpose:
    Defines the 'contributors' table in SQLite.
    Each row represents one contributor to a repository, as reported
    by the GitHub REST API's /repos/{owner}/{repo}/contributors endpoint.

Idempotency:
    The combination of (repository_id, username) is unique.
    If the same contributor is encountered again during a re-analysis,
    we update the existing row (e.g. their contributions count may change).

Student note — why store contributors?
    Contributors are the people behind the code.  Later phases will use
    this data to:
        - Identify who the main maintainers are
        - Detect when key contributors stop contributing
        - Correlate contributor drop-off with repository inactivity
        - Distinguish human contributors from bots (Dependabot, etc.)

Design:
    A contributor is scoped to a repository — the same GitHub user can
    appear as a contributor to multiple repositories, so each row is
    a (repository, user) pair.  The github_id field is the numeric ID
    GitHub assigns to every account; it never changes even if the user
    renames their account.
"""

from backend.models import db


class Contributor(db.Model):
    """
    Represents a single contributor to a GitHub repository.

    Table name: contributors
    Primary key: id (auto-incrementing integer)
    Unique: (repository_id, username)
    """

    __tablename__ = "contributors"

    id = db.Column(db.Integer, primary_key=True)

    # Foreign key — links this contributor to its repository
    repository_id = db.Column(
        db.Integer,
        db.ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )

    # ------------------------------------------------------------------
    # Contributor identity
    # ------------------------------------------------------------------

    # GitHub username (e.g. "torvalds") — required for de-duplication
    username = db.Column(db.String(255), nullable=False)

    # GitHub's internal numeric user ID (stable even if username changes)
    github_id = db.Column(db.Integer, nullable=True)

    # ------------------------------------------------------------------
    # Profile information
    # ------------------------------------------------------------------

    # URL to the contributor's avatar image on GitHub
    avatar_url = db.Column(db.String(512), nullable=True)

    # URL to the contributor's profile page (e.g. "https://github.com/torvalds")
    profile_url = db.Column(db.String(512), nullable=True)

    # ------------------------------------------------------------------
    # Contribution data
    # ------------------------------------------------------------------

    # Total number of commits to this repository by this contributor
    contributions = db.Column(db.Integer, default=0, nullable=False)

    # Type of contributor — "User", "Bot", or "Anonymous"
    contributor_type = db.Column(db.String(50), nullable=True)

    # ------------------------------------------------------------------
    # Unique constraint — prevents duplicate (repo, user) pairs
    # ------------------------------------------------------------------
    __table_args__ = (
        db.UniqueConstraint(
            "repository_id", "username",
            name="uq_contributor_repo_username",
        ),
    )

    # Relationship back to the parent repository
    repository = db.relationship("Repository", back_populates="contributors")

    def __repr__(self):
        return f"<Contributor {self.username} in repo {self.repository_id}>"

    def to_dict(self):
        """
        Convert the model to a plain Python dictionary for JSON responses.
        """
        return {
            "id": self.id,
            "repository_id": self.repository_id,
            "username": self.username,
            "github_id": self.github_id,
            "avatar_url": self.avatar_url,
            "profile_url": self.profile_url,
            "contributions": self.contributions,
            "contributor_type": self.contributor_type,
        }
