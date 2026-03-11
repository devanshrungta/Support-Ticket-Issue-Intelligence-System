"""
routes.py
---------
Flask blueprints:
  main_bp  – Jinja-rendered HTML pages
  api_bp   – JSON API consumed by dashboard JS for live updates
"""

import os
from datetime import datetime, timedelta

from flask import (
    Blueprint, render_template, request, jsonify,
    redirect, url_for, flash, current_app
)
from sqlalchemy import func

from extensions import db
from models import Ticket, IssueCluster, TrendSnapshot, TrendSummary, IngestionRun
from analysis.engine import run_analysis_pipeline, seed_clusters

main_bp = Blueprint('main', __name__)
api_bp = Blueprint('api', __name__)


# ---------------------------------------------------------------------------
# Helper: build dashboard stats dict
# ---------------------------------------------------------------------------

def _build_dashboard_data():
    """Compile all stats needed to render the dashboard."""

    # --- Cluster list sorted by ticket count descending ---
    clusters = IssueCluster.query.all()
    cluster_data = []
    for c in clusters:
        count = c.ticket_count()
        ts = TrendSummary.query.filter_by(cluster_id=c.id).first()
        cluster_data.append({
            'id': c.id,
            'name': c.name,
            'category': c.category,
            'description': c.description,
            'ticket_count': count,
            'trend': ts.trend if ts else 'stable',
            'pct_change': round(ts.pct_change, 1) if ts else 0.0,
            'previous_count': ts.previous_count if ts else 0,
            'current_count': ts.current_count if ts else 0,
        })
    cluster_data.sort(key=lambda x: x['ticket_count'], reverse=True)

    # --- Overall stats ---
    total_tickets = Ticket.query.count()
    unassigned = Ticket.query.filter(Ticket.cluster_id.is_(None)).count()
    active_clusters = sum(1 for c in cluster_data if c['ticket_count'] > 0)
    increasing = sum(1 for c in cluster_data if c['trend'] == 'increasing')

    # --- Last run info ---
    last_run = (
        IngestionRun.query
        .filter_by(status='completed')
        .order_by(IngestionRun.finished_at.desc())
        .first()
    )

    # --- Trend breakdown counts ---
    trend_counts = {
        'increasing': sum(1 for c in cluster_data if c['trend'] == 'increasing'),
        'decreasing': sum(1 for c in cluster_data if c['trend'] == 'decreasing'),
        'stable': sum(1 for c in cluster_data if c['trend'] == 'stable'),
        'new': sum(1 for c in cluster_data if c['trend'] == 'new'),
    }

    # --- Category breakdown ---
    category_map = {}
    for c in cluster_data:
        cat = c['category'] or 'Other'
        category_map.setdefault(cat, 0)
        category_map[cat] += c['ticket_count']
    categories = sorted(category_map.items(), key=lambda x: x[1], reverse=True)

    # --- Ticket type breakdown ---
    type_rows = (
        db.session.query(Ticket.ticket_type, func.count(Ticket.id))
        .filter(Ticket.ticket_type.isnot(None))
        .group_by(Ticket.ticket_type)
        .order_by(func.count(Ticket.id).desc())
        .limit(10)
        .all()
    )
    ticket_types = [{'type': r[0], 'count': r[1]} for r in type_rows]

    # --- Priority breakdown ---
    priority_rows = (
        db.session.query(Ticket.ticket_priority, func.count(Ticket.id))
        .filter(Ticket.ticket_priority.isnot(None))
        .group_by(Ticket.ticket_priority)
        .order_by(func.count(Ticket.id).desc())
        .all()
    )
    priorities = [{'priority': r[0], 'count': r[1]} for r in priority_rows]

    # --- Recent 5 ingestion runs ---
    recent_runs = (
        IngestionRun.query
        .order_by(IngestionRun.started_at.desc())
        .limit(5)
        .all()
    )

    return {
        'clusters': cluster_data,
        'total_tickets': total_tickets,
        'unassigned_tickets': unassigned,
        'active_clusters': active_clusters,
        'increasing_issues': increasing,
        'trend_counts': trend_counts,
        'categories': categories,
        'ticket_types': ticket_types,
        'priorities': priorities,
        'last_run': last_run,
        'recent_runs': [r.to_dict() for r in recent_runs],
        'now': datetime.utcnow(),
    }


# ---------------------------------------------------------------------------
# Main routes (Jinja templates)
# ---------------------------------------------------------------------------

@main_bp.route('/')
def index():
    """Main dashboard page."""
    data = _build_dashboard_data()
    return render_template('dashboard.html', **data)


@main_bp.route('/cluster/<int:cluster_id>')
def cluster_detail(cluster_id):
    """Detailed view of a single cluster with its tickets and trend chart."""
    cluster = IssueCluster.query.get_or_404(cluster_id)
    ts = TrendSummary.query.filter_by(cluster_id=cluster_id).first()

    page = request.args.get('page', 1, type=int)
    per_page = 20
    tickets_paginated = (
        Ticket.query
        .filter_by(cluster_id=cluster_id)
        .order_by(Ticket.ingested_at.desc())
        .paginate(page=page, per_page=per_page, error_out=False)
    )

    # Trend history for sparkline (last 10 snapshots)
    snapshots = (
        TrendSnapshot.query
        .filter_by(cluster_id=cluster_id)
        .order_by(TrendSnapshot.captured_at.asc())
        .limit(10)
        .all()
    )
    sparkline = [{'label': s.window_label, 'count': s.ticket_count} for s in snapshots]

    # Priority distribution within cluster
    priority_rows = (
        db.session.query(Ticket.ticket_priority, func.count(Ticket.id))
        .filter(Ticket.cluster_id == cluster_id)
        .filter(Ticket.ticket_priority.isnot(None))
        .group_by(Ticket.ticket_priority)
        .all()
    )

    return render_template(
        'cluster_detail.html',
        cluster=cluster,
        trend_summary=ts,
        tickets=tickets_paginated,
        sparkline=sparkline,
        priority_rows=priority_rows,
    )


@main_bp.route('/ingest', methods=['GET', 'POST'])
def ingest():
    """Manual ingestion trigger page."""
    if request.method == 'POST':
        csv_path = request.form.get('csv_path', '').strip()
        max_rows = int(request.form.get('max_rows', 5000))

        if not csv_path:
            flash('Please provide a CSV file path.', 'error')
            return redirect(url_for('main.ingest'))

        if not os.path.exists(csv_path):
            flash(f'File not found: {csv_path}', 'error')
            return redirect(url_for('main.ingest'))

        try:
            run = run_analysis_pipeline(csv_path=csv_path, max_rows=max_rows)
            flash(
                f'Analysis complete. Processed {run.tickets_processed} tickets, '
                f'{run.tickets_new} new.', 'success'
            )
        except Exception as e:
            flash(f'Pipeline error: {str(e)}', 'error')

        return redirect(url_for('main.index'))

    # GET: show form + last few runs
    recent_runs = (
        IngestionRun.query
        .order_by(IngestionRun.started_at.desc())
        .limit(10)
        .all()
    )
    return render_template('ingest.html', recent_runs=recent_runs)


@main_bp.route('/re-analyze', methods=['POST'])
def re_analyze():
    """Re-run clustering + trend detection on already-ingested tickets (no CSV)."""
    try:
        run = run_analysis_pipeline(csv_path=None)
        flash('Re-analysis complete. Clusters and trends updated.', 'success')
    except Exception as e:
        flash(f'Re-analysis error: {str(e)}', 'error')
    return redirect(url_for('main.index'))


# ---------------------------------------------------------------------------
# API routes (JSON)
# ---------------------------------------------------------------------------

@api_bp.route('/dashboard-stats')
def dashboard_stats():
    """Return full dashboard data as JSON (used for polling/refresh)."""
    data = _build_dashboard_data()
    # Convert datetime objects to strings for JSON serialisation
    data['now'] = data['now'].isoformat()
    data['last_run'] = data['last_run'].to_dict() if data['last_run'] else None
    return jsonify(data)


@api_bp.route('/clusters')
def clusters():
    """Return all clusters with counts and trend info."""
    clusters = IssueCluster.query.all()
    result = []
    for c in clusters:
        d = c.to_dict()
        ts = TrendSummary.query.filter_by(cluster_id=c.id).first()
        d['trend'] = ts.trend if ts else 'stable'
        d['pct_change'] = round(ts.pct_change, 1) if ts else 0.0
        result.append(d)
    result.sort(key=lambda x: x['ticket_count'], reverse=True)
    return jsonify(result)


@api_bp.route('/clusters/<int:cluster_id>')
def cluster_json(cluster_id):
    """Return single cluster detail with example tickets."""
    cluster = IssueCluster.query.get_or_404(cluster_id)
    data = cluster.to_dict(include_examples=True)
    ts = TrendSummary.query.filter_by(cluster_id=cluster_id).first()
    data['trend'] = ts.trend if ts else 'stable'
    data['pct_change'] = round(ts.pct_change, 1) if ts else 0.0
    data['previous_count'] = ts.previous_count if ts else 0
    data['current_count'] = ts.current_count if ts else 0
    return jsonify(data)


@api_bp.route('/clusters/<int:cluster_id>/tickets')
def cluster_tickets(cluster_id):
    """Paginated ticket list for a cluster."""
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    pagination = (
        Ticket.query
        .filter_by(cluster_id=cluster_id)
        .order_by(Ticket.ingested_at.desc())
        .paginate(page=page, per_page=per_page, error_out=False)
    )
    return jsonify({
        'tickets': [t.to_dict() for t in pagination.items],
        'total': pagination.total,
        'page': pagination.page,
        'pages': pagination.pages,
    })


@api_bp.route('/trends')
def trends():
    """Return all trend summaries sorted by pct_change descending."""
    summaries = TrendSummary.query.all()
    result = [s.to_dict() for s in summaries]
    result.sort(key=lambda x: x['pct_change'], reverse=True)
    return jsonify(result)


@api_bp.route('/ingest-runs')
def ingest_runs():
    """Return recent ingestion run history."""
    runs = (
        IngestionRun.query
        .order_by(IngestionRun.started_at.desc())
        .limit(20)
        .all()
    )
    return jsonify([r.to_dict() for r in runs])


@api_bp.route('/run-analysis', methods=['POST'])
def run_analysis():
    """API endpoint to trigger a re-analysis (no ingestion)."""
    try:
        run = run_analysis_pipeline(csv_path=None)
        return jsonify({'status': 'ok', 'run': run.to_dict()})
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@api_bp.route('/stats/summary')
def stats_summary():
    """Quick summary stats for the header bar."""
    total_tickets = Ticket.query.count()
    active_clusters = (
        db.session.query(func.count(func.distinct(Ticket.cluster_id)))
        .filter(Ticket.cluster_id.isnot(None))
        .scalar()
    )
    increasing = TrendSummary.query.filter_by(trend='increasing').count()
    last_run = (
        IngestionRun.query
        .filter_by(status='completed')
        .order_by(IngestionRun.finished_at.desc())
        .first()
    )
    return jsonify({
        'total_tickets': total_tickets,
        'active_clusters': active_clusters,
        'increasing_issues': increasing,
        'last_run_at': last_run.finished_at.isoformat() if last_run else None,
    })
