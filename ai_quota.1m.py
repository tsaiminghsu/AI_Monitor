#!/usr/bin/env python3
# -*- coding: utf-8 -*-

# <xbar.title>AI Quota Monitor</xbar.title>
# <xbar.version>v1.1</xbar.version>
# <xbar.author>Antigravity AI</xbar.author>
# <xbar.author.github>antigravity</xbar.author.github>
# <xbar.desc>Monitors Claude and Codex AI tool subscription status and remaining quotas.</xbar.desc>
# <xbar.image></xbar.image>
# <xbar.dependencies>python3</xbar.dependencies>

import os
import sys
import html
import re
import sqlite3
import json
import subprocess
import getpass
import urllib.request
import ssl
from datetime import datetime

# Enable ANSI escape codes on Windows 10+ console
if sys.platform == 'win32':
    os.system('')

# Platform-aware paths
if sys.platform == 'win32':
    _DEBUG_LOG = os.path.join(os.environ.get('TEMP', os.path.expanduser('~')), 'ai_quota_debug.log')
    CACHE_FILE  = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'ai_quota_local_cache.json')
else:
    _DEBUG_LOG  = os.path.expanduser('~/.xbar_quota_debug.log')
    CACHE_FILE  = os.path.expanduser('~/.ai_quota_local_cache.json')

try:
    sys.stderr = open(_DEBUG_LOG, 'w', encoding='utf-8')
except Exception:
    pass

# OpenUsage Dashboard output JSON (written by the OpenUsage collector every 60s)
USAGE_JSON = r"D:\OpenUsage-Dashboard\output\usage.json"

# opencode-quota CLI path (built locally). Secondary source for the OpenCode Go
# dashboard rolling(5h)/weekly/monthly quota, used when the native opencode-bar
# style fetch below has no credentials configured.
OPENCODE_QUOTA_CLI = r"D:\opencode-quota\dist\bin\opencode-quota.js"

# ── OpenCode Go usage, opencode-bar style ─────────────────────────────────────
# Mirrors https://github.com/opgginc/opencode-bar (scripts/query-opencode-go.sh,
# Providers/OpenCodeGoProvider.swift): OpenCode Go exposes no API-key-only usage
# endpoint, so the workspace dashboard page is fetched with the browser `auth`
# cookie and the embedded rollingUsage / weeklyUsage / monthlyUsage objects are
# read out. Each carries `usagePercent` (percent USED) and `resetInSec`.

OPENCODE_GO_DASHBOARD_URL = "https://opencode.ai/workspace/{workspace_id}/go"

# (result key, field name embedded in the dashboard payload)
OPENCODE_GO_WINDOWS = (
    ("rolling", "rollingUsage"),
    ("weekly", "weeklyUsage"),
    ("monthly", "monthlyUsage"),
)

_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

# Canonical local credential file, read by get_opencode_go_credentials() and
# written by `ai_quota.1m.py --init`.
OPENCODE_GO_CONFIG = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'opencode-go.json')


def _is_placeholder(value):
    """True when a config value is still template text rather than a real one."""
    v = (value or '').strip().upper()
    if not v:
        return True
    return ('PASTE' in v or 'XXXX' in v or v in ('WRK_', 'YOUR-WORKSPACE-ID',
                                                 'YOUR-AUTH-COOKIE'))


def _opencode_go_config_candidates():
    """Config file search path, in priority order (opencode-bar compatible)."""
    home = os.path.expanduser('~')
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = []

    override = os.environ.get('OPENCODE_GO_CONFIG_FILE', '').strip()
    if override:
        candidates.append(override)

    # Alongside this script — the convenient place on this machine.
    candidates.append(os.path.join(script_dir, 'opencode-go.json'))

    xdg = os.environ.get('XDG_CONFIG_HOME', '').strip()
    if xdg:
        candidates.append(os.path.join(xdg, 'opencode-bar', 'opencode-go.json'))
        candidates.append(os.path.join(xdg, 'opencode-quota', 'opencode-go.json'))

    candidates.append(os.path.join(home, '.config', 'opencode-bar', 'opencode-go.json'))
    candidates.append(os.path.join(home, '.config', 'opencode-quota', 'opencode-go.json'))

    appdata = os.environ.get('APPDATA', '').strip()
    if appdata:
        candidates.append(os.path.join(appdata, 'opencode-bar', 'opencode-go.json'))

    return candidates


def get_opencode_go_credentials():
    """Resolve (workspace_id, auth_cookie, source) for the OpenCode dashboard.

    Environment variables win over config files. Returns ("", "", "") when no
    complete credential pair is configured.
    """
    workspace_id = os.environ.get('OPENCODE_GO_WORKSPACE_ID', '').strip()
    auth_cookie = os.environ.get('OPENCODE_GO_AUTH_COOKIE', '').strip()
    if workspace_id and auth_cookie:
        return workspace_id, auth_cookie, 'environment'

    for path in _opencode_go_config_candidates():
        try:
            if not os.path.isfile(path):
                continue
            with open(path, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
        except Exception:
            continue
        if not isinstance(cfg, dict):
            continue
        ws = str(cfg.get('workspaceId') or cfg.get('workspaceID')
                 or cfg.get('workspace_id') or '').strip()
        ck = str(cfg.get('authCookie') or cfg.get('auth_cookie')
                 or cfg.get('cookie') or '').strip()
        # A freshly generated file still holds template text — treat it as
        # unconfigured so the skin says "Unconfigured" instead of failing a
        # doomed HTTP request every minute.
        if ws and ck and not _is_placeholder(ws) and not _is_placeholder(ck):
            return ws, ck, os.path.basename(path)

    return '', '', ''


def write_opencode_go_config(workspace_id, auth_cookie, path=None):
    """Write the local credential file read by get_opencode_go_credentials()."""
    path = path or OPENCODE_GO_CONFIG
    payload = {
        "_comment": (
            "OpenCode Go dashboard credentials, opencode-bar compatible. "
            "workspaceId comes from https://opencode.ai/workspace/<wrk_ID>/go ; "
            "authCookie is the value of the 'auth' cookie for opencode.ai "
            "(DevTools -> Application -> Cookies). The cookie is a session "
            "credential: keep this file private and re-run --init when it "
            "expires."
        ),
        "workspaceId": workspace_id.strip(),
        "authCookie": auth_cookie.strip(),
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=2)
        f.write('\n')
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    return path


def init_opencode_go_config(argv):
    """`--init` handler: collect credentials, write the file, verify it works."""
    def arg_value(flag):
        if flag in argv:
            idx = argv.index(flag)
            if idx + 1 < len(argv):
                return argv[idx + 1].strip()
        return ''

    workspace_id = arg_value('--workspace-id')
    auth_cookie = arg_value('--auth-cookie')

    print("OpenCode Go — local credential file")
    print(f"  {OPENCODE_GO_CONFIG}\n")

    if not workspace_id:
        print("1) Log in at https://opencode.ai and open your Go dashboard.")
        print("   The URL is https://opencode.ai/workspace/wrk_XXXX/go —")
        print("   paste the whole URL or just the wrk_... part.")
        try:
            workspace_id = input("   workspaceId: ").strip()
        except EOFError:
            workspace_id = ''

    # Accept a pasted dashboard URL as well as a bare ID.
    found = re.search(r'(wrk_[A-Za-z0-9]+)', workspace_id)
    if found:
        workspace_id = found.group(1)

    if not auth_cookie:
        print("\n2) In the same tab: F12 -> Application -> Cookies ->")
        print("   https://opencode.ai -> copy the VALUE of the cookie named 'auth'.")
        try:
            # getpass keeps the session credential off the screen and out of
            # shell history.
            auth_cookie = getpass.getpass("   authCookie (hidden): ").strip()
        except EOFError:
            auth_cookie = ''

    if auth_cookie.startswith('auth='):
        auth_cookie = auth_cookie[len('auth='):]

    if not workspace_id or _is_placeholder(workspace_id):
        print("\nNo workspaceId given — nothing written.")
        return 1
    if not auth_cookie or _is_placeholder(auth_cookie):
        print("\nNo authCookie given — nothing written.")
        return 1

    path = write_opencode_go_config(workspace_id, auth_cookie)
    print(f"\nWrote {path}")

    print("Verifying against the dashboard...")
    try:
        windows = parse_opencode_go_windows(
            fetch_opencode_go_dashboard(workspace_id, auth_cookie))
    except Exception as e:
        print(f"  FAILED: {e}")
        print("  Check the workspace ID and that the cookie was copied whole.")
        return 2

    if not windows:
        print("  FAILED: page loaded but contained no usage windows.")
        print("  The cookie is most likely expired — copy a fresh one.")
        return 2

    for key, label in (('rolling', '5H   '), ('weekly', 'Week '), ('monthly', 'Month')):
        win = windows.get(key)
        if win:
            print(f"  {label}: {win['used_percent']:.0f}% used -> "
                  f"{win['remaining_percent']:.0f}% left")
    print("\nOK. Rainmeter will pick this up on the next run.")
    return 0


def fetch_opencode_go_dashboard(workspace_id, auth_cookie, timeout=8):
    """GET the OpenCode Go workspace dashboard page and return its HTML."""
    cookie_header = auth_cookie if 'auth=' in auth_cookie else f'auth={auth_cookie}'
    req = urllib.request.Request(
        OPENCODE_GO_DASHBOARD_URL.format(workspace_id=workspace_id),
        headers={
            'Accept': 'text/html,application/xhtml+xml',
            'Cookie': cookie_header,
            'User-Agent': _BROWSER_UA,
        },
    )
    context = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=context) as response:
        return response.read().decode('utf-8', errors='replace')


def parse_opencode_go_windows(page_html):
    """Extract the quota windows embedded in the dashboard HTML.

    Returns {"rolling"|"weekly"|"monthly": {"used_percent", "remaining_percent",
    "reset_in_seconds"}}. `remaining_percent` is 100 - usagePercent, because the
    dashboard reports consumption, not headroom.
    """
    text = html.unescape(page_html).replace('\\"', '"')
    number = r'"?(-?\d+(?:\.\d+)?)"?'
    windows = {}

    for key, field in OPENCODE_GO_WINDOWS:
        obj = re.search(
            r'["\']?' + re.escape(field) + r'["\']?\s*:\s*'
            r'(?:\$R\[\d+\]\s*=\s*)?\{([^{}]*)\}',
            text, re.DOTALL)
        if not obj:
            continue
        body = obj.group(1)
        used_m = re.search(r'["\']?usagePercent["\']?\s*:\s*' + number, body)
        if not used_m:
            continue
        reset_m = re.search(r'["\']?resetInSec["\']?\s*:\s*' + number, body)

        used = float(used_m.group(1))
        windows[key] = {
            'used_percent': used,
            'remaining_percent': max(0.0, 100.0 - used),
            'reset_in_seconds': int(float(reset_m.group(1))) if reset_m else None,
        }

    return windows


def _window_remaining(window):
    """Round a parsed window's remaining percent to an int, or None."""
    if not window:
        return None
    return int(round(max(0.0, float(window['remaining_percent']))))


def get_opencode_go_quota_via_dashboard():
    """opencode-bar style fetch. Returns (status, r5, wk, mo, source, error)."""
    workspace_id, auth_cookie, cred_source = get_opencode_go_credentials()
    if not (workspace_id and auth_cookie):
        return ("Unconfigured", None, None, None, "opencode-bar",
                "Run: python ai_quota.1m.py --init  (or fill workspaceId + "
                "authCookie in AI_Monitor/opencode-go.json)")

    source = f"opencode-bar ({cred_source})"
    try:
        page_html = fetch_opencode_go_dashboard(workspace_id, auth_cookie)
    except Exception as e:
        return "N/A", None, None, None, source, f"dashboard fetch failed: {e}"

    windows = parse_opencode_go_windows(page_html)
    if not windows:
        return ("Cookie Expired", None, None, None, source,
                "No usage windows in dashboard HTML — re-copy the opencode.ai "
                "auth cookie")

    return ("Active",
            _window_remaining(windows.get('rolling')),
            _window_remaining(windows.get('weekly')),
            _window_remaining(windows.get('monthly')),
            source, "None")


def get_opencode_go_quota_via_cli():
    """Fetch OpenCode Go rolling/weekly/monthly remaining % via opencode-quota CLI.

    Returns (status, remaining_5h_pct, remaining_wk_pct, remaining_mo_pct,
             source, error_string). Percentages are QUOTA LEFT (remaining),
    matching the Claude/Codex "remaining" semantics used elsewhere in this
    monitor. Returns ("N/A", 0, 0, 0, source, error) on any failure so the
    Rainmeter skin can render a safe fallback.
    """
    fallback_source = "opencode-quota"
    try:
        if not os.path.exists(OPENCODE_QUOTA_CLI):
            return "N/A", 0, 0, 0, fallback_source, f"CLI not found: {OPENCODE_QUOTA_CLI}"

        # Try the flat QuotaResult output first (--flat). Falls back to the
        # generic QuotaExport envelope when --flat is unavailable.
        cmd = ["node", OPENCODE_QUOTA_CLI, "show",
               "--json", "--provider", "opencode-go", "--flat"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        if proc.returncode not in (0, 2):
            # Exit 10/20/30 = cookie_expired/selector_failed/network_error
            return ("N/A", 0, 0, 0, fallback_source,
                    f"CLI exit {proc.returncode}: {proc.stderr.strip()[:200]}")

        data = json.loads(proc.stdout)
        status = (data.get("status") or "").lower()

        # Flat QuotaResult shape present?
        if "rolling" in data or "weekly" in data or "monthly" in data:
            def win_rem(win):
                if not win:
                    return None
                rem = win.get("remainingPercent")
                if rem is None:
                    used = win.get("usedPercent")
                    if used is None:
                        return None
                    rem = 100.0 - float(used)
                return int(round(max(0.0, float(rem))))

            r5 = win_rem(data.get("rolling"))
            wk = win_rem(data.get("weekly"))
            mo = win_rem(data.get("monthly"))

            if status == "ok" and (r5 is not None or wk is not None or mo is not None):
                display = "Active"
            elif status == "cookie_expired":
                display = "Cookie Expired"
            elif status == "selector_failed":
                display = "Dashboard Changed"
            elif status == "unavailable":
                display = "Unconfigured"
            else:
                display = "N/A"
            return (display,
                    r5 if r5 is not None else 0,
                    wk if wk is not None else 0,
                    mo if mo is not None else 0,
                    fallback_source, "None")

        # Fall back: generic QuotaExport envelope. Pull entries by window tag.
        prov = (data.get("providers") or {}).get("opencode-go") or {}
        if prov.get("status") == "unavailable":
            return "Unconfigured", 0, 0, 0, fallback_source, "None"
        if prov.get("status") == "error":
            return "N/A", 0, 0, 0, fallback_source, prov.get("error", "Unknown")

        entries = prov.get("entries") or []

        def find_rem(keywords):
            for e in entries:
                w = (e.get("window") or "").lower()
                n = (e.get("name") or "").lower()
                if any(k in w or k in n for k in keywords):
                    rem = e.get("percentRemaining")
                    if rem is None:
                        used = e.get("usedPercent")
                        if used is None:
                            continue
                        rem = 100.0 - float(used)
                    return int(round(max(0.0, float(rem))))
            return 0

        r5 = find_rem(["rolling", "5h"])
        wk = find_rem(["weekly"])
        mo = find_rem(["monthly"])
        display = "Active" if (r5 or wk or mo) else "Idle"
        return display, r5, wk, mo, fallback_source, "None"
    except subprocess.TimeoutExpired:
        return "N/A", 0, 0, 0, fallback_source, "CLI timeout"
    except Exception as e:
        return "N/A", 0, 0, 0, fallback_source, str(e)


def get_opencode_go_quota():
    """OpenCode Go remaining quota, opencode-bar first, opencode-quota CLI second.

    Returns (status, remaining_5h_pct, remaining_wk_pct, remaining_mo_pct,
             source, error_string) with percentages expressed as QUOTA LEFT.
    """
    status, r5, wk, mo, source, err = get_opencode_go_quota_via_dashboard()
    if status == "Active":
        return (status,
                r5 if r5 is not None else 0,
                wk if wk is not None else 0,
                mo if mo is not None else 0,
                source, err)

    # opencode-bar path unusable (no credentials, expired cookie, network) —
    # fall back to the local opencode-quota CLI before giving up.
    cli_status, cli_r5, cli_wk, cli_mo, cli_source, cli_err = get_opencode_go_quota_via_cli()
    if cli_status not in ("N/A", "Unconfigured"):
        return cli_status, cli_r5, cli_wk, cli_mo, cli_source, cli_err

    return status, 0, 0, 0, source, err


def get_opencode_quota(go_result=None):
    """OpenCode remaining quota — opencode-bar dashboard first, local JSON second.

    Returns (status, remaining_5h_pct, remaining_wk_pct, remaining_mo_pct,
             source, error_string).
    - All percentages are QUOTA LEFT (100 - percent_used), matching the
      Claude/Codex "remaining" semantics used elsewhere in this monitor.
    - `go_result` is the tuple from get_opencode_go_quota(), reused so the
      dashboard is fetched only once per run.
    """
    if go_result is not None:
        go_status, go_5h, go_wk, go_mo, go_source, go_err = go_result
        if go_status not in ("N/A", "Unconfigured"):
            return go_status, go_5h, go_wk, go_mo, go_source, go_err
        pending_err = go_err
    else:
        pending_err = "None"

    # Fallback: token estimates written by the local OpenUsage collector. These
    # are derived from local session files, not the cloud quota, so they only
    # stand in when the dashboard is unreachable.
    try:
        with open(USAGE_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        oc = (data.get("providers") or {}).get("opencode") or {}
        sess = oc.get("session") or {}
        wk = oc.get("weekly") or {}
        sess_used = float(sess.get("percent_used", 0) or 0)
        wk_used = float(wk.get("percent_used", 0) or 0)
        remaining_5h = int(round(max(0.0, 100.0 - sess_used)))
        remaining_wk = int(round(max(0.0, 100.0 - wk_used)))
        today_tokens = int((oc.get("today") or {}).get("tokens", 0) or 0)
        if today_tokens > 0:
            status = "Active (local)"
        elif sess_used == 0 and wk_used == 0:
            status = "Idle"
        else:
            status = "OK (local)"
        return (status, remaining_5h, remaining_wk, 0,
                "OpenUsage-Dashboard JSON", pending_err)
    except Exception as e:
        return "N/A", 0, 0, 0, "OpenUsage-Dashboard JSON", str(e)


def load_local_cache():
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_local_cache(cache_data):
    try:
        with open(CACHE_FILE, 'w', encoding='utf-8') as f:
            json.dump(cache_data, f, indent=2)
    except Exception:
        pass

def fetch_json(url, headers, timeout=4):
    req = urllib.request.Request(url, headers=headers)
    try:
        context = ssl.create_default_context()
        with urllib.request.urlopen(req, timeout=timeout, context=context) as response:
            return json.loads(response.read().decode('utf-8'))
    except Exception as e:
        return {"__error__": str(e)}

# ── Credential helpers ────────────────────────────────────────────────────────

def get_claude_token():
    if sys.platform == 'win32':
        # Claude Code on Windows stores credentials in ~/.claude/.credentials.json
        creds_path = os.path.expanduser('~/.claude/.credentials.json')
        try:
            with open(creds_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            return data.get('claudeAiOauth', {}).get('accessToken')
        except Exception:
            return None
    else:
        try:
            user = getpass.getuser()
            cmd = ["security", "find-generic-password",
                   "-s", "Claude Code-credentials", "-a", user, "-w"]
            output = subprocess.check_output(
                cmd, stderr=subprocess.DEVNULL, timeout=3).decode('utf-8').strip()
            data = json.loads(output)
            return data.get('claudeAiOauth', {}).get('accessToken')
        except Exception:
            return None

def fetch_claude_quota():
    token = get_claude_token()
    if not token:
        return {"error": "Token not found"}
    url = 'https://api.anthropic.com/api/oauth/usage'
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
        'anthropic-beta': 'claude-code-2025'
    }
    res = fetch_json(url, headers)
    if "__error__" in res:
        return {"error": res["__error__"]}
    try:
        limits = res.get('limits', [])
        session_limit = next((l for l in limits if l.get('group') == 'session'), None)
        weekly_limit  = next((l for l in limits if l.get('group') == 'weekly'),  None)

        five_hour_used = session_limit.get('percent') if session_limit else res.get('five_hour', {}).get('utilization')
        weekly_used    = weekly_limit.get('percent')  if weekly_limit  else res.get('seven_day', {}).get('utilization')

        five_hour_rem = 100 - int(five_hour_used) if five_hour_used is not None else None
        weekly_rem    = 100 - int(weekly_used)    if weekly_used    is not None else None

        return {"five_hour_rem": five_hour_rem, "weekly_rem": weekly_rem, "raw": res}
    except Exception as e:
        return {"error": str(e)}

def get_codex_token():
    try:
        auth_path = os.path.expanduser('~/.codex/auth.json')
        if not os.path.exists(auth_path):
            return None
        with open(auth_path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        tokens = raw.get('tokens')
        if isinstance(tokens, str):
            tokens = json.loads(tokens)
        return tokens.get('access_token') if tokens else None
    except Exception:
        return None

def fetch_codex_quota():
    token = get_codex_token()
    if not token:
        return {"error": "Codex auth.json not found"}
    url = 'https://chatgpt.com/backend-api/wham/usage'
    headers = {
        'Authorization': f'Bearer {token}',
        'User-Agent': 'OpenAI/Codex-CLI',
        'Accept': 'application/json'
    }
    res = fetch_json(url, headers)
    if "__error__" in res:
        return {"error": res["__error__"]}
    try:
        rl = res.get('rate_limit', {})
        pw = rl.get('primary_window')
        sw = rl.get('secondary_window')
        five_hour_used = pw.get('used_percent') if pw else None
        weekly_used    = sw.get('used_percent') if sw else None
        five_hour_rem  = 100 - int(five_hour_used) if five_hour_used is not None else None
        weekly_rem     = 100 - int(weekly_used)    if weekly_used    is not None else None
        return {"five_hour_rem": five_hour_rem, "weekly_rem": weekly_rem,
                "plan_type": res.get('plan_type'), "raw": res}
    except Exception as e:
        return {"error": str(e)}

# ── VS Code state.vscdb ───────────────────────────────────────────────────────

def get_db_path():
    if sys.platform == 'win32':
        return os.path.join(os.environ.get('APPDATA', ''), 'Code', 'User', 'globalStorage', 'state.vscdb')
    elif sys.platform == 'darwin':
        return os.path.expanduser('~/Library/Application Support/Code/User/globalStorage/state.vscdb')
    else:
        return os.path.expanduser('~/.config/Code/User/globalStorage/state.vscdb')

def query_vscdb(db_path, keys):
    if not os.path.exists(db_path):
        return {}
    results = {}
    conn = None
    try:
        db_uri = f"file:{db_path}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True)
        cursor = conn.cursor()
        placeholders = ', '.join(['?'] * len(keys))
        cursor.execute(f"SELECT key, value FROM ItemTable WHERE key IN ({placeholders});", keys)
        for key, value in cursor.fetchall():
            try:
                results[key] = json.loads(value)
            except Exception:
                results[key] = value
    except Exception as e:
        results['__error__'] = str(e)
    finally:
        if conn:
            conn.close()
    return results

# ── Subscription detail parsers ───────────────────────────────────────────────

def get_claude_details():
    claude_json_path = os.path.expanduser('~/.claude.json')
    if os.path.exists(claude_json_path):
        try:
            with open(claude_json_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            eligibility = data.get('passesEligibilityCache', {})
            for org_id, info in eligibility.items():
                rem = info.get('remaining_passes')
                lim = info.get('limit')
                if rem is not None and lim is not None:
                    return f"{rem}/{lim}", {
                        "Billing Type": data.get('oauthAccount', {}).get('billingType', 'Unknown'),
                        "Org Type":     data.get('oauthAccount', {}).get('organizationType', 'Unknown'),
                        "Created At":   data.get('oauthAccount', {}).get('subscriptionCreatedAt', 'Unknown'),
                        "Email":        data.get('oauthAccount', {}).get('emailAddress', 'Unknown'),
                        "Remaining":    rem,
                        "Limit":        lim
                    }
            oauth = data.get('oauthAccount', {})
            if oauth:
                billing_type = oauth.get('billingType')
                org_type     = oauth.get('organizationType', '')
                if billing_type == 'stripe_subscription':
                    status_name = "Pro" if "pro" in org_type.lower() else "Active"
                    return f"{status_name}(Monthly)", {
                        "Billing Type": billing_type,
                        "Org Type":     org_type,
                        "Created At":   oauth.get('subscriptionCreatedAt', 'Unknown'),
                        "Email":        oauth.get('emailAddress', 'Unknown')
                    }
                elif oauth.get('claudeCodeTrialEndsAt'):
                    return "Trial", {
                        "Trial Ends": oauth.get('claudeCodeTrialEndsAt'),
                        "Email":      oauth.get('emailAddress', 'Unknown')
                    }
                else:
                    return "Active", {"Email": oauth.get('emailAddress', 'Unknown')}
        except Exception:
            pass
    return "Inactive", {}

def get_codex_details(vscdb_data):
    codex_auth_path = os.path.expanduser('~/.codex/auth.json')
    if os.path.exists(codex_auth_path):
        try:
            with open(codex_auth_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            tokens = data.get('tokens')
            if isinstance(tokens, str):
                tokens = json.loads(tokens)
            elif tokens is None:
                tokens = {}
            plan_type        = data.get('chatgpt_plan_type') or tokens.get('chatgpt_plan_type')
            active_until_str = tokens.get('chatgpt_subscription_active_until')
            email            = tokens.get('email')
            details = {"Plan Type": plan_type or 'Unknown', "Email": email or 'Unknown'}
            if plan_type == 'plus' and active_until_str:
                details["Active Until"] = active_until_str
                try:
                    clean_until = active_until_str.split('+')[0]
                    until_dt = datetime.fromisoformat(clean_until)
                    if until_dt > datetime.utcnow():
                        return f"Plus(until {until_dt.strftime('%m-%d')})", details
                    else:
                        return "Plus(Expired)", details
                except Exception:
                    return "Plus(Active)", details
            elif plan_type:
                return f"{plan_type.capitalize()}(Active)", details
        except Exception:
            pass

    if 'openai.chatgpt' in vscdb_data:
        atom_state   = vscdb_data['openai.chatgpt'].get('persisted-atom-state', {})
        cloud_access = atom_state.get('codexCloudAccess')
        details = {"Source": "VS Code State (openai.chatgpt)"}
        if cloud_access == 'enabled_needs_setup':
            return "Active(Needs Setup)", details
        elif cloud_access == 'enabled':
            return "Active", details

    if 'GitHub.copilot-chat' in vscdb_data:
        copilot_sku = vscdb_data['GitHub.copilot-chat'].get('exp.github.copilot.sku')
        if copilot_sku == 'monthly_subscriber_quota':
            return "Copilot(Active)", {"Source": "VS Code State (copilot-chat)"}

    if vscdb_data.get('extensionsAssignmentFilterProvider.copilotSku') == 'monthly_subscriber_quota':
        return "Copilot(Active)", {"Source": "VS Code State (copilotSku)"}

    return "Inactive", {}

# ── Output helpers ────────────────────────────────────────────────────────────

RED    = '\033[91m'
YELLOW = '\033[93m'
GREEN  = '\033[92m'
BOLD   = '\033[1m'
GRAY   = '\033[90m'
RESET  = '\033[0m'

def pct_color(pct):
    if pct is None:
        return GRAY
    if pct < 20:
        return RED
    if pct < 50:
        return YELLOW
    return GREEN

def fmt_pct(pct):
    if pct is None:
        return f"{GRAY}N/A{RESET}"
    return f"{pct_color(pct)}{pct}%{RESET}"

def save_rainmeter_inc(cla_status, cla_5h, cla_wk, cla_details, claude_res,
                       cdx_status, cdx_5h, cdx_wk, cdx_details, codex_res,
                       vscdb_data,
                       oc_status="N/A", oc_5h=0, oc_wk=0, oc_mo=0,
                       oc_src="opencode-bar", oc_err="None",
                       oc_go_status="N/A", oc_go_5h=0, oc_go_wk=0, oc_go_mo=0,
                       oc_go_src="opencode-bar", oc_go_err="None"):
    try:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        inc_path = os.path.join(script_dir, 'ai_quota_status.inc')

        lines = ["[Variables]"]
        lines.append(f"ClaudeStatus={cla_status}")
        lines.append(f"Claude5H={cla_5h if cla_5h is not None else 0}")
        lines.append(f"ClaudeWk={cla_wk if cla_wk is not None else 0}")

        billing_type = cla_details.get("Billing Type", "N/A")
        org_type = cla_details.get("Org Type", "N/A")
        created_at = cla_details.get("Created At", "N/A")
        email = cla_details.get("Email", "N/A")
        cla_err = claude_res.get("error", "None") or "None"

        lines.append(f"ClaudeBillingType={billing_type}")
        lines.append(f"ClaudeOrgType={org_type}")
        lines.append(f"ClaudeCreatedAt={created_at}")
        lines.append(f"ClaudeEmail={email}")
        lines.append(f"ClaudeError={cla_err}")

        lines.append(f"CodexStatus={cdx_status}")
        lines.append(f"Codex5H={cdx_5h if cdx_5h is not None else 0}")
        lines.append(f"CodexWk={cdx_wk if cdx_wk is not None else 0}")

        source = cdx_details.get("Source", "N/A")
        cdx_err = codex_res.get("error", "None") or "None"

        lines.append(f"CodexSource={source}")
        lines.append(f"CodexError={cdx_err}")

        lines.append(f"OpenCodeStatus={oc_status}")
        lines.append(f"OpenCode5H={oc_5h if oc_5h is not None else 0}")
        lines.append(f"OpenCodeWk={oc_wk if oc_wk is not None else 0}")
        lines.append(f"OpenCodeMo={oc_mo if oc_mo is not None else 0}")
        lines.append(f"OpenCodeError={oc_err}")
        lines.append(f"OpenCodeSource={oc_src}")

        # OpenCode Go (cloud dashboard) — rolling(5h) / weekly / monthly.
        # Kept for compatibility; identical to the OpenCode* values above
        # whenever the opencode-bar dashboard fetch succeeds.
        lines.append(f"OpenCodeGoStatus={oc_go_status}")
        lines.append(f"OpenCodeGo5H={oc_go_5h if oc_go_5h is not None else 0}")
        lines.append(f"OpenCodeGoWk={oc_go_wk if oc_go_wk is not None else 0}")
        lines.append(f"OpenCodeGoMo={oc_go_mo if oc_go_mo is not None else 0}")
        lines.append(f"OpenCodeGoSource={oc_go_src}")
        lines.append(f"OpenCodeGoError={oc_go_err}")

        db_connected = 1 if '__error__' not in vscdb_data else 0
        db_error = vscdb_data.get('__error__', "None")

        lines.append(f"DBConnected={db_connected}")
        lines.append(f"DBError={db_error}")
        lines.append(f"Timestamp={datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        with open(inc_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
    except Exception as e:
        sys.stderr.write(f"Failed to save Rainmeter variables: {e}\n")

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if '--init' in sys.argv:
        sys.exit(init_opencode_go_config(sys.argv))

    db_path = get_db_path()
    target_keys = [
        'Anthropic.claude-code',
        'openai.chatgpt',
        'GitHub.copilot-chat',
        'extensionsAssignmentFilterProvider.copilotSku'
    ]
    vscdb_data = query_vscdb(db_path, target_keys)

    cla_status, cla_details = get_claude_details()
    if cla_status == "Inactive" and 'Anthropic.claude-code' in vscdb_data:
        cla_status = "Active"
        cla_details = {"Source": "VS Code State (claude-code)"}
    cdx_status, cdx_details = get_codex_details(vscdb_data)

    cache = load_local_cache()
    claude_res = fetch_claude_quota()
    codex_res  = fetch_codex_quota()
    go_result = get_opencode_go_quota()
    oc_go_status, oc_go_5h, oc_go_wk, oc_go_mo, oc_go_src, oc_go_err = go_result
    oc_status, oc_5h, oc_wk, oc_mo, oc_src, oc_err = get_opencode_quota(go_result)

    updated = False
    if "error" not in claude_res:
        cache["claude"] = {
            "five_hour_rem": claude_res["five_hour_rem"],
            "weekly_rem":    claude_res["weekly_rem"],
            "timestamp":     datetime.now().isoformat()
        }
        updated = True
    if "error" not in codex_res:
        cache["codex"] = {
            "five_hour_rem": codex_res["five_hour_rem"],
            "weekly_rem":    codex_res["weekly_rem"],
            "plan_type":     codex_res.get("plan_type"),
            "timestamp":     datetime.now().isoformat()
        }
        updated = True
    if updated:
        save_local_cache(cache)

    cla_5h = cache.get("claude", {}).get("five_hour_rem")
    cla_wk = cache.get("claude", {}).get("weekly_rem")
    cdx_5h = cache.get("codex", {}).get("five_hour_rem")
    cdx_wk = cache.get("codex", {}).get("weekly_rem")

    save_rainmeter_inc(cla_status, cla_5h, cla_wk, cla_details, claude_res,
                       cdx_status, cdx_5h, cdx_wk, cdx_details, codex_res,
                       vscdb_data,
                       oc_status=oc_status, oc_5h=oc_5h, oc_wk=oc_wk, oc_mo=oc_mo,
                       oc_src=oc_src, oc_err=oc_err,
                       oc_go_status=oc_go_status, oc_go_5h=oc_go_5h,
                       oc_go_wk=oc_go_wk, oc_go_mo=oc_go_mo,
                       oc_go_src=oc_go_src, oc_go_err=oc_go_err)

    if '--rainmeter' in sys.argv:
        lines = []
        lines.append(f"ClaudeStatus={cla_status}")
        lines.append(f"Claude5H={cla_5h if cla_5h is not None else 0}")
        lines.append(f"ClaudeWk={cla_wk if cla_wk is not None else 0}")
        billing_type = cla_details.get("Billing Type", "N/A")
        org_type = cla_details.get("Org Type", "N/A")
        created_at = cla_details.get("Created At", "N/A")
        email = cla_details.get("Email", "N/A")
        cla_err = claude_res.get("error", "None") or "None"
        lines.append(f"ClaudeBillingType={billing_type}")
        lines.append(f"ClaudeOrgType={org_type}")
        lines.append(f"ClaudeCreatedAt={created_at}")
        lines.append(f"ClaudeEmail={email}")
        lines.append(f"ClaudeError={cla_err}")
        
        lines.append(f"CodexStatus={cdx_status}")
        lines.append(f"Codex5H={cdx_5h if cdx_5h is not None else 0}")
        lines.append(f"CodexWk={cdx_wk if cdx_wk is not None else 0}")
        source = cdx_details.get("Source", "N/A")
        cdx_err = codex_res.get("error", "None") or "None"
        lines.append(f"CodexSource={source}")
        lines.append(f"CodexError={cdx_err}")

        lines.append(f"OpenCodeStatus={oc_status}")
        lines.append(f"OpenCode5H={oc_5h if oc_5h is not None else 0}")
        lines.append(f"OpenCodeWk={oc_wk if oc_wk is not None else 0}")
        lines.append(f"OpenCodeMo={oc_mo if oc_mo is not None else 0}")
        lines.append(f"OpenCodeError={oc_err}")
        lines.append(f"OpenCodeSource={oc_src}")

        # OpenCode Go (cloud dashboard) — rolling(5h) / weekly / monthly.
        # Kept for compatibility; identical to the OpenCode* values above
        # whenever the opencode-bar dashboard fetch succeeds.
        lines.append(f"OpenCodeGoStatus={oc_go_status}")
        lines.append(f"OpenCodeGo5H={oc_go_5h if oc_go_5h is not None else 0}")
        lines.append(f"OpenCodeGoWk={oc_go_wk if oc_go_wk is not None else 0}")
        lines.append(f"OpenCodeGoMo={oc_go_mo if oc_go_mo is not None else 0}")
        lines.append(f"OpenCodeGoSource={oc_go_src}")
        lines.append(f"OpenCodeGoError={oc_go_err}")

        db_connected = 1 if '__error__' not in vscdb_data else 0
        db_error = vscdb_data.get('__error__', "None")
        lines.append(f"DBConnected={db_connected}")
        lines.append(f"DBError={db_error}")
        lines.append(f"Timestamp={datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print('\n'.join(lines))
        return

    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"{BOLD}=== AI Quota Monitor ==={RESET}  {GRAY}{now}{RESET}")
    print()

    # Claude section
    print(f"{BOLD}Claude Code{RESET}  [{cla_status}]")
    print(f"  5H   Quota : {fmt_pct(cla_5h)} remaining")
    print(f"  Week Quota : {fmt_pct(cla_wk)} remaining")
    if cla_details:
        for k, v in cla_details.items():
            print(f"  {GRAY}{k}: {v}{RESET}")
    print(f"  {GRAY}Config: {os.path.expanduser('~/.claude.json')}{RESET}")
    print()

    # Codex section
    print(f"{BOLD}Codex{RESET}  [{cdx_status}]")
    print(f"  5H   Quota : {fmt_pct(cdx_5h)} remaining")
    print(f"  Week Quota : {fmt_pct(cdx_wk)} remaining")
    if cdx_details:
        for k, v in cdx_details.items():
            print(f"  {GRAY}{k}: {v}{RESET}")
    print(f"  {GRAY}Config: {os.path.expanduser('~/.codex')}{RESET}")
    print()

    # OpenCode section (cloud dashboard, opencode-bar style)
    print(f"{BOLD}OpenCode{RESET}  [{oc_status}]")
    print(f"  5H    Quota : {fmt_pct(oc_5h)} remaining")
    print(f"  Week  Quota : {fmt_pct(oc_wk)} remaining")
    print(f"  Month Quota : {fmt_pct(oc_mo)} remaining")
    print(f"  {GRAY}Source: {oc_src}{RESET}")
    if oc_err and oc_err != "None":
        print(f"  {GRAY}Error: {oc_err}{RESET}")
    print()

    # OpenCode Go section (same dashboard, kept for compatibility)
    print(f"{BOLD}OpenCode Go{RESET}  [{oc_go_status}]")
    print(f"  5H   Quota : {fmt_pct(oc_go_5h)} remaining")
    print(f"  Week Quota : {fmt_pct(oc_go_wk)} remaining")
    print(f"  Month Quota : {fmt_pct(oc_go_mo)} remaining")
    print(f"  {GRAY}Source: {oc_go_src}{RESET}")
    if oc_go_err and oc_go_err != "None":
        print(f"  {GRAY}Error: {oc_go_err}{RESET}")
    print()

    # Diagnostics
    db_ok = "Connected" if '__error__' not in vscdb_data else f"Error: {vscdb_data['__error__']}"
    print(f"{GRAY}OS: {sys.platform}  |  DB: {os.path.basename(db_path)}  |  {db_ok}{RESET}")
    print(f"{GRAY}Cache: {CACHE_FILE}{RESET}")
    if "error" in claude_res:
        print(f"{GRAY}Claude fetch: {claude_res['error']}{RESET}")
    if "error" in codex_res:
        print(f"{GRAY}Codex  fetch: {codex_res['error']}{RESET}")


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        import traceback
        try:
            with open(_DEBUG_LOG, 'w', encoding='utf-8') as f:
                f.write(f"Error at {datetime.now()}:\n")
                traceback.print_exc(file=f)
        except Exception:
            pass
        print(f"Error: {e}")
        print(f"Log: {_DEBUG_LOG}")
