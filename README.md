# Signal — Support Ticket Issue Intelligence System

A Flask-based web application that ingests customer support tickets, clusters
them into recurring issue groups, and detects emerging trends over time.

---

## Project Structure

```
support-ticket-system/
├── app.py               # Flask application factory
├── cli.py               # Management CLI (init / ingest / analyze / runserver)
├── extensions.py        # SQLAlchemy singleton
├── models.py            # DB models: Ticket, IssueCluster, TrendSnapshot, TrendSummary, IngestionRun
├── routes.py            # Flask blueprints (main + api)
├── requirements.txt
├── analysis/
│   ├── __init__.py
│   └── engine.py        # Clustering + trend detection pipeline
├── static/
│   ├── css/main.css
│   └── js/
│       ├── main.js
│       └── dashboard.js
└── templates/
    ├── base.html
    ├── dashboard.html
    ├── cluster_detail.html
    └── ingest.html
```

---

## Setup

### 1. Install dependencies

```bash
pip install -r requirements.txt
```

### 2. Download the dataset

Download the Kaggle dataset:
https://www.kaggle.com/datasets/suraj520/customer-support-ticket-dataset

Save the CSV file somewhere accessible, e.g.:
```
/path/to/customer_support_tickets.csv
```

### 3. Initialise the database

```bash
python cli.py init
```

This creates `instance/support_tickets.db` (SQLite) and seeds 12 default
issue clusters.

### 4. Ingest tickets

```bash
python cli.py ingest /path/to/customer_support_tickets.csv 5000
```

Arguments: `csv_path` (required), `max_rows` (optional, default 5000).

This will:
1. Parse and insert new tickets
2. Assign each ticket to its best-matching cluster (keyword overlap scoring)
3. Take a trend snapshot (counts per cluster in the last 24 h)
4. Compute trend direction (increasing / decreasing / stable / new)

### 5. Start the server

```bash
python cli.py runserver
# or
python app.py
```

Open http://localhost:5000 in your browser.

---

## Usage

### Dashboard (`/`)
- Overview stats: total tickets, active clusters, increasing issues
- Cluster list ranked by ticket count with trend indicators
- Click any cluster to see example tickets and trend data in the right panel
- Emerging issues alert strip for clusters with rapidly increasing tickets
- Category and priority breakdown charts
- Auto-refreshes stats every 60 seconds

### Ingest Page (`/ingest`)
- Enter CSV path and max rows, click "Run Ingestion Pipeline"
- Full run history with status, timing, and ticket counts

### Cluster Detail (`/cluster/<id>`)
- Full ticket table with pagination
- Volume history sparkline
- Priority breakdown
- All associated tickets with subject, description, type, priority, status

### Re-Analyze
- Topbar button: re-runs clustering + trend detection on existing tickets
- Useful after adding new clusters or changing keyword definitions

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/dashboard-stats` | Full dashboard data as JSON |
| GET | `/api/clusters` | All clusters with counts + trends |
| GET | `/api/clusters/<id>` | Single cluster with example tickets |
| GET | `/api/clusters/<id>/tickets` | Paginated ticket list for cluster |
| GET | `/api/trends` | All trend summaries |
| GET | `/api/ingest-runs` | Recent ingestion run history |
| POST | `/api/run-analysis` | Trigger re-analysis |
| GET | `/api/stats/summary` | Quick header stats |

---

## How Clustering Works

Clustering is done with a zero-dependency keyword-overlap scorer:

1. Each `IssueCluster` has a `keywords` field (comma-separated terms).
2. For each ticket, we tokenize `subject + description + type` (lowercased,
   stopwords removed).
3. We compute `score = keyword_hits / total_cluster_keywords` for every cluster.
4. The ticket is assigned to the cluster with the highest score above 0.10.
5. Multi-word phrases (e.g. "lost connection") are matched by checking all
   tokens of the phrase are present in the ticket tokens.

This is interpretable, fast, and requires no external ML libraries.

## How Trend Detection Works

1. Each analysis run takes a **TrendSnapshot**: count of tickets per cluster
   ingested in the past 24 hours.
2. We compare the two most recent snapshots per cluster:
   - `pct_change = (current - previous) / previous * 100`
   - `>= +20%`  → **increasing** ⬆
   - `<= -20%`  → **decreasing** ⬇
   - Otherwise  → **stable** →
   - No previous data, but current > 0 → **new** ★
3. Results are stored in `TrendSummary` (one row per cluster, upserted).

---

## Extending

- **Add new clusters**: Edit `SEED_CLUSTERS` in `analysis/engine.py`
  and re-run `python cli.py init`.
- **Adjust sensitivity**: Change `MATCH_THRESHOLD` (clustering) or
  `TREND_INCREASE_THRESH` / `TREND_DECREASE_THRESH` (trends).
- **Scheduled ingestion**: Add a cron job or APScheduler call to
  `run_analysis_pipeline()` on your desired cadence.

## Claude and Youtube

- **Video Walkthrough**: Youtube link explaining my approach [Link](https://youtu.be/kLBfEA-dSGI).
- **Claude**: Claude chat link [Link](https://claude.ai/share/19389109-0251-4eda-92b4-cd5c0ab1dad6). 
