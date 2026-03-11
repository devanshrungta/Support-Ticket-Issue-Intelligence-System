/**
 * main.js — shared utilities loaded on every page
 */

// Auto-dismiss flash messages after 5 s
document.querySelectorAll('.flash').forEach(el => {
  setTimeout(() => el.remove(), 5000);
});

// Re-analyze button loading state
const reBtn = document.getElementById('reanalyze-btn');
if (reBtn) {
  reBtn.closest('form').addEventListener('submit', () => {
    reBtn.disabled = true;
    reBtn.innerHTML = '<span class="btn-icon">↺</span> Analyzing…';
  });
}