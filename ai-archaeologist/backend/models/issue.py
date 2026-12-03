import json

from backend.models import db


class Issue(db.Model):
    """Represents a GitHub issue (excluding pull requests) for a repository."""

    __tablename__ = "issues"

    id = db.Column(db.Integer, primary_key=True)
    repository_id = db.Column(
        db.Integer,
        db.ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    github_id = db.Column(db.Integer, nullable=True)
    issue_number = db.Column(db.Integer, nullable=False)
    title = db.Column(db.Text, nullable=True)
    body = db.Column(db.Text, nullable=True)
    state = db.Column(db.String(30), nullable=True)
    author_username = db.Column(db.String(255), nullable=True)
    labels_json = db.Column(db.Text, nullable=True)
    url = db.Column(db.String(512), nullable=True)
    created_at = db.Column(db.String(50), nullable=True)
    updated_at = db.Column(db.String(50), nullable=True)
    closed_at = db.Column(db.String(50), nullable=True)
    comments = db.Column(db.Integer, default=0)

    __table_args__ = (
        db.UniqueConstraint(
            "repository_id", "issue_number",
            name="uq_issue_repo_number",
        ),
    )

    repository = db.relationship("Repository", back_populates="issues")

    def __repr__(self):
        return f"<Issue #{self.issue_number} in repo {self.repository_id}>"

    def to_dict(self):
        """Convert the model to a JSON-serializable dictionary."""
        labels = []
        if self.labels_json:
            try:
                parsed = json.loads(self.labels_json)
                if isinstance(parsed, list):
                    labels = parsed
            except (TypeError, ValueError):
                labels = []

        return {
            "id": self.id,
            "repository_id": self.repository_id,
            "github_id": self.github_id,
            "issue_number": self.issue_number,
            "title": self.title,
            "body": self.body,
            "state": self.state,
            "author_username": self.author_username,
            "labels": labels,
            "url": self.url,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "closed_at": self.closed_at,
            "comments": self.comments,
        }
