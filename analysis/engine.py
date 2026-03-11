"""
analysis/engine.py
------------------
The core intelligence layer of the Support Ticket Issue Intelligence System.

Pipeline:
  1. Load unprocessed tickets from the DB
  2. For each ticket, compute a keyword-weighted score against each known cluster
  3. Assign the ticket to its best-matching cluster (if score >= threshold)
  4. If no cluster matches, the ticket remains unclustered (cluster_id = None)
  5. After assignment, take a TrendSnapshot for every cluster
  6. Recompute TrendSummary for every cluster from the last two snapshots
  7. Record the IngestionRun

Clustering approach
-------------------
We use a lightweight, interpretable keyword-matching strategy that does NOT
require any ML library (no sklearn, no numpy). This keeps the system dependency-
light while still producing meaningful clusters.

Each IssueCluster has a `keywords` field (comma-separated). We tokenize both
the ticket subject + description and the cluster keywords, then compute a
simple term-frequency overlap score:

    score = number_of_keyword_hits / total_cluster_keywords

A ticket is assigned to the cluster with the highest score above a threshold
(MATCH_THRESHOLD = 0.15 by default). This is equivalent to a very fast,
zero-dependency, interpretable nearest-centroid classifier.

Trend detection
---------------
We maintain a rolling window of 24 hours.  Each analysis run:
  - Counts tickets per cluster in the last 24 h (current window)
  - Counts tickets per cluster in the preceding 24 h (previous window)
  - Computes % change and assigns trend direction:
        pct_change > 20%   → "increasing"
        pct_change < -20%  → "decreasing"
        otherwise          → "stable"
  - If previous_count == 0 and current_count > 0 → "new"
"""

import re
import csv
import os
import io
from datetime import datetime, timedelta, date

from extensions import db
from models import Ticket, IssueCluster, TrendSnapshot, TrendSummary, IngestionRun

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MATCH_THRESHOLD = 0.10      # Minimum keyword overlap to assign a cluster
TREND_INCREASE_THRESH = 20  # % change to call "increasing"
TREND_DECREASE_THRESH = -20 # % change to call "decreasing"
TREND_WINDOW_HOURS = 24     # Hours per trend window

# ---------------------------------------------------------------------------
# Seed cluster definitions
# Each entry: (name, category, description, keywords_list)
# ---------------------------------------------------------------------------

SEED_CLUSTERS = [
    (
        "Network Connectivity Problems",
        "Technical",
        "Issues related to network drops, connection failures, and VPN problems.",
        ["network", "connectivity", "connection", "disconnect", "wifi", "internet",
         "vpn", "timeout", "latency", "packet", "bandwidth", "offline", "reconnect",
         "unstable", "drops", "lost connection", "cannot connect", "no internet"]
    ),
    (
        "Application Crashes & Errors",
        "Technical",
        "Software crashes, unexpected errors, bugs, and application failures.",
        ["crash", "error", "bug", "freeze", "hang", "unresponsive", "exception",
         "fault", "broken", "glitch", "not working", "stopped working", "failure",
         "runtime", "application error", "app crash", "software crash", "blue screen",
         "not loading", "black screen"]
    ),
    (
        "Login & Authentication Issues",
        "Account",
        "Problems with signing in, passwords, two-factor authentication, and account access.",
        ["login", "password", "sign in", "authentication", "2fa", "two factor",
         "locked out", "access denied", "forgot password", "reset password",
         "unauthorized", "credentials", "otp", "verification", "account access",
         "cannot login", "invalid password", "session expired"]
    ),
    (
        "Billing & Payment Discrepancies",
        "Billing",
        "Wrong charges, refund requests, invoice errors, and subscription billing problems.",
        ["billing", "payment", "charge", "invoice", "refund", "overcharged",
         "subscription", "fee", "transaction", "credit card", "debit", "receipt",
         "overpayment", "duplicate charge", "billing error", "wrong amount",
         "price", "cost", "discount", "promo code", "coupon"]
    ),
    (
        "Account & Profile Management",
        "Account",
        "Requests to update account details, delete accounts, or manage user profiles.",
        ["account", "profile", "settings", "update", "change email", "username",
         "delete account", "cancel", "personal information", "data", "preferences",
         "notification", "privacy", "gdpr", "unsubscribe", "close account"]
    ),
    (
        "Performance & Slow Response",
        "Technical",
        "System slowness, high latency, timeouts, and degraded performance.",
        ["slow", "performance", "lag", "latency", "timeout", "loading", "speed",
         "response time", "delays", "buffering", "sluggish", "not responding",
         "takes too long", "high cpu", "memory", "resource"]
    ),
    (
        "Data Loss & Sync Issues",
        "Technical",
        "Missing data, synchronization failures, backup problems, and file loss.",
        ["data loss", "missing data", "sync", "synchronization", "backup",
         "restore", "file missing", "deleted", "lost", "not saving", "overwritten",
         "cloud sync", "corrupt", "rollback", "version", "file not found"]
    ),
    (
        "Installation & Setup Problems",
        "Technical",
        "Difficulties installing, configuring, or setting up the product for the first time.",
        ["install", "setup", "configuration", "configure", "deployment", "onboarding",
         "getting started", "activation", "license", "update", "upgrade", "patch",
         "download", "cannot install", "setup wizard", "initial setup"]
    ),
    (
        "Feature Requests & Feedback",
        "Product",
        "Users requesting new features, improvements, or providing general product feedback.",
        ["feature request", "suggestion", "feedback", "improvement", "enhancement",
         "wishlist", "missing feature", "would like", "please add", "consider adding",
         "future version", "roadmap", "nice to have", "idea"]
    ),
    (
        "Third-Party Integration Issues",
        "Technical",
        "Problems connecting or syncing with external tools, APIs, or partner services.",
        ["integration", "api", "webhook", "third party", "plugin", "extension",
         "connector", "oauth", "saml", "sso", "sync with", "zapier", "salesforce",
         "slack integration", "microsoft", "google", "import", "export"]
    ),
    (
        "Hardware & Device Problems",
        "Hardware",
        "Issues related to physical devices, peripherals, firmware, or hardware failures.",
        ["hardware", "device", "printer", "scanner", "keyboard", "mouse", "monitor",
         "firmware", "driver", "usb", "bluetooth", "peripheral", "not detected",
         "headset", "camera", "microphone", "sensor", "not recognized"]
    ),
    (
        "Email & Notification Failures",
        "Communication",
        "Missing emails, notification delivery failures, and communication channel problems.",
        ["email", "notification", "alert", "sms", "not receiving", "inbox",
         "spam", "delivery", "bounce", "missed alert", "push notification",
         "not notified", "confirmation email", "no email received", "message not sent"]
    ),
]

# ---------------------------------------------------------------------------
# Tokenization helpers
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "i", "me", "my", "we", "our", "you", "your", "he", "she", "it", "they",
    "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
    "do", "does", "did", "will", "would", "shall", "should", "may", "might",
    "must", "can", "could", "a", "an", "the", "and", "or", "but", "if", "in",
    "on", "at", "to", "for", "of", "with", "by", "from", "about", "as", "into",
    "through", "during", "this", "that", "these", "those", "there", "here",
    "when", "where", "which", "who", "how", "all", "both", "each", "any",
    "not", "no", "nor", "so", "yet", "just", "get", "got", "also", "very",
    "its", "than", "then", "up", "out", "more", "most", "other", "than",
    "after", "before", "again", "now", "while", "still", "between",
}


def tokenize(text: str) -> list[str]:
    """Lowercase, remove punctuation, split on whitespace, remove stopwords."""
    if not text:
        return []
    text = text.lower()
    text = re.sub(r'[^a-z0-9\s]', ' ', text)
    tokens = text.split()
    return [t for t in tokens if t not in _STOPWORDS and len(t) > 1]


def compute_score(ticket_tokens: set[str], keywords: list[str]) -> float:
    """
    Score = fraction of cluster keywords (or keyword phrases) present in the
    ticket token set.

    Multi-word keywords are matched as substrings in the raw (lowercased) text
    to keep things simple and dependency-free.
    """
    if not keywords:
        return 0.0
    hits = 0
    for kw in keywords:
        kw = kw.strip().lower()
        if ' ' in kw:
            # Phrase match: check single tokens contain all words of the phrase
            phrase_tokens = kw.split()
            if all(pt in ticket_tokens for pt in phrase_tokens):
                hits += 1
        else:
            if kw in ticket_tokens:
                hits += 1
    return hits / len(keywords)


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------

def seed_clusters():
    """Ensure default clusters exist in the DB. Idempotent."""
    for name, category, description, keywords in SEED_CLUSTERS:
        existing = IssueCluster.query.filter_by(name=name).first()
        if not existing:
            cluster = IssueCluster(
                name=name,
                category=category,
                description=description,
                keywords=','.join(keywords),
            )
            db.session.add(cluster)
    db.session.commit()


# ---------------------------------------------------------------------------
# CSV ingestion
# ---------------------------------------------------------------------------

def ingest_csv(filepath: str, max_rows: int = 10_00_000) -> dict:
    """
    Parse the Kaggle CSV and insert new tickets into the DB.
    Returns stats: {processed, new, skipped}

    Expected CSV columns (case-insensitive, extra columns tolerated):
        Ticket ID, Customer Name, Customer Email, Customer Age, Customer Gender,
        Product Purchased, Date of Purchase, Ticket Type, Ticket Subject,
        Ticket Description, Ticket Status, Ticket Priority, Ticket Channel,
        First Response Time, Time to Resolution, Customer Satisfaction Rating
    """
    stats = {'processed': 0, 'new': 0, 'skipped': 0}

    with open(filepath, newline='', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        # Normalise column names: lowercase + strip spaces
        reader.fieldnames = [h.strip().lower().replace(' ', '_') for h in reader.fieldnames]

        for i, row in enumerate(reader):
            if i >= max_rows:
                break
            stats['processed'] += 1

            ticket_id = str(row.get('ticket_id', '')).strip()
            if not ticket_id:
                stats['skipped'] += 1
                continue

            # Skip duplicates
            if Ticket.query.filter_by(ticket_id=ticket_id).first():
                stats['skipped'] += 1
                continue

            # Parse date_of_purchase
            dop = None
            raw_dop = row.get('date_of_purchase', '').strip()
            for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y', '%d-%m-%Y'):
                try:
                    dop = datetime.strptime(raw_dop, fmt).date()
                    break
                except (ValueError, AttributeError):
                    continue

            # Parse satisfaction rating
            sat = None
            raw_sat = row.get('customer_satisfaction_rating', '').strip()
            try:
                sat = float(raw_sat) if raw_sat else None
            except ValueError:
                sat = None

            ticket = Ticket(
                ticket_id=ticket_id,
                customer_name=row.get('customer_name', '').strip() or None,
                customer_email=row.get('customer_email', '').strip() or None,
                customer_age=_safe_int(row.get('customer_age', '')),
                customer_gender=row.get('customer_gender', '').strip() or None,
                product_purchased=row.get('product_purchased', '').strip() or None,
                date_of_purchase=dop,
                ticket_type=row.get('ticket_type', '').strip() or None,
                ticket_subject=row.get('ticket_subject', '').strip() or 'No Subject',
                ticket_description=row.get('ticket_description', '').strip() or '',
                ticket_status=row.get('ticket_status', '').strip() or None,
                ticket_priority=row.get('ticket_priority', '').strip() or None,
                ticket_channel=row.get('ticket_channel', '').strip() or None,
                first_response_time=row.get('first_response_time', '').strip() or None,
                time_to_resolution=row.get('time_to_resolution', '').strip() or None,
                customer_satisfaction_rating=sat,
            )
            db.session.add(ticket)
            stats['new'] += 1

            # Batch commit every 500 rows to avoid memory bloat
            if stats['new'] % 500 == 0:
                db.session.commit()

    db.session.commit()
    return stats


def _safe_int(val: str) -> int | None:
    try:
        return int(val.strip()) if val else None
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# Clustering
# ---------------------------------------------------------------------------

def assign_clusters():
    """
    Assign or re-assign cluster_id for every ticket that currently has no cluster.
    Also re-evaluates tickets where cluster_id is None.
    """
    clusters = IssueCluster.query.all()
    cluster_keywords = {}
    for c in clusters:
        kws = [k.strip() for k in c.keywords.split(',')] if c.keywords else []
        cluster_keywords[c.id] = kws

    # Process unassigned tickets in batches
    batch_size = 200
    offset = 0
    assigned = 0

    while True:
        tickets = (
            Ticket.query
            .filter(Ticket.cluster_id.is_(None))
            .limit(batch_size)
            .offset(offset)
            .all()
        )
        if not tickets:
            break

        for ticket in tickets:
            combined_text = f"{ticket.ticket_subject} {ticket.ticket_description} {ticket.ticket_type or ''}"
            tokens = set(tokenize(combined_text))

            best_cluster_id = None
            best_score = MATCH_THRESHOLD

            for c in clusters:
                score = compute_score(tokens, cluster_keywords[c.id])
                if score > best_score:
                    best_score = score
                    best_cluster_id = c.id

            if best_cluster_id is not None:
                ticket.cluster_id = best_cluster_id
                assigned += 1

        db.session.commit()
        offset += batch_size

    return assigned


# ---------------------------------------------------------------------------
# Trend detection
# ---------------------------------------------------------------------------

def take_snapshot():
    """
    Count tickets per cluster for current and previous 24-hour windows,
    then write a TrendSnapshot row for each cluster.
    """
    now = datetime.utcnow()
    window_label = now.strftime('%Y-%m-%dT%H:00')
    current_start = now - timedelta(hours=TREND_WINDOW_HOURS)

    clusters = IssueCluster.query.all()
    for cluster in clusters:
        count = (
            Ticket.query
            .filter(Ticket.cluster_id == cluster.id)
            .filter(Ticket.ingested_at >= current_start)
            .count()
        )
        snap = TrendSnapshot(
            cluster_id=cluster.id,
            window_label=window_label,
            ticket_count=count,
        )
        db.session.add(snap)
    db.session.commit()


def compute_trends():
    """
    For each cluster, compare the latest two snapshots to compute trend direction.
    Upserts a TrendSummary row per cluster.
    """
    clusters = IssueCluster.query.all()
    for cluster in clusters:
        snapshots = (
            TrendSnapshot.query
            .filter_by(cluster_id=cluster.id)
            .order_by(TrendSnapshot.captured_at.desc())
            .limit(2)
            .all()
        )

        current_count = snapshots[0].ticket_count if len(snapshots) >= 1 else 0
        previous_count = snapshots[1].ticket_count if len(snapshots) >= 2 else 0

        # Determine trend
        if previous_count == 0 and current_count > 0:
            trend = 'new'
            pct_change = 100.0
        elif previous_count == 0:
            trend = 'stable'
            pct_change = 0.0
        else:
            pct_change = ((current_count - previous_count) / previous_count) * 100
            if pct_change >= TREND_INCREASE_THRESH:
                trend = 'increasing'
            elif pct_change <= TREND_DECREASE_THRESH:
                trend = 'decreasing'
            else:
                trend = 'stable'

        summary = TrendSummary.query.filter_by(cluster_id=cluster.id).first()
        if summary:
            summary.previous_count = previous_count
            summary.current_count = current_count
            summary.trend = trend
            summary.pct_change = pct_change
            summary.updated_at = datetime.utcnow()
        else:
            summary = TrendSummary(
                cluster_id=cluster.id,
                previous_count=previous_count,
                current_count=current_count,
                trend=trend,
                pct_change=pct_change,
            )
            db.session.add(summary)

    db.session.commit()


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------

def run_analysis_pipeline(csv_path: str | None = None, max_rows: int = 10_00_000) -> IngestionRun:
    """
    Orchestrates the full pipeline:
      seed → ingest → cluster → snapshot → trends → record run
    """
    run = IngestionRun(status='running')
    db.session.add(run)
    db.session.commit()

    try:
        # 1. Seed clusters (idempotent)
        seed_clusters()

        # 2. Ingest CSV if provided
        ingest_stats = {'processed': 0, 'new': 0, 'skipped': 0}
        if csv_path and os.path.exists(csv_path):
            ingest_stats = ingest_csv(csv_path, max_rows=max_rows)

        # 3. Assign clusters to all unassigned tickets
        assign_clusters()

        # 4. Snapshot current state
        take_snapshot()

        # 5. Compute trends
        compute_trends()

        # 6. Finalise run record
        run.tickets_processed = ingest_stats['processed']
        run.tickets_new = ingest_stats['new']
        run.status = 'completed'
        run.finished_at = datetime.utcnow()
        db.session.commit()

    except Exception as exc:
        db.session.rollback()
        run.status = 'failed'
        run.error_message = str(exc)
        run.finished_at = datetime.utcnow()
        db.session.commit()
        raise

    return run
