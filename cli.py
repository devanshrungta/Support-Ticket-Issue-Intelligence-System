#!/usr/bin/env python3
"""
cli.py — Management commands for the Signal system.

Usage:
  python cli.py init          # Create DB tables and seed clusters
  python cli.py ingest <csv>  # Ingest CSV, cluster, compute trends
  python cli.py analyze       # Re-cluster + re-trend (no CSV needed)
  python cli.py runserver     # Start Flask dev server on port 5000
"""

import sys
import os

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'help'

    from app import create_app
    app = create_app()

    if cmd == 'init':
        with app.app_context():
            from extensions import db
            from analysis.engine import seed_clusters
            db.create_all()
            seed_clusters()
            print('[signal] Database initialised and clusters seeded.')

    elif cmd == 'ingest':
        csv_path = sys.argv[2] if len(sys.argv) > 2 else None
        max_rows = int(sys.argv[3]) if len(sys.argv) > 3 else 10_00_000
        if not csv_path:
            print('Usage: python cli.py ingest <csv_path> [max_rows]')
            sys.exit(1)
        with app.app_context():
            from analysis.engine import run_analysis_pipeline
            run = run_analysis_pipeline(csv_path=csv_path, max_rows=max_rows)
            print(f'[signal] Pipeline complete. Status={run.status} '
                  f'processed={run.tickets_processed} new={run.tickets_new}')

    elif cmd == 'analyze':
        with app.app_context():
            from analysis.engine import run_analysis_pipeline
            run = run_analysis_pipeline(csv_path=None)
            print(f'[signal] Re-analysis complete. Status={run.status}')

    elif cmd == 'runserver':
        port = int(sys.argv[2]) if len(sys.argv) > 2 else 5000
        # Ensure DB exists before starting
        with app.app_context():
            from extensions import db
            from analysis.engine import seed_clusters
            db.create_all()
            seed_clusters()
        app.run(debug=True, port=port)

    else:
        print(__doc__)


if __name__ == '__main__':
    main()