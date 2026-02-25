"""
dashboard.py — FastAPI APIRouter for the web dashboard (served on same :8642 port).

Import chain (no circular deps):
  webhook_server.py → dashboard.py → reply_runner / job_runner  ✓
  dashboard.py never imports main.py or webhook_server.py
"""

import logging
from typing import Optional

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

import database
from twitter_client import TwitterClient

logger = logging.getLogger(__name__)

router = APIRouter()


def _trigger_run_now() -> None:
    """Fire the run-now callback registered by main.py via webhook_server."""
    try:
        import webhook_server
        if webhook_server._run_now_callback:
            webhook_server._run_now_callback()
    except Exception as exc:
        logger.error("run-now callback error: %s", exc)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _e(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def _status_badge(status: str) -> str:
    colors = {
        "posted":   ("#dcfce7", "#166534"),
        "pending":  ("#fef9c3", "#854d0e"),
        "rejected": ("#fee2e2", "#991b1b"),
        "expired":  ("#f1f5f9", "#475569"),
        "failed":   ("#fef2f2", "#dc2626"),
        "approved": ("#dbeafe", "#1e40af"),
    }
    bg, fg = colors.get(status, ("#f1f5f9", "#475569"))
    return (
        f'<span style="background:{bg};color:{fg};padding:2px 10px;border-radius:999px;'
        f'font-size:12px;font-weight:600;">{_e(status)}</span>'
    )


def _type_badge(type_val: str) -> str:
    if type_val == "reply":
        return '<span style="background:#ede9fe;color:#6d28d9;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;">↩ reply</span>'
    return '<span style="background:#e0f2fe;color:#0369a1;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;">tweet</span>'


# ---------------------------------------------------------------------------
# Shared layout
# ---------------------------------------------------------------------------

_LAYOUT = """\
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8"/>
  <meta name="viewport" content="width=device-width,initial-scale=1.0"/>
  <title>{page_title} — Twitter Agent</title>
  <style>
    *{{box-sizing:border-box;margin:0;padding:0}}
    body{{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;
          background:#f1f5f9;display:flex;min-height:100vh}}
    .sidebar{{width:240px;min-height:100vh;background:#1e293b;flex-shrink:0;
              display:flex;flex-direction:column;padding:0}}
    .sidebar-logo{{padding:24px 20px 16px;border-bottom:1px solid #334155}}
    .sidebar-logo span{{font-size:20px;font-weight:700;color:#f8fafc;letter-spacing:-0.3px}}
    .sidebar-logo small{{display:block;font-size:12px;color:#94a3b8;margin-top:2px}}
    .sidebar-nav{{padding:16px 0;flex:1}}
    .nav-link{{display:flex;align-items:center;gap:10px;padding:10px 20px;
               color:#94a3b8;text-decoration:none;font-size:14px;font-weight:500;
               border-left:3px solid transparent;transition:all .15s}}
    .nav-link:hover{{background:#334155;color:#f8fafc;border-left-color:#3b82f6}}
    .nav-link.active{{background:#0f172a;color:#60a5fa;border-left-color:#3b82f6}}
    .nav-icon{{font-size:16px;width:20px;text-align:center}}
    .main{{flex:1;padding:32px;overflow:auto}}
    .page-header{{margin-bottom:28px}}
    .page-header h1{{font-size:24px;font-weight:700;color:#0f172a}}
    .page-header p{{font-size:14px;color:#64748b;margin-top:4px}}
    .cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:16px;margin-bottom:28px}}
    .card{{background:#fff;border-radius:12px;padding:20px;box-shadow:0 1px 3px rgba(0,0,0,.07)}}
    .card-label{{font-size:12px;color:#64748b;font-weight:600;text-transform:uppercase;letter-spacing:.5px}}
    .card-value{{font-size:30px;font-weight:700;color:#0f172a;margin-top:4px}}
    .card-sub{{font-size:12px;color:#94a3b8;margin-top:2px}}
    .panel{{background:#fff;border-radius:12px;box-shadow:0 1px 3px rgba(0,0,0,.07);margin-bottom:24px}}
    .panel-header{{padding:16px 20px;border-bottom:1px solid #f1f5f9;display:flex;
                   justify-content:space-between;align-items:center}}
    .panel-header h2{{font-size:16px;font-weight:600;color:#0f172a}}
    .panel-body{{padding:20px}}
    table{{width:100%;border-collapse:collapse;font-size:14px}}
    th{{text-align:left;padding:10px 12px;font-size:12px;color:#64748b;
        font-weight:600;text-transform:uppercase;letter-spacing:.4px;border-bottom:1px solid #f1f5f9}}
    td{{padding:10px 12px;border-bottom:1px solid #f8fafc;color:#0f172a;vertical-align:middle}}
    tr:last-child td{{border-bottom:none}}
    tr:hover td{{background:#f8fafc}}
    .btn{{display:inline-flex;align-items:center;gap:6px;padding:8px 16px;border-radius:8px;
          font-size:14px;font-weight:600;cursor:pointer;border:none;text-decoration:none;
          transition:opacity .15s}}
    .btn:hover{{opacity:.85}}
    .btn-primary{{background:#3b82f6;color:#fff}}
    .btn-success{{background:#16a34a;color:#fff}}
    .btn-danger{{background:#dc2626;color:#fff}}
    .btn-secondary{{background:#f1f5f9;color:#0f172a;border:1px solid #e2e8f0}}
    .btn-warning{{background:#d97706;color:#fff}}
    .btn-purple{{background:#7c3aed;color:#fff}}
    .btn-sm{{padding:5px 11px;font-size:12px}}
    .form-grid{{display:grid;grid-template-columns:1fr 1fr;gap:16px}}
    .form-group{{display:flex;flex-direction:column;gap:6px}}
    .form-group.full{{grid-column:1/-1}}
    label{{font-size:13px;font-weight:600;color:#374151}}
    input[type=text],input[type=password],select{{
      padding:9px 12px;border:1px solid #d1d5db;border-radius:8px;
      font-size:14px;color:#0f172a;outline:none;width:100%;background:#fff}}
    input:focus,select:focus{{border-color:#3b82f6;box-shadow:0 0 0 3px rgba(59,130,246,.15)}}
    .alert{{padding:12px 16px;border-radius:8px;font-size:14px;margin-bottom:16px}}
    .alert-success{{background:#dcfce7;color:#166534;border:1px solid #bbf7d0}}
    .alert-error{{background:#fee2e2;color:#991b1b;border:1px solid #fecaca}}
    .filter-bar{{display:flex;gap:8px;margin-bottom:16px;flex-wrap:wrap}}
    .filter-btn{{padding:6px 14px;border-radius:999px;font-size:13px;font-weight:500;
                 cursor:pointer;border:1px solid #e2e8f0;background:#fff;color:#475569;
                 text-decoration:none;transition:all .15s}}
    .filter-btn:hover,.filter-btn.active{{background:#3b82f6;color:#fff;border-color:#3b82f6}}
    .usage-bar-wrap{{background:#f1f5f9;border-radius:999px;height:8px;margin-top:8px;overflow:hidden}}
    .usage-bar{{height:100%;border-radius:999px;transition:width .3s}}
    @media(max-width:640px){{
      .sidebar{{display:none}}
      .main{{padding:16px}}
      .form-grid{{grid-template-columns:1fr}}
    }}
  </style>
</head>
<body>
  <nav class="sidebar">
    <div class="sidebar-logo">
      <span>🐦 Twitter Agent</span>
      <small>Control Dashboard</small>
    </div>
    <div class="sidebar-nav">
      <a class="nav-link{active_dashboard}" href="/">
        <span class="nav-icon">📊</span> Dashboard
      </a>
      <a class="nav-link{active_accounts}" href="/accounts">
        <span class="nav-icon">👤</span> Accounts
      </a>
      <a class="nav-link{active_monitor}" href="/monitor">
        <span class="nav-icon">👁</span> Monitor
      </a>
      <a class="nav-link{active_history}" href="/history">
        <span class="nav-icon">📜</span> History
      </a>
    </div>
  </nav>
  <main class="main">
    {content}
  </main>
  <script>
    document.querySelectorAll('.alert').forEach(el => {{
      setTimeout(() => el.style.display='none', 4000);
    }});
  </script>
</body>
</html>
"""


def _render(content: str, page: str = "dashboard", title: str = "Dashboard") -> HTMLResponse:
    html = _LAYOUT.format(
        page_title=title,
        active_dashboard=" active" if page == "dashboard" else "",
        active_accounts=" active" if page == "accounts" else "",
        active_monitor=" active" if page == "monitor" else "",
        active_history=" active" if page == "history" else "",
        content=content,
    )
    return HTMLResponse(content=html)


def _alert(msg: str, msg_type: str = "success") -> str:
    if not msg:
        return ""
    cls = "alert-success" if msg_type == "success" else "alert-error"
    return f'<div class="alert {cls}">{_e(msg)}</div>'


# ---------------------------------------------------------------------------
# GET /  — Dashboard overview
# ---------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
def dashboard_index(request: Request) -> HTMLResponse:
    msg = request.query_params.get("msg", "")
    msg_type = request.query_params.get("msg_type", "success")

    try:
        stats = database.get_stats()
        accounts = database.get_accounts()
        recent = database.get_all_tweets(limit=10)
        api_usage = database.get_api_usage_stats()
        cfg_limit = 45  # default; overridden below if config accessible
        try:
            import webhook_server as _ws
            if _ws._config:
                cfg_limit = _ws._config.api_calls_daily_limit
        except Exception:
            pass
    except Exception as exc:
        logger.error("Dashboard data error: %s", exc)
        stats = {"posted": 0, "pending": 0, "rejected": 0, "expired": 0, "failed": 0,
                 "accounts_active": 0, "replies_posted": 0, "replies_pending": 0}
        accounts = []
        recent = []
        api_usage = {"today": 0, "this_month": 0}
        cfg_limit = 45

    cards_html = f"""
    <div class="cards">
      <div class="card">
        <div class="card-label">Tweets Posted</div>
        <div class="card-value" style="color:#16a34a">{stats['posted']}</div>
        <div class="card-sub">All time</div>
      </div>
      <div class="card">
        <div class="card-label">Replies Posted</div>
        <div class="card-value" style="color:#7c3aed">{stats['replies_posted']}</div>
        <div class="card-sub">All time</div>
      </div>
      <div class="card">
        <div class="card-label">Pending</div>
        <div class="card-value" style="color:#d97706">{stats['pending'] + stats['replies_pending']}</div>
        <div class="card-sub">Awaiting approval</div>
      </div>
      <div class="card">
        <div class="card-label">Active Accounts</div>
        <div class="card-value" style="color:#3b82f6">{stats['accounts_active']}</div>
        <div class="card-sub">of {len(accounts)} total</div>
      </div>
    </div>
    """

    # API usage widget
    today_pct = min(100, round(api_usage["today"] / max(1, cfg_limit) * 100))
    bar_color = "#16a34a" if today_pct < 70 else ("#d97706" if today_pct < 90 else "#dc2626")
    api_widget = f"""
    <div class="panel" style="margin-bottom:24px">
      <div class="panel-header"><h2>Twitter API Usage</h2></div>
      <div class="panel-body">
        <div style="display:flex;gap:32px;flex-wrap:wrap">
          <div>
            <div style="font-size:12px;color:#64748b;font-weight:600;text-transform:uppercase;letter-spacing:.5px">Today</div>
            <div style="font-size:24px;font-weight:700;color:#0f172a;margin-top:2px">
              {api_usage['today']} <span style="font-size:14px;color:#94a3b8">/ {cfg_limit}</span>
            </div>
            <div class="usage-bar-wrap" style="width:200px">
              <div class="usage-bar" style="width:{today_pct}%;background:{bar_color}"></div>
            </div>
          </div>
          <div>
            <div style="font-size:12px;color:#64748b;font-weight:600;text-transform:uppercase;letter-spacing:.5px">This Month</div>
            <div style="font-size:24px;font-weight:700;color:#0f172a;margin-top:2px">
              {api_usage['this_month']} <span style="font-size:14px;color:#94a3b8">/ ~1,500 free</span>
            </div>
          </div>
        </div>
      </div>
    </div>
    """

    # Quick actions
    actions_html = """
    <div class="panel" style="margin-bottom:24px">
      <div class="panel-body" style="display:flex;gap:12px;flex-wrap:wrap">
        <form method="post" action="/api/run-now" style="margin:0">
          <button class="btn btn-primary" type="submit">▶ Run Now</button>
        </form>
        <a class="btn btn-purple" href="/monitor">Monitor Accounts</a>
        <a class="btn btn-secondary" href="/accounts">Posting Accounts</a>
        <a class="btn btn-secondary" href="/history">View History</a>
      </div>
    </div>
    """

    # Recent tweets table
    if recent:
        rows = ""
        for t in recent:
            acct = _e(t.get("account_name") or "Default")
            type_val = t.get("type") or "tweet"
            reply_to = f"↩ @{_e(t.get('reply_to_author',''))}" if type_val == "reply" else ""
            draft_safe = _e(t["draft_text"])
            draft_preview = _e(t["draft_text"][:80])
            rows += (
                f"<tr>"
                f"<td>{_type_badge(type_val)}</td>"
                f"<td style='max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap'"
                f" title='{draft_safe}'>{draft_preview}</td>"
                f"<td>{_status_badge(t['status'])}</td>"
                f"<td style='font-size:12px;color:#475569'>{acct}{' · ' + reply_to if reply_to else ''}</td>"
                f"<td style='font-size:12px;color:#94a3b8'>{str(t.get('created_at',''))[:16]}</td>"
                f"</tr>"
            )
        recent_table = f"""
        <div class="panel">
          <div class="panel-header">
            <h2>Recent Activity</h2>
            <a class="btn btn-sm btn-secondary" href="/history">See All</a>
          </div>
          <div class="panel-body" style="padding:0">
            <table><thead><tr>
              <th>Type</th><th>Draft</th><th>Status</th><th>Account</th><th>Created</th>
            </tr></thead><tbody>{rows}</tbody></table>
          </div>
        </div>"""
    else:
        recent_table = """
        <div class="panel">
          <div class="panel-header"><h2>Recent Activity</h2></div>
          <div class="panel-body"><p style="color:#94a3b8">No tweets yet.</p></div>
        </div>"""

    content = f"""
    {_alert(msg, msg_type)}
    <div class="page-header">
      <h1>Dashboard</h1>
      <p>Overview of your Twitter Agent</p>
    </div>
    {cards_html}
    {api_widget}
    {actions_html}
    {recent_table}
    """
    return _render(content, page="dashboard", title="Dashboard")


# ---------------------------------------------------------------------------
# GET /accounts — Posting account management
# ---------------------------------------------------------------------------


@router.get("/accounts", response_class=HTMLResponse)
def accounts_page(request: Request) -> HTMLResponse:
    msg = request.query_params.get("msg", "")
    msg_type = request.query_params.get("msg_type", "success")

    try:
        accounts = database.get_accounts()
    except Exception as exc:
        logger.error("Failed to load accounts: %s", exc)
        accounts = []

    if accounts:
        rows = ""
        for a in accounts:
            toggle_lbl = "Pause" if a["active"] else "Activate"
            toggle_cls = "btn-warning" if a["active"] else "btn-success"
            acct_name_safe = _e(a["name"])
            acct_status = "🟢 Active" if a["active"] else "⏸ Paused"
            rows += (
                f"<tr>"
                f"<td><strong>{acct_name_safe}</strong></td>"
                f"<td>{_e(a['twitter_api_key'][:8])}...</td>"
                f"<td>{acct_status}</td>"
                f"<td style='font-size:12px;color:#94a3b8'>{str(a.get('created_at',''))[:10]}</td>"
                f"<td><div style='display:flex;gap:6px'>"
                f"<form method='post' action='/api/accounts/{a['id']}/test' style='margin:0'>"
                f"<button class='btn btn-sm btn-secondary' type='submit'>Test</button></form>"
                f"<form method='post' action='/api/accounts/{a['id']}/toggle' style='margin:0'>"
                f"<button class='btn btn-sm {toggle_cls}' type='submit'>{toggle_lbl}</button></form>"
                f"<form method='post' action='/api/accounts/{a['id']}/delete' style='margin:0'"
                f" onsubmit=\"return confirm('Delete account {acct_name_safe}?')\">"
                f"<button class='btn btn-sm btn-danger' type='submit'>Delete</button></form>"
                f"</div></td></tr>"
            )
        table_html = f"""
        <div class="panel" style="margin-bottom:24px">
          <div class="panel-header"><h2>Posting Accounts ({len(accounts)})</h2></div>
          <div class="panel-body" style="padding:0">
            <table><thead><tr>
              <th>Name</th><th>API Key</th><th>Status</th><th>Created</th><th>Actions</th>
            </tr></thead><tbody>{rows}</tbody></table>
          </div>
        </div>"""
    else:
        table_html = """
        <div class="panel" style="margin-bottom:24px">
          <div class="panel-body"><p style="color:#94a3b8">No accounts yet. Add one below.</p></div>
        </div>"""

    add_form = """
    <div class="panel">
      <div class="panel-header"><h2>Add Posting Account</h2></div>
      <div class="panel-body">
        <form method="post" action="/api/accounts">
          <div class="form-grid">
            <div class="form-group full">
              <label>Account Name (display only)</label>
              <input type="text" name="name" placeholder="e.g. Main Account" required/>
            </div>
            <div class="form-group">
              <label>API Key (Consumer Key)</label>
              <input type="text" name="twitter_api_key" placeholder="API Key" required/>
            </div>
            <div class="form-group">
              <label>API Key Secret</label>
              <input type="password" name="twitter_api_secret" placeholder="API Key Secret" required/>
            </div>
            <div class="form-group">
              <label>Access Token</label>
              <input type="text" name="twitter_access_token" placeholder="Access Token" required/>
            </div>
            <div class="form-group">
              <label>Access Token Secret</label>
              <input type="password" name="twitter_access_token_secret" placeholder="Access Token Secret" required/>
            </div>
          </div>
          <div style="margin-top:20px">
            <button class="btn btn-primary" type="submit">Save Account</button>
          </div>
        </form>
      </div>
    </div>"""

    content = f"""
    {_alert(msg, msg_type)}
    <div class="page-header">
      <h1>Posting Accounts</h1>
      <p>Manage the Twitter accounts used for posting tweets and replies.</p>
    </div>
    {table_html}
    {add_form}
    """
    return _render(content, page="accounts", title="Accounts")


# ---------------------------------------------------------------------------
# GET /monitor — Monitored accounts management
# ---------------------------------------------------------------------------


@router.get("/monitor", response_class=HTMLResponse)
def monitor_page(request: Request) -> HTMLResponse:
    msg = request.query_params.get("msg", "")
    msg_type = request.query_params.get("msg_type", "success")

    # Get config limits
    max_slots = 15
    try:
        import webhook_server as _ws
        if _ws._config:
            max_slots = _ws._config.max_monitored_accounts
    except Exception:
        pass

    try:
        monitored = database.get_monitored_accounts()
    except Exception as exc:
        logger.error("Failed to load monitored accounts: %s", exc)
        monitored = []

    slots_used = len(monitored)
    slots_full = slots_used >= max_slots

    if monitored:
        rows = ""
        for a in monitored:
            handle = _e(a["twitter_handle"])
            status = "🟢 Active" if a["is_active"] else "⏸ Paused"
            toggle_lbl = "Pause" if a["is_active"] else "Activate"
            toggle_cls = "btn-warning" if a["is_active"] else "btn-success"
            last_checked = str(a.get("last_checked_at") or "Never")[:16]
            # Build attitude selector
            opts = ""
            for v in range(1, 11):
                sel = " selected" if v == (a.get("attitude_slider") or 5) else ""
                opts += f"<option value='{v}'{sel}>{v}</option>"
            # Attitude labels
            if (a.get("attitude_slider") or 5) <= 2:
                att_hint = "Super agreeable"
            elif (a.get("attitude_slider") or 5) <= 4:
                att_hint = "Friendly"
            elif (a.get("attitude_slider") or 5) <= 6:
                att_hint = "Neutral"
            elif (a.get("attitude_slider") or 5) <= 8:
                att_hint = "Spicy 🌶️"
            else:
                att_hint = "Dry & sharp 🌶️🌶️🌶️"

            acct_id = a["id"]
            rows += (
                f"<tr>"
                f"<td><strong>@{handle}</strong>"
                f"<div style='font-size:11px;color:#94a3b8'>{_e(a.get('twitter_user_id') or 'ID not cached')}</div></td>"
                f"<td>"
                f"<form method='post' action='/api/monitor/{acct_id}/attitude' style='display:flex;gap:6px;align-items:center'>"
                f"<select name='attitude' style='width:60px;padding:4px 6px'>{opts}</select>"
                f"<button class='btn btn-sm btn-secondary' type='submit'>Set</button>"
                f"</form>"
                f"<div style='font-size:11px;color:#94a3b8;margin-top:3px'>{att_hint}</div>"
                f"</td>"
                f"<td style='font-size:12px;color:#94a3b8'>{last_checked}</td>"
                f"<td>{status}</td>"
                f"<td><div style='display:flex;gap:6px'>"
                f"<form method='post' action='/api/monitor/{acct_id}/toggle' style='margin:0'>"
                f"<button class='btn btn-sm {toggle_cls}' type='submit'>{toggle_lbl}</button></form>"
                f"<form method='post' action='/api/monitor/{acct_id}/delete' style='margin:0'"
                f" onsubmit=\"return confirm('Stop monitoring @{handle}?')\">"
                f"<button class='btn btn-sm btn-danger' type='submit'>Remove</button></form>"
                f"</div></td></tr>"
            )
        table_html = f"""
        <div class="panel" style="margin-bottom:24px">
          <div class="panel-header">
            <h2>Monitored Accounts</h2>
            <span style="font-size:13px;color:#{'dc2626' if slots_full else '64748b'};font-weight:600">
              {slots_used} / {max_slots} slots used
            </span>
          </div>
          <div class="panel-body" style="padding:0">
            <table><thead><tr>
              <th>Handle</th><th>Attitude (1–10)</th><th>Last Checked</th><th>Status</th><th>Actions</th>
            </tr></thead><tbody>{rows}</tbody></table>
          </div>
        </div>"""
    else:
        table_html = f"""
        <div class="panel" style="margin-bottom:24px">
          <div class="panel-header">
            <h2>Monitored Accounts</h2>
            <span style="font-size:13px;color:#64748b">{slots_used} / {max_slots} slots used</span>
          </div>
          <div class="panel-body">
            <p style="color:#94a3b8">No accounts being monitored yet. Add one below.</p>
          </div>
        </div>"""

    # Add form (disabled if full)
    if slots_full:
        add_form = f"""
        <div class="panel">
          <div class="panel-header"><h2>Add Monitored Account</h2></div>
          <div class="panel-body">
            <p style="color:#dc2626;font-weight:600">Maximum {max_slots} accounts reached. Remove one to add another.</p>
          </div>
        </div>"""
    else:
        add_form = """
        <div class="panel">
          <div class="panel-header"><h2>Add Monitored Account</h2></div>
          <div class="panel-body">
            <p style="font-size:13px;color:#64748b;margin-bottom:16px">
              Add a Twitter account to monitor. The bot will check their timeline periodically
              and draft replies using the attitude level you set.
            </p>
            <form method="post" action="/api/monitor">
              <div class="form-grid">
                <div class="form-group">
                  <label>Twitter Handle (without @)</label>
                  <input type="text" name="handle" placeholder="e.g. levelsio" required/>
                </div>
                <div class="form-group">
                  <label>Attitude Slider (1–10)</label>
                  <select name="attitude">
                    <option value="1">1 — Super agreeable</option>
                    <option value="2">2 — Very supportive</option>
                    <option value="3">3 — Friendly</option>
                    <option value="4">4 — Warm with a twist</option>
                    <option value="5" selected>5 — Neutral (default)</option>
                    <option value="6">6 — Balanced, opinionated</option>
                    <option value="7">7 — Spicy 🌶️</option>
                    <option value="8">8 — Hot take energy 🌶️🌶️</option>
                    <option value="9">9 — Dry & exasperated 🌶️🌶️🌶️</option>
                    <option value="10">10 — Maximum sharp 🌶️🌶️🌶️🌶️🌶️</option>
                  </select>
                </div>
              </div>
              <div style="margin-top:16px">
                <button class="btn btn-purple" type="submit">Add Account</button>
              </div>
            </form>
          </div>
        </div>"""

    # Attitude guide
    guide = """
    <div class="panel">
      <div class="panel-header"><h2>Attitude Slider Guide</h2></div>
      <div class="panel-body">
        <div style="display:grid;grid-template-columns:80px 1fr;gap:8px;font-size:13px">
          <div style="color:#16a34a;font-weight:700">1–2</div>
          <div style="color:#475569">Genuinely supportive — your biggest fan who is also smart. "This is such a good point."</div>
          <div style="color:#3b82f6;font-weight:700">3–4</div>
          <div style="color:#475569">Friendly with your own angle — warm agreement with a twist.</div>
          <div style="color:#d97706;font-weight:700">5–6</div>
          <div style="color:#475569">Balanced — may offer a different perspective. Thoughtful reply guy.</div>
          <div style="color:#f97316;font-weight:700">7–8</div>
          <div style="color:#475569">Spicy — confident contrarianism, hot takes. "Eh, disagree."</div>
          <div style="color:#dc2626;font-weight:700">9–10</div>
          <div style="color:#475569">Dry & sharp — mildly exasperated but NEVER mean. "Wild that we're still talking about this."</div>
        </div>
        <p style="font-size:12px;color:#94a3b8;margin-top:12px">
          ⚠️ At all levels the bot is guardrailed to never be rude, insulting, toxic, or embarrassing.
        </p>
      </div>
    </div>"""

    content = f"""
    {_alert(msg, msg_type)}
    <div class="page-header">
      <h1>Monitor Accounts</h1>
      <p>Track up to {max_slots} Twitter accounts and auto-draft replies to their tweets.</p>
    </div>
    {table_html}
    {add_form}
    {guide}
    """
    return _render(content, page="monitor", title="Monitor")


# ---------------------------------------------------------------------------
# GET /history — Full tweet + reply history
# ---------------------------------------------------------------------------


@router.get("/history", response_class=HTMLResponse)
def history_page(request: Request) -> HTMLResponse:
    status_filter = request.query_params.get("status", "")
    type_filter = request.query_params.get("type", "")

    try:
        tweets = database.get_all_tweets(
            limit=200,
            status_filter=status_filter or None,
            type_filter=type_filter or None,
        )
    except Exception as exc:
        logger.error("Failed to load tweet history: %s", exc)
        tweets = []

    # Status filters
    statuses = ["", "posted", "pending", "rejected", "expired", "failed"]
    status_buttons = ""
    for s in statuses:
        label = s.capitalize() if s else "All"
        active_cls = " active" if status_filter == s else ""
        status_buttons += (
            f'<a class="filter-btn{active_cls}" href="/history?status={s}&type={type_filter}">{label}</a>'
        )

    # Type filters
    type_buttons = ""
    for t, lbl in [("", "All Types"), ("tweet", "Tweets"), ("reply", "Replies")]:
        active_cls = " active" if type_filter == t else ""
        type_buttons += (
            f'<a class="filter-btn{active_cls}" href="/history?status={status_filter}&type={t}">{lbl}</a>'
        )

    if tweets:
        rows = ""
        for t in tweets:
            acct = _e(t.get("account_name") or "Default")
            type_val = t.get("type") or "tweet"
            text_preview = _e(t["draft_text"][:90])
            reply_col = f"↩ @{_e(t.get('reply_to_author',''))}" if type_val == "reply" else "—"
            att = str(t.get("attitude_slider") or "—")
            draft_safe = _e(t["draft_text"])
            ellipsis = "…" if len(t["draft_text"]) > 90 else ""
            rows += (
                f"<tr>"
                f"<td style='color:#94a3b8;font-size:12px'>{t['id']}</td>"
                f"<td>{_type_badge(type_val)}</td>"
                f"<td style='max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap'"
                f" title='{draft_safe}'>{text_preview}{ellipsis}</td>"
                f"<td>{_status_badge(t['status'])}</td>"
                f"<td style='font-size:12px;color:#475569'>{acct}</td>"
                f"<td style='font-size:12px;color:#94a3b8'>{reply_col}</td>"
                f"<td style='font-size:12px;color:#94a3b8'>{att}</td>"
                f"<td style='font-size:12px;color:#94a3b8'>{str(t.get('created_at',''))[:16]}</td>"
                f"</tr>"
            )
        table_html = f"""
        <table><thead><tr>
          <th>#</th><th>Type</th><th>Draft</th><th>Status</th>
          <th>Account</th><th>Reply To</th><th>Attitude</th><th>Created</th>
        </tr></thead><tbody>{rows}</tbody></table>"""
    else:
        table_html = '<p style="color:#94a3b8;padding:20px 0">No items found.</p>'

    content = f"""
    <div class="page-header">
      <h1>History</h1>
      <p>All tweet and reply drafts with their outcomes.</p>
    </div>
    <div style="margin-bottom:8px;font-size:12px;color:#94a3b8;font-weight:600;text-transform:uppercase;letter-spacing:.5px">Status</div>
    <div class="filter-bar" style="margin-bottom:16px">{status_buttons}</div>
    <div style="margin-bottom:8px;font-size:12px;color:#94a3b8;font-weight:600;text-transform:uppercase;letter-spacing:.5px">Type</div>
    <div class="filter-bar" style="margin-bottom:20px">{type_buttons}</div>
    <div class="panel">
      <div class="panel-body" style="padding:0">
        {table_html}
      </div>
    </div>
    """
    return _render(content, page="history", title="History")


# ---------------------------------------------------------------------------
# POST routes — Posting accounts
# ---------------------------------------------------------------------------


@router.post("/api/accounts")
def api_add_account(
    name: str = Form(...),
    twitter_api_key: str = Form(...),
    twitter_api_secret: str = Form(...),
    twitter_access_token: str = Form(...),
    twitter_access_token_secret: str = Form(...),
) -> RedirectResponse:
    try:
        client = TwitterClient(
            consumer_key=twitter_api_key,
            consumer_secret=twitter_api_secret,
            access_token=twitter_access_token,
            access_token_secret=twitter_access_token_secret,
        )
        if not client.verify_credentials():
            return RedirectResponse(
                url="/accounts?msg=Credentials+invalid+-+could+not+verify+with+Twitter&msg_type=error",
                status_code=303,
            )
    except Exception as exc:
        return RedirectResponse(
            url=f"/accounts?msg={_e(str(exc))}&msg_type=error", status_code=303
        )
    try:
        database.insert_account(name, twitter_api_key, twitter_api_secret,
                                 twitter_access_token, twitter_access_token_secret)
    except Exception as exc:
        return RedirectResponse(
            url=f"/accounts?msg=Save+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(url=f"/accounts?msg=Account+%27{_e(name)}%27+added", status_code=303)


@router.post("/api/accounts/{account_id}/delete")
def api_delete_account(account_id: int) -> RedirectResponse:
    try:
        database.delete_account(account_id)
    except Exception as exc:
        return RedirectResponse(
            url=f"/accounts?msg=Delete+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(url="/accounts?msg=Account+deleted", status_code=303)


@router.post("/api/accounts/{account_id}/toggle")
def api_toggle_account(account_id: int) -> RedirectResponse:
    try:
        database.toggle_account_active(account_id)
    except Exception as exc:
        return RedirectResponse(
            url=f"/accounts?msg=Toggle+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(url="/accounts?msg=Account+status+updated", status_code=303)


@router.post("/api/accounts/{account_id}/test")
def api_test_account(account_id: int) -> RedirectResponse:
    account = database.get_account_by_id(account_id)
    if account is None:
        return RedirectResponse(url="/accounts?msg=Account+not+found&msg_type=error", status_code=303)
    try:
        client = TwitterClient(
            consumer_key=account["twitter_api_key"],
            consumer_secret=account["twitter_api_secret"],
            access_token=account["twitter_access_token"],
            access_token_secret=account["twitter_access_token_secret"],
        )
        ok = client.verify_credentials()
    except Exception as exc:
        return RedirectResponse(
            url=f"/accounts?msg=Test+error:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    if ok:
        return RedirectResponse(
            url=f"/accounts?msg=Credentials+for+%27{_e(account['name'])}%27+are+valid+%E2%9C%85",
            status_code=303,
        )
    return RedirectResponse(
        url=f"/accounts?msg=Credentials+for+%27{_e(account['name'])}%27+are+INVALID+%E2%9D%8C&msg_type=error",
        status_code=303,
    )


# ---------------------------------------------------------------------------
# POST routes — Monitored accounts
# ---------------------------------------------------------------------------


@router.post("/api/monitor")
def api_add_monitored(
    handle: str = Form(...),
    attitude: int = Form(5),
) -> RedirectResponse:
    handle = handle.lstrip("@").strip()
    if not handle:
        return RedirectResponse(
            url="/monitor?msg=Handle+cannot+be+empty&msg_type=error", status_code=303
        )

    # Check slot limit
    max_slots = 15
    try:
        import webhook_server as _ws
        if _ws._config:
            max_slots = _ws._config.max_monitored_accounts
    except Exception:
        pass

    try:
        existing = database.get_monitored_accounts()
    except Exception:
        existing = []

    if len(existing) >= max_slots:
        return RedirectResponse(
            url=f"/monitor?msg=Maximum+{max_slots}+accounts+reached&msg_type=error",
            status_code=303,
        )

    # Try to validate the handle using the default posting account credentials
    user_id: str | None = None
    try:
        posting_accounts = database.get_accounts()
        if posting_accounts:
            pa = posting_accounts[0]
            client = TwitterClient(
                consumer_key=pa["twitter_api_key"],
                consumer_secret=pa["twitter_api_secret"],
                access_token=pa["twitter_access_token"],
                access_token_secret=pa["twitter_access_token_secret"],
            )
            user_info = client.get_user_by_username(handle)
            if user_info:
                user_id = user_info["id"]
            else:
                return RedirectResponse(
                    url=f"/monitor?msg=Twitter+user+@{_e(handle)}+not+found&msg_type=error",
                    status_code=303,
                )
    except Exception as exc:
        logger.warning("Could not validate @%s during add: %s", handle, exc)
        # Allow adding without validation if API fails

    try:
        database.insert_monitored_account(handle, user_id=user_id, attitude=attitude)
    except Exception as exc:
        return RedirectResponse(
            url=f"/monitor?msg=Save+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(
        url=f"/monitor?msg=Now+monitoring+@{_e(handle)}", status_code=303
    )


@router.post("/api/monitor/{account_id}/delete")
def api_delete_monitored(account_id: int) -> RedirectResponse:
    try:
        database.delete_monitored_account(account_id)
    except Exception as exc:
        return RedirectResponse(
            url=f"/monitor?msg=Delete+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(url="/monitor?msg=Account+removed", status_code=303)


@router.post("/api/monitor/{account_id}/toggle")
def api_toggle_monitored(account_id: int) -> RedirectResponse:
    try:
        database.toggle_monitored_account(account_id)
    except Exception as exc:
        return RedirectResponse(
            url=f"/monitor?msg=Toggle+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(url="/monitor?msg=Status+updated", status_code=303)


@router.post("/api/monitor/{account_id}/attitude")
def api_update_attitude(account_id: int, attitude: int = Form(...)) -> RedirectResponse:
    try:
        database.update_monitored_account_attitude(account_id, attitude)
    except ValueError as exc:
        return RedirectResponse(
            url=f"/monitor?msg={_e(str(exc))}&msg_type=error", status_code=303
        )
    except Exception as exc:
        return RedirectResponse(
            url=f"/monitor?msg=Update+failed:+{_e(str(exc))}&msg_type=error", status_code=303
        )
    return RedirectResponse(url=f"/monitor?msg=Attitude+set+to+{attitude}", status_code=303)


# ---------------------------------------------------------------------------
# POST /api/run-now
# ---------------------------------------------------------------------------


@router.post("/api/run-now")
def api_run_now() -> RedirectResponse:
    import threading
    threading.Thread(target=_trigger_run_now, daemon=True, name="run-now").start()
    return RedirectResponse(
        url="/?msg=Tweet+cycle+triggered!+Check+logs+for+progress", status_code=303
    )
