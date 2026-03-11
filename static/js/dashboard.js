/**
 * dashboard.js
 * Handles:
 *  - Cluster row selection → detail panel population via API
 *  - Category filter
 *  - Auto-polling every 60 s to refresh summary stats
 */

// ── State ──────────────────────────────────────────────────────────
let selectedClusterId = null;
const POLL_INTERVAL_MS = 60_000;

// ── Element refs ───────────────────────────────────────────────────
const detailEmpty   = document.getElementById('detail-empty');
const detailContent = document.getElementById('detail-content');
const detailName    = document.getElementById('detail-name');
const detailDesc    = document.getElementById('detail-desc');
const detailViewAll = document.getElementById('detail-view-all');
const detailPrev    = document.getElementById('detail-prev-count');
const detailCur     = document.getElementById('detail-cur-count');
const detailArrow   = document.getElementById('detail-trend-arrow');
const detailBadge   = document.getElementById('detail-trend-badge');
const detailIcon    = document.getElementById('detail-trend-icon');
const detailLabel   = document.getElementById('detail-trend-label');
const detailPct     = document.getElementById('detail-trend-pct');
const detailKws     = document.getElementById('detail-keywords');
const detailTickets = document.getElementById('detail-tickets');

// ── Cluster selection ──────────────────────────────────────────────
window.selectCluster = function(clusterId) {
  // Highlight row
  document.querySelectorAll('.cluster-row').forEach(r => r.classList.remove('selected'));
  const row = document.querySelector(`.cluster-row[data-cluster-id="${clusterId}"]`);
  if (row) row.classList.add('selected');

  selectedClusterId = clusterId;
  showDetailPanel(clusterId);
};

async function showDetailPanel(clusterId) {
  // Show skeleton
  detailEmpty.style.display   = 'none';
  detailContent.style.display = 'flex';
  detailTickets.innerHTML = '<div class="loading-spinner">Loading tickets…</div>';

  try {
    const res  = await fetch(`/api/clusters/${clusterId}`);
    const data = await res.json();

    // Populate header
    detailName.textContent = data.name;
    detailDesc.textContent = data.description || '';
    detailViewAll.href     = `/cluster/${clusterId}`;

    // Trend strip
    detailPrev.textContent = data.previous_count ?? '—';
    detailCur.textContent  = data.current_count  ?? '—';

    const trendMeta = getTrendMeta(data.trend);
    detailArrow.textContent  = trendMeta.arrow;
    detailArrow.style.color  = trendMeta.color;
    detailBadge.className    = `trend-badge-large trend-badge--${data.trend}`;
    detailIcon.textContent   = trendMeta.icon;
    detailLabel.textContent  = capitalise(data.trend);
    detailPct.textContent    = data.pct_change != null ? `${data.pct_change > 0 ? '+' : ''}${data.pct_change}%` : '';

    // Keywords
    if (data.keywords && data.keywords.length) {
      detailKws.innerHTML = data.keywords
        .slice(0, 14)
        .map(kw => `<span class="kw-pill">${escHtml(kw.trim())}</span>`)
        .join('');
    } else {
      detailKws.innerHTML = '';
    }

    // Example tickets
    if (data.example_tickets && data.example_tickets.length) {
      detailTickets.innerHTML = data.example_tickets.map(t => renderTicketItem(t)).join('');
    } else {
      detailTickets.innerHTML = '<div class="empty-state">No tickets in this cluster yet.</div>';
    }

  } catch (err) {
    detailTickets.innerHTML = `<div class="empty-state">Error loading cluster data.</div>`;
    console.error('selectCluster error:', err);
  }
}

function renderTicketItem(t) {
  const subject = escHtml(t.ticket_subject || 'No subject');
  const desc    = escHtml((t.ticket_description || '').slice(0, 160));
  const id      = escHtml(t.ticket_id || '');
  const type    = escHtml(t.ticket_type || '—');
  const pri     = t.ticket_priority ? t.ticket_priority.toLowerCase() : 'unknown';
  const priText = escHtml(t.ticket_priority || '—');

  return `
    <div class="ticket-item">
      <div class="ti-subject">${subject}</div>
      <div class="ti-desc">${desc}${t.ticket_description && t.ticket_description.length > 160 ? '…' : ''}</div>
      <div class="ti-meta">
        <span class="ti-id">#${id}</span>
        <span class="tag tag--sm">${type}</span>
        <span class="priority-badge priority-badge--${pri}">${priText}</span>
      </div>
    </div>`;
}

// ── Category filter ────────────────────────────────────────────────
const categoryFilter = document.getElementById('category-filter');
if (categoryFilter) {
  categoryFilter.addEventListener('change', () => {
    const val = categoryFilter.value.toLowerCase();
    document.querySelectorAll('.cluster-row').forEach(row => {
      const cat = (row.dataset.category || '').toLowerCase();
      row.style.display = (!val || cat === val) ? '' : 'none';
    });
  });
}

// ── Auto-polling: refresh summary stats ───────────────────────────
async function pollStats() {
  try {
    const res  = await fetch('/api/stats/summary');
    const data = await res.json();

    setElText('stat-total',      data.total_tickets);
    setElText('stat-clusters',   data.active_clusters);
    setElText('stat-increasing', data.increasing_issues);

    // Refresh detail panel if one is selected
    if (selectedClusterId) {
      await showDetailPanel(selectedClusterId);
    }

    if (data.last_run_at) {
      const d = new Date(data.last_run_at);
      const footer = document.getElementById('footer-last-updated');
      if (footer) footer.textContent = `Last analyzed: ${formatDatetime(d)}`;
    }
  } catch (_) {
    // silently ignore poll errors
  }
}

setInterval(pollStats, POLL_INTERVAL_MS);

// ── Helpers ───────────────────────────────────────────────────────
function getTrendMeta(trend) {
  const map = {
    increasing: { icon: '⬆', arrow: '→', color: 'var(--accent-red)' },
    decreasing: { icon: '⬇', arrow: '→', color: 'var(--accent-blue)' },
    stable:     { icon: '→', arrow: '→', color: 'var(--text-dim)' },
    new:        { icon: '★', arrow: '→', color: 'var(--accent-yellow)' },
  };
  return map[trend] || map.stable;
}

function capitalise(s) {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
}

function escHtml(str) {
  const d = document.createElement('div');
  d.appendChild(document.createTextNode(str));
  return d.innerHTML;
}

function setElText(id, val) {
  const el = document.getElementById(id);
  if (el && val != null) el.textContent = val;
}

function formatDatetime(d) {
  const months = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
  const h = d.getUTCHours().toString().padStart(2,'0');
  const m = d.getUTCMinutes().toString().padStart(2,'0');
  return `${months[d.getUTCMonth()]} ${d.getUTCDate()}, ${h}:${m} UTC`;
}
