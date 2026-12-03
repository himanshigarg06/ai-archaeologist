# 🔍 AI Archaeologist
### Understanding the Past of Software Repositories

AI Archaeologist is a software archaeology platform designed to analyze GitHub repositories, reconstruct their development history, and identify patterns that may indicate declining maintenance or repository abandonment.

It aims to go beyond traditional repository statistics by examining commits, contributors, issues, pull requests and file-level changes to understand how a software project evolves over time.

The long-term goal is to generate evidence-based insights into the health, evolution and possible abandonment of software repositories.

---

## 🎯 Project Objectives

- Analyze GitHub repository metadata and development history.
- Collect and examine commit activity.
- Understand contributor participation and retention.
- Analyze issues and pull request patterns.
- Examine repository file structures.
- Reconstruct historical development timelines.
- Identify potential maintenance gaps and abandonment signals.
- Generate meaningful, evidence-based repository insights.

---

## ⚙️ Tech Stack

| Component | Technology |
|---|---|
| Programming Language | Python |
| Backend Framework | Flask |
| Version Control Data | GitHub REST API |
| Database | SQLite |
| ORM | SQLAlchemy |
| Testing | Pytest |
| Local Repository Analysis | GitPython (planned integration) |
| Future Intelligence Layer | Machine Learning, NLP and RAG |

---

## 🏗️ System Architecture

The project follows a modular backend architecture.

```text
AI-Archaeologist/
│
├── backend/
│   ├── models/
│   │   ├── repository.py
│   │   ├── commit.py
│   │   ├── contributor.py
│   │   ├── issue.py
│   │   ├── pull_request.py
│   │   └── repository_file.py
│   │
│   ├── services/
│   │   ├── github_service.py
│   │   ├── repository_service.py
│   │   ├── commit_service.py
│   │   ├── contributor_service.py
│   │   ├── issue_service.py
│   │   ├── pull_request_service.py
│   │   └── file_service.py
│   │
│   ├── routes/
│   │   └── repository_routes.py
│   │
│   └── utils/
│
├── tests/
├── app.py
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

*Note: This represents the intended modular structure. Some service modules are still under development.*

---

## 🚀 Current Implementation

The backend foundation includes:

- GitHub repository URL validation.
- GitHub REST API integration.
- Session-based API requests.
- Pagination and rate-limit handling.
- Repository metadata extraction.
- Repository language statistics.
- SQLite database integration.
- SQLAlchemy database models.
- Commit history collection.
- Duplicate commit prevention.
- Selective commit statistics enrichment.
- Flask application factory and route registration.
- Automated testing using Pytest.

### Development Status

| Module | Status |
|---|---|
| Repository URL Validation | Implemented |
| GitHub API Integration | Implemented |
| Repository Metadata | Implemented |
| Commit Collection | Implemented |
| Commit Enrichment | Implemented |
| Contributor Collection | In progress |
| Issue Collection | In progress |
| Pull Request Collection | Planned |
| File Analysis | Planned |
| Historical Reconstruction | Planned |
| Abandonment Intelligence | Planned |

---

## 🔌 API Endpoints

The backend currently provides the following repository endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| POST | `/api/repositories/analyze` | Analyze a GitHub repository |
| GET | `/api/repositories/<owner>/<repo>` | Retrieve repository metadata |
| GET | `/api/repositories/<owner>/<repo>/commits` | Retrieve collected commits |
| POST | `/api/repositories/<owner>/<repo>/enrich-commits` | Enrich commit statistics |

Additional endpoints for contributors, issues, pull requests and files are being developed.

---

## 💻 Getting Started

### Prerequisites

- Python 3.10 or later (use the version supported by your dependencies).
- Git.
- A GitHub account.
- A GitHub Personal Access Token.

### 1. Clone the Repository

```bash
git clone https://github.com/himanshigarg06/ai-archaeologist.git
```

### 2. Navigate to the Project

```bash
cd ai-archaeologist
```

If the application is inside a nested project directory, navigate into that directory before continuing.

### 3. Create a Virtual Environment

```bash
python -m venv .venv
```

Activate it:

**Windows**
```bash
.venv\Scripts\activate
```

**macOS / Linux**
```bash
source .venv/bin/activate
```

### 4. Install Dependencies

```bash
pip install -r requirements.txt
```

### 5. Configure Environment Variables

Create a `.env` file using `.env.example` as a reference.

Add your GitHub token using the environment variable name expected by the existing GitHub service.

Example:

```env
GITHUB_TOKEN=your_github_token
```

Never upload your actual `.env` file or expose your access token publicly.

### 6. Run the Application

Use the project's configured Flask entry point:

```bash
python app.py
```

If your local application uses a different entry point, follow its configuration.

---

## 🧪 Running Tests

The project uses Pytest for automated testing.

Run the complete test suite:

```bash
pytest -v
```

Run a specific test module:

```bash
pytest tests/test_contributor_service.py -v
```

Test coverage includes repository validation, GitHub API integration and service-level functionality as modules are implemented.

---

## 🧠 Future Development Roadmap

### Phase 1 — Repository Data Collection
- [x] Repository metadata extraction
- [x] Commit history collection
- [x] Commit statistics enrichment
- [ ] Contributor analysis
- [ ] Issue analysis
- [ ] Pull request analysis
- [ ] Repository file analysis

### Phase 2 — Historical Reconstruction
- Development timeline generation
- Commit frequency analysis
- Contributor activity patterns
- Issue resolution trends
- Pull request activity analysis
- Repository maintenance indicators

### Phase 3 — Abandonment Intelligence
- Detect declining development activity.
- Identify contributor inactivity.
- Analyze unresolved issues.
- Identify maintenance gaps.
- Correlate multiple abandonment signals.
- Generate evidence-backed explanations.

### Phase 4 — AI-Powered Insights
- NLP-based repository analysis.
- Embeddings and semantic search.
- Retrieval-Augmented Generation (RAG).
- Repository question-answering system.
- Intelligent historical summaries.

### Phase 5 — Visualization Dashboard
- Repository health overview.
- Development activity timelines.
- Contributor activity visualizations.
- Abandonment indicators.
- Interactive repository analysis reports.

---

## 🔐 Design Principles

AI Archaeologist is being developed around the following principles:

- **Evidence-based analysis:** Insights should be supported by actual repository data.
- **Modular architecture:** Each data collection and analysis component should remain independently maintainable.
- **Data integrity:** Avoid duplicate records and preserve repository-specific historical information.
- **Scalability:** Support repositories with large commit histories and multiple contributors.
- **Reliability:** Handle API failures, pagination and rate limits gracefully.
- **Transparency:** Distinguish observed patterns from inferred reasons for abandonment.

---

## 👩‍💻 Author

**Himanshi**

B.Tech Computer Science and Engineering  
AI/ML Specialization

GitHub: [@himanshigarg06](https://github.com/himanshigarg06)

---

## 📌 Project Status

AI Archaeologist is an ongoing development project.

The current focus is completing reliable GitHub data collection and backend integration before developing the historical intelligence and AI-powered analysis layers.

**The objective is not just to see what a repository contains, but to understand the story behind its development.**
