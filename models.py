from extensions import db
from datetime import datetime


class Ticket(db.Model):
    """
    Represents a single support ticket ingested from the CSV dataset.
    Fields are mapped directly from the Kaggle customer support dataset columns.
    """
    __tablename__ = 'tickets'

    id = db.Column(db.Integer, primary_key=True)

    # Core identity fields from dataset
    ticket_id = db.Column(db.String(64), unique=True, nullable=False, index=True)
    customer_name = db.Column(db.String(256), nullable=True)
    customer_email = db.Column(db.String(256), nullable=True)
    customer_age = db.Column(db.Integer, nullable=True)
    customer_gender = db.Column(db.String(32), nullable=True)

    # Product and ticket metadata
    product_purchased = db.Column(db.String(256), nullable=True)
    date_of_purchase = db.Column(db.Date, nullable=True)
    ticket_type = db.Column(db.String(128), nullable=True, index=True)
    ticket_subject = db.Column(db.String(512), nullable=False)
    ticket_description = db.Column(db.Text, nullable=False)
    ticket_status = db.Column(db.String(64), nullable=True, index=True)
    ticket_priority = db.Column(db.String(64), nullable=True, index=True)
    ticket_channel = db.Column(db.String(64), nullable=True)

    # Resolution fields
    first_response_time = db.Column(db.String(64), nullable=True)
    time_to_resolution = db.Column(db.String(64), nullable=True)
    customer_satisfaction_rating = db.Column(db.Float, nullable=True)

    # Ingestion timestamp (when we processed this ticket)
    ingested_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    # The cluster this ticket belongs to (set after analysis)
    cluster_id = db.Column(db.Integer, db.ForeignKey('issue_clusters.id'), nullable=True, index=True)

    def to_dict(self):
        return {
            'id': self.id,
            'ticket_id': self.ticket_id,
            'customer_name': self.customer_name,
            'product_purchased': self.product_purchased,
            'ticket_type': self.ticket_type,
            'ticket_subject': self.ticket_subject,
            'ticket_description': self.ticket_description[:300] + '...' if self.ticket_description and len(self.ticket_description) > 300 else self.ticket_description,
            'ticket_status': self.ticket_status,
            'ticket_priority': self.ticket_priority,
            'ticket_channel': self.ticket_channel,
            'customer_satisfaction_rating': self.customer_satisfaction_rating,
            'ingested_at': self.ingested_at.isoformat() if self.ingested_at else None,
            'cluster_id': self.cluster_id,
        }


class IssueCluster(db.Model):
    """
    Represents a group of tickets that share a common underlying issue.
    Clusters are identified by the analysis pipeline using keyword-based
    similarity matching (TF-IDF style scoring + rule-based category mapping).
    """
    __tablename__ = 'issue_clusters'

    id = db.Column(db.Integer, primary_key=True)

    # Human-readable name for the cluster (e.g. "Network Connectivity Problems")
    name = db.Column(db.String(256), nullable=False, unique=True)

    # Short description of the issue pattern
    description = db.Column(db.Text, nullable=True)

    # The canonical keywords that define this cluster (comma-separated)
    keywords = db.Column(db.Text, nullable=True)

    # Category grouping (e.g. "Technical", "Billing", "Account")
    category = db.Column(db.String(128), nullable=True, index=True)

    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    last_updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    # Relationship back to tickets
    tickets = db.relationship('Ticket', backref='cluster', lazy='dynamic', foreign_keys='Ticket.cluster_id')

    def ticket_count(self):
        return self.tickets.count()

    def to_dict(self, include_examples=False):
        data = {
            'id': self.id,
            'name': self.name,
            'description': self.description,
            'keywords': self.keywords.split(',') if self.keywords else [],
            'category': self.category,
            'ticket_count': self.ticket_count(),
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'last_updated_at': self.last_updated_at.isoformat() if self.last_updated_at else None,
        }
        if include_examples:
            example_tickets = self.tickets.order_by(Ticket.ingested_at.desc()).limit(5).all()
            data['example_tickets'] = [t.to_dict() for t in example_tickets]
        return data


class TrendSnapshot(db.Model):
    """
    Periodic snapshot of how many tickets belong to each cluster.
    By comparing consecutive snapshots we can calculate trend direction:
    increasing, decreasing, or stable.

    A snapshot is taken each time the analysis pipeline runs (e.g. every hour,
    or triggered manually). Each row = one cluster at one point in time.
    """
    __tablename__ = 'trend_snapshots'

    id = db.Column(db.Integer, primary_key=True)

    cluster_id = db.Column(db.Integer, db.ForeignKey('issue_clusters.id'), nullable=False, index=True)
    cluster = db.relationship('IssueCluster', backref='snapshots')

    # The window we're measuring (e.g. last 24h, last 7d)
    window_label = db.Column(db.String(64), nullable=False)   # e.g. "2024-01-15T12:00"
    ticket_count = db.Column(db.Integer, nullable=False, default=0)

    # Snapshot timestamp
    captured_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    def to_dict(self):
        return {
            'id': self.id,
            'cluster_id': self.cluster_id,
            'cluster_name': self.cluster.name if self.cluster else None,
            'window_label': self.window_label,
            'ticket_count': self.ticket_count,
            'captured_at': self.captured_at.isoformat() if self.captured_at else None,
        }


class TrendSummary(db.Model):
    """
    Aggregated trend result per cluster.
    Computed from the last two TrendSnapshots for a cluster.
    Stores: previous_count, current_count, trend direction, % change.

    Re-computed each time the analysis pipeline runs.
    """
    __tablename__ = 'trend_summaries'

    id = db.Column(db.Integer, primary_key=True)

    cluster_id = db.Column(db.Integer, db.ForeignKey('issue_clusters.id'), nullable=False, unique=True)
    cluster = db.relationship('IssueCluster', backref=db.backref('trend_summary', uselist=False))

    previous_count = db.Column(db.Integer, default=0)
    current_count = db.Column(db.Integer, default=0)

    # "increasing" | "decreasing" | "stable" | "new"
    trend = db.Column(db.String(32), default='stable', nullable=False, index=True)

    # Percentage change: (current - previous) / previous * 100
    pct_change = db.Column(db.Float, default=0.0)

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            'cluster_id': self.cluster_id,
            'cluster_name': self.cluster.name if self.cluster else None,
            'previous_count': self.previous_count,
            'current_count': self.current_count,
            'trend': self.trend,
            'pct_change': round(self.pct_change, 1),
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
        }


class IngestionRun(db.Model):
    """
    Tracks each ingestion + analysis run.
    Useful for logging, debugging, and driving the "last updated" UI indicator.
    """
    __tablename__ = 'ingestion_runs'

    id = db.Column(db.Integer, primary_key=True)

    started_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    finished_at = db.Column(db.DateTime, nullable=True)

    # How many tickets were processed in this run
    tickets_processed = db.Column(db.Integer, default=0)
    tickets_new = db.Column(db.Integer, default=0)

    # Status: "running" | "completed" | "failed"
    status = db.Column(db.String(32), default='running', nullable=False)
    error_message = db.Column(db.Text, nullable=True)

    def to_dict(self):
        return {
            'id': self.id,
            'started_at': self.started_at.isoformat() if self.started_at else None,
            'finished_at': self.finished_at.isoformat() if self.finished_at else None,
            'tickets_processed': self.tickets_processed,
            'tickets_new': self.tickets_new,
            'status': self.status,
            'error_message': self.error_message,
        }
