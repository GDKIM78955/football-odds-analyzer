# ==================== PART 1 시작 ====================
import base64
import io
import math
import os
import re
from collections import Counter, deque
import requests
import streamlit as st
import pandas as pd
import numpy as np
from google.auth.transport.requests import Request
from database import get_gspread_client, load_sheet_data
from infographics import render_clipboard_component, build_disclaimer_table
from tabs.tab2_scanner import (
    HC_OPTIONS, OU_OPTIONS, format_hc_label,
    sort_hc_lines, parse_hc_lines, parse_ou_line
)
from tabs.tab3_analysis import normalize_bm_dataframe, get_t3_preprocessed_bm_v3

LOGO_FOLDER_ID = "1jhKbgnrWEK3t0rQuP9OYTryYrI56Ujye"
SAME_ODDS_TOL = 0.03

INTL_LEAGUE_KEYWORDS = [
    "챔피언스", "챔스", "유로파", "컨퍼런스", "ucl", "uel", "uecl",
    "acl", "afc", "코파", "리베르타도레스", "수다메리카나",
    "월드컵", "유로", "네이션스", "아시안컵", "a매치", "국제", "클럽월드컵"
]

GRADE_FORMULA_DESC = (
    "공격(ATK)·수비(DEF)·주도(CTL)·결정(FIN)·멘탈(MNT)·배당가치(VAL) 6개 항목 평균 "
    "(표준 50점 기준 | S:82↑ · A+:74↑ · A:66↑ · B+:58↑ · B:50↑ · C:42↑ · D:42↓)"
)


def _is_international_league(league_name):
    s = str(league_name).strip().lower()
    return any(k in s for k in INTL_LEAGUE_KEYWORDS)


def _to_float(val, default=0.0):
    try:
        s = str(val).replace("%", "").replace(",", "").strip()
        if not s or s == "-" or s.lower() == "nan":
            return default
        return float(s)
    except Exception:
        return default


def _get_row_date(r, default="-"):
    """시트 컬럼명이 '경기날짜' 또는 '날짜' 어느 쪽이든 누락 없이 추출"""
    for k in ("경기날짜", "날짜", "Date", "date"):
        v = str(r.get(k, "")).strip()
        if v and v != "-" and v.lower() != "nan":
            return v
    return default


def _parse_line_float(val, default=None):
    """핸디캡/언오버 문자열에서 숫자 추출"""
    if val is None:
        return default
    s = str(val).strip()
    if not s or s == "-" or s.lower() == "nan":
        return default
    m = re.search(r"[+-]?\d+(?:\.\d+)?", s)
    if not m:
        return default
    try:
        return float(m.group(0))
    except Exception:
        return default


def _norm_team_key(name):
    return re.sub(r"[\s_\-\.]", "", str(name)).lower()


def _norm_date(d_str):
    """날짜 문자열을 YYYYMMDD 형태로 정규화"""
    s = str(d_str).strip()
    nums = re.findall(r"\d+", s)
    if len(nums) >= 3:
        y, m, d = nums[0], nums[1].zfill(2), nums[2].zfill(2)
        if len(y) == 2:
            y = "20" + y
        return f"{y}{m}{d}"
    digits = "".join(nums)
    if len(digits) == 6:
        return "20" + digits
    return digits if digits else s


def _poisson_xpts(xg, xga):
    """포아송 분포 기반 경기당 기대승점(xPts) 계산"""
    if xg <= 0 and xga <= 0:
        return 1.0
    max_g = 8
    p_h = [math.exp(-xg) * (xg ** k) / math.factorial(k) for k in range(max_g)]
    p_a = [math.exp(-xga) * (xga ** k) / math.factorial(k) for k in range(max_g)]
    win_p, draw_p = 0.0, 0.0
    for i in range(max_g):
        for j in range(max_g):
            prob = p_h[i] * p_a[j]
            if i > j: win_p += prob
            elif i == j: draw_p += prob
    return win_p * 3.0 + draw_p * 1.0


def _poisson_match_probs(lam_h, lam_a, ou_line=2.5, hc_line=-1.0):
    """두 팀 기대득점 기반 포아송 승/무/패, 오버, 핸디, TOP3 스코어 계산"""
    lam_h = max(0.2, min(4.5, float(lam_h)))
    lam_a = max(0.2, min(4.5, float(lam_a)))
    max_g = 7
    ph = [math.exp(-lam_h) * (lam_h ** k) / math.factorial(k) for k in range(max_g)]
    pa = [math.exp(-lam_a) * (lam_a ** k) / math.factorial(k) for k in range(max_g)]

    hw, dr, aw, ov, hc_w = 0.0, 0.0, 0.0, 0.0, 0.0
    scores = []
    for i in range(max_g):
        for j in range(max_g):
            pr = ph[i] * pa[j]
            scores.append((f"{i}:{j}", pr))
            if i > j: hw += pr
            elif i == j: dr += pr
            else: aw += pr
            if (i + j) > ou_line: ov += pr
            if (i + hc_line) > j: hc_w += pr

    tot = hw + dr + aw
    if tot > 0:
        hw, dr, aw = hw / tot, dr / tot, aw / tot
    scores.sort(key=lambda x: x[1], reverse=True)
    top3 = [(sc, round(pr * 100, 1)) for sc, pr in scores[:3]]
    return {
        "lam_h": round(lam_h, 2), "lam_a": round(lam_a, 2),
        "hw_pct": round(hw * 100, 1), "dr_pct": round(dr * 100, 1), "aw_pct": round(aw * 100, 1),
        "ov_pct": round(ov * 100, 1), "hc_w_pct": round(hc_w * 100, 1),
        "top3_scores": top3
    }


def _calc_ev_badges(poiss, bm_h, bm_d, bm_a):
    """예측 확률 vs 배트맨 배당 기반 가치 배당(+EV) 탐지"""
    badges = []
    ev_detail = []
    for label, prob_pct, odd in [
        ("홈승", poiss["hw_pct"], bm_h),
        ("무승부", poiss["dr_pct"], bm_d),
        ("원정승", poiss["aw_pct"], bm_a),
    ]:
        if odd and odd >= 1.05:
            ev_pct = round(((prob_pct / 100.0) * odd - 1.0) * 100, 1)
            ev_detail.append((label, odd, prob_pct, ev_pct))
            if ev_pct >= 5.0:
                badges.append(f"💎 {label} +EV({ev_pct:+.1f}%)")
    return badges, ev_detail


def _calc_odds_divergence_signal(bm_odds, ov_odds_dict):
    """배트맨 vs 해외 업체 환급률 보정 확률 괴리 & 해외 평균 배당/편차 시그널 산출"""
    bm_h, bm_d, bm_a = bm_odds
    valid_ov = [v for v in (ov_odds_dict or {}).values() if v and v[0] >= 1.01 and v[1] >= 1.01 and v[2] >= 1.01]
    if not valid_ov:
        return {
            "tags": [], "summary": "-", "has_conflict": False,
            "ov_cnt": 0, "ov_avg": (0.0, 0.0, 0.0), "bm_diff": (0.0, 0.0, 0.0)
        }

    ov_hs = [v[0] for v in valid_ov]
    ov_ds = [v[1] for v in valid_ov]
    ov_as = [v[2] for v in valid_ov]
    avg_oh = round(float(np.mean(ov_hs)), 2)
    avg_od = round(float(np.mean(ov_ds)), 2)
    avg_oa = round(float(np.mean(ov_as)), 2)

    bm_diff = (
        round(bm_h - avg_oh, 2) if bm_h >= 1.01 else 0.0,
        round(bm_d - avg_od, 2) if bm_d >= 1.01 else 0.0,
        round(bm_a - avg_oa, 2) if bm_a >= 1.01 else 0.0,
    )

    tags = []
    detail_parts = []
    has_conflict = False

    if bm_h >= 1.01 and bm_d >= 1.01 and bm_a >= 1.01:
        bm_inv = (1.0 / bm_h) + (1.0 / bm_d) + (1.0 / bm_a)
        ov_inv = (1.0 / avg_oh) + (1.0 / avg_od) + (1.0 / avg_oa)
        if bm_inv > 0 and ov_inv > 0:
            bm_ph = ((1.0 / bm_h) / bm_inv) * 100.0
            bm_pa = ((1.0 / bm_a) / bm_inv) * 100.0
            ov_ph = ((1.0 / avg_oh) / ov_inv) * 100.0
            ov_pa = ((1.0 / avg_oa) / ov_inv) * 100.0
            diff_h = round(bm_ph - ov_ph, 1)
            diff_a = round(bm_pa - ov_pa, 1)

            if diff_h >= 1.8:
                tags.append(f"🛡️ 배트맨 홈경계({diff_h:+.1f}%p)")
                detail_parts.append(f"배트맨 홈승 경계(해외 대비 {diff_h:+.1f}%p)")
            elif diff_h <= -1.8:
                tags.append(f"💎 배트맨 홈가치({diff_h:+.1f}%p)")
                detail_parts.append(f"배트맨 홈승 배당 메리트(해외 대비 {diff_h:+.1f}%p)")

            if diff_a >= 1.8:
                tags.append(f"🛡️ 배트맨 원정경계({diff_a:+.1f}%p)")
                detail_parts.append(f"배트맨 원정승 경계(해외 대비 {diff_a:+.1f}%p)")
            elif diff_a <= -1.8:
                tags.append(f"💎 배트맨 원정가치({diff_a:+.1f}%p)")
                detail_parts.append(f"배트맨 원정승 배당 메리트(해외 대비 {diff_a:+.1f}%p)")

    if len(valid_ov) >= 3:
        std_h = float(np.std(ov_hs))
        std_a = float(np.std(ov_as))
        cv_h = std_h / max(1.0, avg_oh)
        cv_a = std_a / max(1.0, avg_oa)
        if cv_h >= 0.045 or cv_a >= 0.045:
            has_conflict = True
            tags.append("⚠️ 해외 의견충돌")
            detail_parts.append(f"해외 {len(valid_ov)}사 배당 편차 확대(σ홈 {std_h:.2f} / σ원 {std_a:.2f})")

    avg_str = f"해외 {len(valid_ov)}사 평균 {avg_oh:.2f} / {avg_od:.2f} / {avg_oa:.2f}"
    summary = f"{avg_str} — " + (" · ".join(detail_parts) if detail_parts else "배트맨·해외 배당 흐름 일치")
    return {
        "tags": tags, "summary": summary, "has_conflict": has_conflict,
        "ov_cnt": len(valid_ov), "ov_avg": (avg_oh, avg_od, avg_oa), "bm_diff": bm_diff
    }


def _calc_payout_margin_info(bm_h, bm_d, bm_a, ov_odds_dict):
    """[H] 배트맨 환급률 및 해외 평균 환급률 대비 마진 우위 산출"""
    if bm_h < 1.01 or bm_d < 1.01 or bm_a < 1.01:
        return {"bm_pay": None, "margin_diff": None, "badge": "-", "text": "-"}
    bm_pay = round((1.0 / ((1.0 / bm_h) + (1.0 / bm_d) + (1.0 / bm_a))) * 100.0, 2)
    valid_ov = [v for v in (ov_odds_dict or {}).values() if v and v[0] >= 1.01 and v[1] >= 1.01 and v[2] >= 1.01]
    if valid_ov:
        ov_pays = [(1.0 / ((1.0 / v[0]) + (1.0 / v[1]) + (1.0 / v[2]))) * 100.0 for v in valid_ov]
        avg_ov_pay = round(float(np.mean(ov_pays)), 2)
        diff = round(bm_pay - avg_ov_pay, 2)
        is_honey = (bm_pay >= 88.0) or (diff >= -6.5)
        badge = f"🍯 우위마진({bm_pay:.1f}%)" if is_honey else f"{bm_pay:.1f}% ({diff:+.1f}%p)"
        return {"bm_pay": bm_pay, "margin_diff": diff, "badge": badge, "text": f"환급 {bm_pay:.1f}% (해외대비 {diff:+.2f}%p)"}
    badge = f"🍯 우위마진({bm_pay:.1f}%)" if bm_pay >= 88.0 else f"{bm_pay:.1f}%"
    return {"bm_pay": bm_pay, "margin_diff": None, "badge": badge, "text": f"환급 {bm_pay:.1f}%"}


def _clip(v, lo=10.0, hi=99.0):
    return round(max(lo, min(hi, float(v))), 1)


def _calc_grade(avg_score):
    if avg_score >= 82: return "S", "#f59e0b"
    if avg_score >= 74: return "A+", "#38bdf8"
    if avg_score >= 66: return "A", "#2563eb"
    if avg_score >= 58: return "B+", "#10b981"
    if avg_score >= 50: return "B", "#22c55e"
    if avg_score >= 42: return "C", "#eab308"
    return "D", "#e11d48"


@st.cache_data(ttl=1800, show_spinner=False)
def _load_drive_logo_map(folder_id):
    """구글 드라이브 로고 폴더(하위 폴더 1단계 포함)에서 {팀명: 이미지URL} 딕셔너리 생성"""
    logo_map = {}
    try:
        client = get_gspread_client()
        if not client:
            return logo_map
        creds = getattr(client, "auth", None) or getattr(getattr(client, "http_client", None), "auth", None)
        if creds is None:
            return logo_map
        if hasattr(creds, "valid") and not creds.valid:
            creds.refresh(Request())
        token = getattr(creds, "token", None) or getattr(creds, "access_token", None)
        if not token:
            return logo_map

        headers = {"Authorization": f"Bearer {token}"}

        def _fetch_folder_items(fid):
            items, page_token = [], None
            while True:
                params = {
                    "q": f"'{fid}' in parents and trashed = false",
                    "fields": "nextPageToken, files(id, name, mimeType)",
                    "pageSize": 1000,
                    "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true",
                }
                if page_token:
                    params["pageToken"] = page_token
                resp = requests.get("https://www.googleapis.com/drive/v3/files", headers=headers, params=params, timeout=10)
                if resp.status_code != 200:
                    break
                data = resp.json()
                items.extend(data.get("files", []))
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
            return items

        root_items = _fetch_folder_items(folder_id)
        all_files, sub_folders = [], []
        for it in root_items:
            if it.get("mimeType") == "application/vnd.google-apps.folder":
                sub_folders.append(it["id"])
            else:
                all_files.append(it)
        for sf_id in sub_folders:
            all_files.extend(_fetch_folder_items(sf_id))

        for f in all_files:
            mime, fname, fid = str(f.get("mimeType", "")), str(f.get("name", "")), str(f.get("id", ""))
            if not fid or not fname:
                continue
            if mime.startswith("image/") or fname.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")):
                base_name = os.path.splitext(fname)[0].strip()
                img_url = f"https://lh3.googleusercontent.com/d/{fid}=w160"
                logo_map[base_name] = img_url
                logo_map[_norm_team_key(base_name)] = img_url
    except Exception:
        pass
    return logo_map


def _get_team_logo_url(logo_map, team_name):
    if not logo_map or not team_name:
        return ""
    t_clean = str(team_name).strip()
    return logo_map.get(t_clean) or logo_map.get(_norm_team_key(t_clean), "")


@st.cache_data(ttl=1800, show_spinner=False)
def _make_transparent_logo_data_uri(img_url, tolerance=38):
    """네 모서리 바깥쪽 배경색만 감지해 투명 PNG(base64)로 변환"""
    if not img_url:
        return ""
    try:
        from PIL import Image
        resp = requests.get(img_url, timeout=10)
        if resp.status_code != 200:
            return img_url
        img = Image.open(io.BytesIO(resp.content)).convert("RGBA")
        w, h = img.size
        if w == 0 or h == 0:
            return img_url
        px = img.load()
        corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
        if all(c[3] < 20 for c in corners):
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"

        opaque = [c for c in corners if c[3] >= 20]
        bg_r, bg_g, bg_b = int(np.mean([c[0] for c in opaque])), int(np.mean([c[1] for c in opaque])), int(np.mean([c[2] for c in opaque]))

        def _is_bg(r, g, b, a):
            return True if a < 20 else (abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b)) <= (tolerance * 3)

        visited = [[False] * w for _ in range(h)]
        q = deque()
        for sx, sy in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
            if _is_bg(*px[sx, sy]):
                visited[sy][sx] = True
                q.append((sx, sy))
        while q:
            cx, cy = q.popleft()
            px[cx, cy] = (0, 0, 0, 0)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = cx + dx, cy + dy
                if 0 <= nx < w and 0 <= ny < h and not visited[ny][nx] and _is_bg(*px[nx, ny]):
                    visited[ny][nx] = True
                    q.append((nx, ny))
        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return f"data:image/png;base64,{base64.b64encode(buf.getvalue()).decode('utf-8')}"
    except Exception:
        return img_url


@st.cache_data(ttl=300, show_spinner=False)
def _build_odds_lookups_cached(spreadsheet_id, overseas_bookmakers_tuple):
    """3번 탭의 검증된 get_t3_preprocessed_bm_v3를 활용해 전체 배당사 룩업 생성"""
    def _extract_lookup_from_prep(prep):
        by_dt, by_sn, by_pair = {}, {}, {}
        if prep is None:
            return by_dt, by_sn, by_pair
        df_v = prep["df"]
        cols = list(df_v.columns)
        sn_c = next((c for c in cols if "시즌" in c), cols[0] if len(cols) > 0 else None)
        dt_c = next((c for c in cols if any(k in c for k in ["경기날짜", "날짜", "Date"])), cols[2] if len(cols) > 2 else None)
        hm_c = next((c for c in cols if "홈팀" in c), cols[3] if len(cols) > 3 else None)
        aw_c = next((c for c in cols if "원정팀" in c), cols[4] if len(cols) > 4 else None)
        if not (hm_c and aw_c):
            return by_dt, by_sn, by_pair

        for _, r in df_v.iterrows():
            hm = str(r.get(hm_c, "")).strip()
            aw = str(r.get(aw_c, "")).strip()
            hv, dv, av = float(r["H_num"]), float(r["D_num"]), float(r["A_num"])
            if hm and aw and hv >= 1.01 and dv >= 1.01 and av >= 1.01:
                dt = _norm_date(r.get(dt_c, "")) if dt_c else ""
                sn = str(r.get(sn_c, "")).strip() if sn_c else ""
                if dt: by_dt[(dt, hm, aw)] = (hv, dv, av)
                if sn: by_sn[(sn, hm, aw)] = (hv, dv, av)
                by_pair[(hm, aw)] = (hv, dv, av)
        return by_dt, by_sn, by_pair

    bm_prep = get_t3_preprocessed_bm_v3("배트맨", spreadsheet_id)
    bm_lookup = _extract_lookup_from_prep(bm_prep)

    ov_dt_acc, ov_sn_acc, ov_pair_acc = {}, {}, {}
    for obm in overseas_bookmakers_tuple:
        o_prep = get_t3_preprocessed_bm_v3(obm, spreadsheet_id)
        o_dt, o_sn, o_pair = _extract_lookup_from_prep(o_prep)
        for k, v in o_dt.items(): ov_dt_acc.setdefault(k, []).append(v)
        for k, v in o_sn.items(): ov_sn_acc.setdefault(k, []).append(v)
        for k, v in o_pair.items(): ov_pair_acc.setdefault(k, []).append(v)

    def _agg_dict(acc):
        res = {}
        for k, lst in acc.items():
            hs, ds, as_ = [x[0] for x in lst], [x[1] for x in lst], [x[2] for x in lst]
            res[k] = (
                round(float(np.mean(hs)), 3),
                round(float(np.mean(ds)), 3),
                round(float(np.mean(as_)), 3),
                round(float(np.std(hs)), 4) if len(hs) >= 2 else -1.0,
                round(float(np.std(as_)), 4) if len(as_) >= 2 else -1.0,
            )
        return res

    ov_lookup = (_agg_dict(ov_dt_acc), _agg_dict(ov_sn_acc), _agg_dict(ov_pair_acc))
    return bm_lookup, ov_lookup


def _lookup_odds(lookup_tuple, norm_dt, sn, hm, aw):
    by_dt, by_sn, by_pair = lookup_tuple
    if (norm_dt, hm, aw) in by_dt: return by_dt[(norm_dt, hm, aw)]
    if (sn, hm, aw) in by_sn: return by_sn[(sn, hm, aw)]
    return by_pair.get((hm, aw))


def _query_t3_single_bookmaker(bm_name, spreadsheet_id, h, d, a, tol=SAME_ODDS_TOL):
    """3번 탭(tab3_analysis.py)과 100% 동일한 조건으로 단일 업체 동일배당 매칭"""
    if h <= 1.0 or d <= 1.0 or a <= 1.0:
        return None
    prep = get_t3_preprocessed_bm_v3(bm_name, spreadsheet_id)
    if prep is None:
        return None
    df_work = prep["df"]
    res_col = prep["res_col"]
    eps = tol + 1e-6
    cond = (
        (df_work["H_num"] >= h - eps) & (df_work["H_num"] <= h + eps) &
        (df_work["D_num"] >= d - eps) & (df_work["D_num"] <= d + eps) &
        (df_work["A_num"] >= a - eps) & (df_work["A_num"] <= a + eps)
    )
    matched = df_work[cond]
    n = len(matched)
    if n == 0:
        return None
    res_c = matched[res_col].value_counts()
    h_c = int(res_c.get("홈승", 0))
    d_c = int(res_c.get("무승부", 0))
    a_c = int(res_c.get("원정승", 0))
    return {
        "n": n, "h_c": h_c, "d_c": d_c, "a_c": a_c,
        "h_pct": round((h_c / n) * 100, 1),
        "d_pct": round((d_c / n) * 100, 1),
        "a_pct": round((a_c / n) * 100, 1),
    }


def _query_all_bookmakers_same_odds(spreadsheet_id, overseas_bookmakers, bm_odds, ov_odds_dict, tol=SAME_ODDS_TOL):
    """배트맨 + 해외 전체 북메이커 각각 자기 배당으로 ±0.03 매칭 후 합산"""
    bm_h, bm_d, bm_a = bm_odds
    bm_so = _query_t3_single_bookmaker("배트맨", spreadsheet_id, bm_h, bm_d, bm_a, tol=tol)

    ov_n = ov_h = ov_d = ov_a = 0
    matched_bms = 0
    for obm in overseas_bookmakers:
        o_odds = (ov_odds_dict or {}).get(obm)
        if not o_odds:
            continue
        st_o = _query_t3_single_bookmaker(obm, spreadsheet_id, o_odds[0], o_odds[1], o_odds[2], tol=tol)
        if st_o:
            matched_bms += 1
            ov_n += st_o["n"]
            ov_h += st_o["h_c"]
            ov_d += st_o["d_c"]
            ov_a += st_o["a_c"]

    ov_so = None
    if ov_n > 0:
        ov_so = {
            "n": ov_n, "bms": matched_bms,
            "h_pct": round((ov_h / ov_n) * 100, 1),
            "d_pct": round((ov_d / ov_n) * 100, 1),
            "a_pct": round((ov_a / ov_n) * 100, 1),
        }
    return bm_so, ov_so


def _calc_6axis_from_list(ms):
    if not ms:
        return [50.0] * 6
    avg_gf = float(np.mean([m["gf"] for m in ms]))
    avg_ga = float(np.mean([m["ga"] for m in ms]))
    avg_xg = float(np.mean([m["xg"] for m in ms]))
    avg_xga = float(np.mean([m["xga"] for m in ms]))
    pos_vals = [m["poss"] for m in ms if m["poss"] > 0]
    avg_pos = float(np.mean(pos_vals)) if pos_vals else 50.0
    sot_m = float(np.mean([m["sot"] - m["opp_sot"] for m in ms]))
    sh_gd = float(np.mean([m["gf_2h"] - m["ga_2h"] for m in ms]))

    bm_v = [m for m in ms if m["odd"] >= 1.01]
    roi = (((sum(m["odd"] for m in bm_v if m["res"] == "승") - len(bm_v)) / len(bm_v)) * 100) if bm_v else 0.0
    win_r = (sum(1 for m in ms if m["res"] == "승") / len(ms)) * 100

    atk = _clip(22 + avg_gf * 22 + avg_xg * 16)
    dfn = _clip(92 - avg_ga * 20 - avg_xga * 14)
    ctl = _clip(50 + (avg_pos - 50) * 1.8 + sot_m * 4.5)
    fin = _clip(55 + (avg_gf - avg_xg) * 45)
    mnt = _clip(50 + sh_gd * 22 + (win_r - 40) * 0.4)
    val = _clip(52 + roi * 0.85)
    return [atk, dfn, ctl, fin, mnt, val]


def _extract_team_matches(df_filtered, team_name, bm_lookup):
    """특정 팀의 경기 리스트 추출 (날짜 컬럼명 자동 대응 + 전술·전후반 포함)"""
    ms = []
    for _, r in df_filtered.iterrows():
        hm, aw = str(r.get("홈팀", "")).strip(), str(r.get("원정팀", "")).strip()
        if hm != team_name and aw != team_name:
            continue
        is_h = (hm == team_name)
        sn, dt = str(r.get("시즌", "")).strip(), _get_row_date(r, "-")
        ndt = _norm_date(dt)
        gf_1h = _to_float(r.get("전반득점_홈" if is_h else "전반득점_원"))
        gf_2h = _to_float(r.get("후반득점_홈" if is_h else "후반득점_원"))
        ga_1h = _to_float(r.get("전반득점_원" if is_h else "전반득점_홈"))
        ga_2h = _to_float(r.get("후반득점_원" if is_h else "후반득점_홈"))
        gf, ga = gf_1h + gf_2h, ga_1h + ga_2h
        xg = _to_float(r.get("xG_홈" if is_h else "xG_원"))
        xga = _to_float(r.get("xG_원" if is_h else "xG_홈"))
        sot = _to_float(r.get("유효슈팅_홈" if is_h else "유효슈팅_원"))
        opp_sot = _to_float(r.get("유효슈팅_원" if is_h else "유효슈팅_홈"))
        poss = _to_float(r.get("점유율_홈" if is_h else "점유율_원"))
        my_tac = str(r.get("전술_홈" if is_h else "전술_원", "")).strip()
        opp_tac = str(r.get("전술_원" if is_h else "전술_홈", "")).strip()
        res = "승" if gf > ga else ("무" if gf == ga else "패")
        bm = _lookup_odds(bm_lookup, ndt, sn, hm, aw)
        odd = (bm[0] if is_h else bm[2]) if bm else 0.0
        opp_odd = (bm[2] if is_h else bm[0]) if bm else 0.0
        ms.append({
            "sort_k": ndt, "date": dt, "is_home": is_h, "opp": aw if is_h else hm,
            "gf_1h": gf_1h, "gf_2h": gf_2h, "ga_1h": ga_1h, "ga_2h": ga_2h,
            "gf": gf, "ga": ga, "xg": xg, "xga": xga, "sot": sot, "opp_sot": opp_sot,
            "poss": poss, "my_tac": my_tac, "opp_tac": opp_tac, "res": res, "odd": odd, "opp_odd": opp_odd
        })
    ms.sort(key=lambda x: x["sort_k"])
    return ms


def _compute_radar_scores_for_team(df_filtered, team_name, bm_lookup):
    return _calc_6axis_from_list(_extract_team_matches(df_filtered, team_name, bm_lookup))


def _compute_h2h_summary(df_all, team_a, team_b):
    if not team_a or not team_b:
        return ""
    h2h = []
    for _, r in df_all.iterrows():
        hm, aw = str(r.get("홈팀", "")).strip(), str(r.get("원정팀", "")).strip()
        if (hm == team_a and aw == team_b) or (hm == team_b and aw == team_a):
            hg = _to_float(r.get("전반득점_홈")) + _to_float(r.get("후반득점_홈"))
            ag = _to_float(r.get("전반득점_원")) + _to_float(r.get("후반득점_원"))
            h2h.append((hg if hm == team_a else ag, ag if hm == team_a else hg))
    if not h2h:
        return f"최근 맞대결 기록 없음 ({team_a} vs {team_b})"
    n = len(h2h)
    w = sum(1 for gf, ga in h2h if gf > ga)
    d = sum(1 for gf, ga in h2h if gf == ga)
    l = n - w - d
    avg_g = round(float(np.mean([gf + ga for gf, ga in h2h])), 2)
    ov25 = round((sum(1 for gf, ga in h2h if (gf + ga) > 2.5) / n) * 100, 1)
    return f"최근 {n}전 {team_a} 기준 {w}승 {d}무 {l}패 · 평균 {avg_g}골 · 2.5 오버 {ov25}%"


def _compute_league_dna_and_odds_bands(df_filtered, bm_lookup, min_matches=5):
    """리그별 DNA 대시보드 및 리그별 배당 구간(ROI & 함정) 산출"""
    if df_filtered.empty or "리그명" not in df_filtered.columns:
        return pd.DataFrame(), pd.DataFrame()

    bands = [
        ("초정배 (≤1.40)", lambda o: 1.01 <= o <= 1.40),
        ("정배 (1.41~1.70)", lambda o: 1.40 < o <= 1.70),
        ("중배당 (1.71~2.30)", lambda o: 1.70 < o <= 2.30),
        ("약배당 (2.31~3.00)", lambda o: 2.30 < o <= 3.00),
        ("역배 (>3.00)", lambda o: o > 3.00),
    ]

    lg_acc = {}
    band_acc = {}

    for _, r in df_filtered.iterrows():
        lg = str(r.get("리그명", "")).strip()
        hm, aw = str(r.get("홈팀", "")).strip(), str(r.get("원정팀", "")).strip()
        if not lg or not hm or not aw:
            continue
        sn = str(r.get("시즌", "")).strip()
        ndt = _norm_date(_get_row_date(r, ""))
        hg1, hg2 = _to_float(r.get("전반득점_홈")), _to_float(r.get("후반득점_홈"))
        ag1, ag2 = _to_float(r.get("전반득점_원")), _to_float(r.get("후반득점_원"))
        hg, ag = hg1 + hg2, ag1 + ag2
        h_xg, a_xg = _to_float(r.get("xG_홈")), _to_float(r.get("xG_원"))

        bm = _lookup_odds(bm_lookup, ndt, sn, hm, aw)
        fav_hit = None
        if bm and bm[0] >= 1.01 and bm[2] >= 1.01:
            if bm[0] <= 1.70 and bm[0] < bm[2]:
                fav_hit = (hg > ag)
            elif bm[2] <= 1.70 and bm[2] < bm[0]:
                fav_hit = (ag > hg)

            for _, odd_v, won_flag in [
                (True, bm[0], hg > ag),
                (False, bm[2], ag > hg),
            ]:
                for b_name, b_fn in bands:
                    if b_fn(odd_v):
                        band_acc.setdefault((lg, b_name), []).append((odd_v, won_flag))

        lg_acc.setdefault(lg, []).append({
            "tot_g": hg + ag, "fh_g": hg1 + ag1,
            "res": "H" if hg > ag else ("D" if hg == ag else "A"),
            "btts": (hg > 0 and ag > 0),
            "xg_sum": h_xg + a_xg,
            "fav_hit": fav_hit
        })

    rows = []
    for lg, items in lg_acc.items():
        n = len(items)
        if n < min_matches:
            continue
        avg_g = round(float(np.mean([x["tot_g"] for x in items])), 2)
        hw_p = round((sum(1 for x in items if x["res"] == "H") / n) * 100, 1)
        dr_p = round((sum(1 for x in items if x["res"] == "D") / n) * 100, 1)
        aw_p = round((sum(1 for x in items if x["res"] == "A") / n) * 100, 1)
        ov25_p = round((sum(1 for x in items if x["tot_g"] > 2.5) / n) * 100, 1)
        fh05_p = round((sum(1 for x in items if x["fh_g"] >= 1) / n) * 100, 1)
        btts_p = round((sum(1 for x in items if x["btts"]) / n) * 100, 1)

        fav_items = [x["fav_hit"] for x in items if x["fav_hit"] is not None]
        fav_pct = round((sum(1 for x in fav_items if x) / len(fav_items)) * 100, 1) if fav_items else 0.0
        fav_str = f"{fav_pct}% ({len(fav_items)}전)" if fav_items else "-"

        dna_tags = []
        if avg_g >= 2.85 or ov25_p >= 56: dna_tags.append("⚽ 다득점")
        elif avg_g <= 2.35 or ov25_p <= 44: dna_tags.append("🧱 저득점")
        if dr_p >= 28.0: dna_tags.append("⚖️ 무승부↑")
        if hw_p >= 48.0: dna_tags.append("🏠 홈강세")
        if fav_items and fav_pct >= 68.0: dna_tags.append("👑 정배신뢰")
        elif fav_items and fav_pct <= 52.0: dna_tags.append("💣 이변주의")
        if not dna_tags: dna_tags.append("📊 밸런스")

        rows.append({
            "리그명": lg,
            "리그 성향": " · ".join(dna_tags[:2]),
            "경기수": n,
            "평균득점": avg_g,
            "홈승률": hw_p,
            "무승부율": dr_p,
            "원정승률": aw_p,
            "2.5오버율": ov25_p,
            "전반0.5오버": fh05_p,
            "BTTS": btts_p,
            "정배(≤1.7)적중": fav_str,
            "_fav_num": fav_pct
        })

    df_dna = pd.DataFrame(rows)
    if not df_dna.empty:
        df_dna = df_dna.sort_values(by=["경기수", "평균득점"], ascending=[False, False]).reset_index(drop=True)

    band_rows = []
    valid_lgs = set(df_dna["리그명"].tolist()) if not df_dna.empty else set(lg_acc.keys())
    for (lg, b_name), pairs in band_acc.items():
        if lg not in valid_lgs or len(pairs) < 5:
            continue
        cnt_p = len(pairs)
        wins_p = sum(1 for _, wf in pairs if wf)
        hit_p = round((wins_p / cnt_p) * 100, 1)
        roi_p = round(((sum(ov for ov, wf in pairs if wf) - cnt_p) / cnt_p) * 100, 1)
        if b_name.startswith("초정배") and hit_p < 65.0:
            note_s = "⚠️ 정배 함정 주의"
        elif roi_p >= 12.0:
            note_s = "💎 수익 구간"
        elif roi_p <= -15.0:
            note_s = "🔻 손실 주의"
        else:
            note_s = "⚖️ 평균 수준"

        band_rows.append({
            "리그명": lg,
            "배당 구간": b_name,
            "표본수": f"{cnt_p}건",
            "적중률": f"{hit_p}%",
            "ROI": f"{roi_p:+.1f}%",
            "구간 판정": note_s,
            "_roi_num": roi_p,
            "_cnt_num": cnt_p
        })

    df_bands = pd.DataFrame(band_rows)
    if not df_bands.empty:
        df_bands = df_bands.sort_values(by=["_roi_num", "_cnt_num"], ascending=[False, False]).reset_index(drop=True)

    return df_dna, df_bands


def _compute_all_teams_power_ranking(df_filtered, bm_lookup, min_matches=3):
    """전체 팀을 (팀명, 리그명) 단위로 분리 스캔 + 최소 표본 강화(정배/역배 5전↑, 홈/원정 각 4전↑)"""
    team_map = {}
    for _, r in df_filtered.iterrows():
        hm, aw = str(r.get("홈팀", "")).strip(), str(r.get("원정팀", "")).strip()
        if not hm or not aw:
            continue
        sn = str(r.get("시즌", "")).strip()
        lg = str(r.get("리그명", "")).strip() or "미지정"
        ndt = _norm_date(_get_row_date(r, ""))
        hg1, hg2 = _to_float(r.get("전반득점_홈")), _to_float(r.get("후반득점_홈"))
        ag1, ag2 = _to_float(r.get("전반득점_원")), _to_float(r.get("후반득점_원"))
        hg, ag = hg1 + hg2, ag1 + ag2
        h_xg, a_xg = _to_float(r.get("xG_홈")), _to_float(r.get("xG_원"))
        h_sot, a_sot = _to_float(r.get("유효슈팅_홈")), _to_float(r.get("유효슈팅_원"))
        h_pos, a_pos = _to_float(r.get("점유율_홈")), _to_float(r.get("점유율_원"))
        bm = _lookup_odds(bm_lookup, ndt, sn, hm, aw)
        h_odd, a_odd = (bm[0], bm[2]) if bm else (0.0, 0.0)

        for tn, is_h, gf, ga, gf2, ga2, xg, xga, sot, osot, pos, odd, opp_odd in [
            (hm, True, hg, ag, hg2, ag2, h_xg, a_xg, h_sot, a_sot, h_pos, h_odd, a_odd),
            (aw, False, ag, hg, ag2, hg2, a_xg, h_xg, a_sot, h_sot, a_pos, a_odd, h_odd),
        ]:
            res = "승" if gf > ga else ("무" if gf == ga else "패")
            key = (tn, lg)
            team_map.setdefault(key, {"team": tn, "league": lg, "is_intl": _is_international_league(lg), "ms": []})
            team_map[key]["ms"].append({
                "sort_k": ndt, "is_home": is_h, "gf": gf, "ga": ga, "gf_2h": gf2, "ga_2h": ga2,
                "xg": xg, "xga": xga, "sot": sot, "opp_sot": osot, "poss": pos,
                "res": res, "odd": odd, "opp_odd": opp_odd
            })

    rows = []
    for key, info in team_map.items():
        ms = sorted(info["ms"], key=lambda x: x["sort_k"])
        n = len(ms)
        if n < min_matches:
            continue
        w = sum(1 for m in ms if m["res"] == "승")
        d = sum(1 for m in ms if m["res"] == "무")
        l = n - w - d
        win_pct = round((w / n) * 100, 1)
        draw_pct = round((d / n) * 100, 1)
        pts = w * 3 + d
        xpts = round(sum(_poisson_xpts(m["xg"], m["xga"]) for m in ms), 1)
        pts_diff = round(pts - xpts, 1)

        avg_gf = round(float(np.mean([m["gf"] for m in ms])), 2)
        avg_ga = round(float(np.mean([m["ga"] for m in ms])), 2)
        avg_xg = round(float(np.mean([m["xg"] for m in ms])), 2)
        avg_xga = round(float(np.mean([m["xga"] for m in ms])), 2)
        xgd = round(avg_xg - avg_xga, 2)

        bm_v = [m for m in ms if m["odd"] >= 1.01]
        roi = round(((sum(m["odd"] for m in bm_v if m["res"] == "승") - len(bm_v)) / len(bm_v)) * 100, 1) if bm_v else 0.0

        axes = _calc_6axis_from_list(ms)
        total_score = round(float(np.mean(axes)), 1)
        grade, grade_color = _calc_grade(total_score)
        prev_score = round(float(np.mean(_calc_6axis_from_list(ms[:-1]))), 1) if n >= 2 else total_score

        r5 = ms[-5:]
        r5_str = "".join(m["res"] for m in r5)
        r5_pts = sum(3 if m["res"] == "승" else (1 if m["res"] == "무" else 0) for m in r5)

        ov25_streak = un25_streak = cs_streak = win_streak = 0
        for m in reversed(ms):
            if (m["gf"] + m["ga"]) > 2.5: ov25_streak += 1
            else: break
        for m in reversed(ms):
            if (m["gf"] + m["ga"]) < 2.5: un25_streak += 1
            else: break
        for m in reversed(ms):
            if m["ga"] == 0: cs_streak += 1
            else: break
        for m in reversed(ms):
            if m["res"] == "승": win_streak += 1
            else: break

        # [A] 정배 지뢰(≤1.7) & 역배 도깨비(≥2.8) — 최소 표본 5경기 이상으로 신뢰도 강화
        fav_m = [m for m in bm_v if m["odd"] <= 1.70]
        fav_n = len(fav_m)
        fav_mine_pct = round((sum(1 for m in fav_m if m["res"] != "승") / fav_n) * 100, 1) if fav_n >= 5 else -1.0

        dog_m = [m for m in bm_v if m["odd"] >= 2.80]
        dog_n = len(dog_m)
        dog_pts_pct = round((sum(1 for m in dog_m if m["res"] in ("승", "무")) / dog_n) * 100, 1) if dog_n >= 5 else -1.0

        # [B] 시즌 평균 vs 최근 5경기 xGD 폼 급등락
        r5_xgd = round(float(np.mean([m["xg"] - m["xga"] for m in r5])), 2)
        form_xgd_delta = round(r5_xgd - xgd, 2)

        # [E] 마핸(-1.0) 대승률 & 플핸(+1.0) 방어율
        mh_wins = sum(1 for m in ms if (m["gf"] - m["ga"]) >= 2)
        mh_win_pct = round((mh_wins / n) * 100, 1)
        ph_def = sum(1 for m in ms if (m["gf"] - m["ga"]) >= -1)
        ph_def_pct = round((ph_def / n) * 100, 1)

        # [F] 안방 여포 vs 원정 깡패 PPG 격차 (홈/원정 각 4경기 이상)
        h_list = [m for m in ms if m["is_home"]]
        a_list = [m for m in ms if not m["is_home"]]
        h_ppg = round(sum(3 if m["res"] == "승" else (1 if m["res"] == "무" else 0) for m in h_list) / len(h_list), 2) if len(h_list) >= 4 else None
        a_ppg = round(sum(3 if m["res"] == "승" else (1 if m["res"] == "무" else 0) for m in a_list) / len(a_list), 2) if len(a_list) >= 4 else None
        ha_ppg_diff = round(h_ppg - a_ppg, 2) if (h_ppg is not None and a_ppg is not None) else 0.0

        rows.append({
            "_key": key, "팀명": info["team"], "리그": info["league"],
            "대회구분": "국제대회" if info["is_intl"] else "일반리그",
            "경기": n, "전적": f"{w}승{d}무{l}패", "승률": win_pct, "무승부율": draw_pct,
            "종합점수": total_score, "_prev_score": prev_score,
            "등급": grade, "등급색": grade_color,
            "최근5경기": r5_str, "최근5승점": r5_pts,
            "평균득점": avg_gf, "평균실점": avg_ga, "평균xG": avg_xg, "평균xGA": avg_xga,
            "xGD": xgd, "ROI": roi, "승점차(xPts)": pts_diff,
            "연속오버": ov25_streak, "연속언더": un25_streak, "연속무실점": cs_streak, "연승": win_streak,
            "ATK": axes[0], "DEF": axes[1], "CTL": axes[2], "FIN": axes[3], "MNT": axes[4], "VAL": axes[5],
            "_fav_n": fav_n, "_fav_mine_pct": fav_mine_pct,
            "_dog_n": dog_n, "_dog_pts_pct": dog_pts_pct,
            "_r5_xgd": r5_xgd, "_form_xgd_delta": form_xgd_delta,
            "_mh_win_pct": mh_win_pct, "_mh_wins": mh_wins,
            "_ph_def_pct": ph_def_pct, "_ph_def": ph_def,
            "_h_ppg": h_ppg, "_a_ppg": a_ppg, "_ha_ppg_diff": ha_ppg_diff
        })

    df_out = pd.DataFrame(rows)
    if not df_out.empty:
        cur_order = df_out.sort_values(by=["종합점수", "xGD"], ascending=False)["_key"].tolist()
        prev_order = df_out.sort_values(by=["_prev_score", "xGD"], ascending=False)["_key"].tolist()
        cur_rank = {k: i for i, k in enumerate(cur_order, 1)}
        prev_rank = {k: i for i, k in enumerate(prev_order, 1)}

        def _fmt_delta(k):
            diff = prev_rank[k] - cur_rank[k]
            return f"▲{diff}" if diff > 0 else (f"▼{abs(diff)}" if diff < 0 else "-")

        df_out["변동"] = df_out["_key"].apply(_fmt_delta)
        df_out = df_out.drop(columns=["_key", "_prev_score"])
    return df_out


def _compute_outlier_alerts(df_rank):
    """주간 특이 데이터 레이더 알람 추출"""
    if df_rank.empty:
        return pd.DataFrame()
    alerts = []
    for _, r in df_rank.iterrows():
        tags = []
        win_st = int(r.get("연승", 0))
        ov_st = int(r.get("연속오버", 0))
        un_st = int(r.get("연속언더", 0))
        cs_st = int(r.get("연속무실점", 0))
        xpts_diff = float(r.get("승점차(xPts)", 0.0))
        roi_val = float(r.get("ROI", 0.0))

        if win_st >= 4: tags.append(f"🔥 {win_st}연승 중")
        if ov_st >= 4: tags.append(f"⚽ {ov_st}연속 2.5오버")
        if un_st >= 4: tags.append(f"🧊 {un_st}연속 2.5언더")
        if cs_st >= 3: tags.append(f"🛡️ {cs_st}연속 무실점")
        if xpts_diff >= 4.0: tags.append(f"💣 xPts 상회({xpts_diff:+.1f})")
        if xpts_diff <= -4.0: tags.append(f"💎 xPts 하회({xpts_diff:+.1f})")
        if roi_val >= 35.0: tags.append(f"💰 고수익 ROI({roi_val:+.1f}%)")
        if tags:
            alerts.append({
                "특이 알람": " · ".join(tags),
                "팀명": r.get("팀명", ""), "리그": r.get("리그", ""), "등급": r.get("등급", ""),
                "종합점수": r.get("종합점수", 0.0), "최근5경기": r.get("최근5경기", ""),
                "xGD": r.get("xGD", 0.0), "승점차(xPts)": xpts_diff, "ROI": roi_val,
                "_cnt": len(tags)
            })
    df_a = pd.DataFrame(alerts)
    if not df_a.empty:
        df_a = df_a.sort_values(by=["_cnt", "종합점수"], ascending=False).drop(columns=["_cnt"]).reset_index(drop=True)
    return df_a


def _extract_bookmaker_odds_from_row(r, cols, bm_name):
    """라운드스캔 행에서 {업체명}_홈, {업체명}_무, {업체명}_원 정확 추출"""
    exact_h, exact_d, exact_a = f"{bm_name}_홈", f"{bm_name}_무", f"{bm_name}_원"
    if exact_h in cols and exact_d in cols and exact_a in cols:
        return _to_float(r.get(exact_h), 0.0), _to_float(r.get(exact_d), 0.0), _to_float(r.get(exact_a), 0.0)

    bm_low = str(bm_name).strip().lower()
    cand_cols = [c for c in cols if bm_low in c.lower() or (bm_low == "배트맨" and "batman" in c.lower())]
    if not cand_cols:
        return 0.0, 0.0, 0.0

    h_c = next((c for c in cand_cols if c.endswith(("_홈", "_승", "홈", "승")) and not any(x in c for x in ["핸디", "오버", "언더"])), None)
    d_c = next((c for c in cand_cols if c.endswith(("_무", "무")) and not any(x in c for x in ["핸디", "오버", "언더"])), None)
    a_c = next((c for c in cand_cols if c.endswith(("_원", "_패", "원", "패", "원정")) and not any(x in c for x in ["핸디", "오버", "언더"])), None)

    hv = _to_float(r.get(h_c), 0.0) if h_c else 0.0
    dv = _to_float(r.get(d_c), 0.0) if d_c else 0.0
    av = _to_float(r.get(a_c), 0.0) if a_c else 0.0

    if hv < 1.01 or av < 1.01:
        for sc in cand_cols:
            nums = [float(x) for x in re.findall(r"\d+\.\d+", str(r.get(sc, "")))]
            if len(nums) >= 3:
                return nums[0], nums[1], nums[2]
    return hv, dv, av


def _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers):
    """구글 시트 '라운드스캔' 탭에서 당일 경기 + 배트맨/해외 전체 배당 + 핸디/언오버 기준점 자동 인식"""
    df_rs = load_sheet_data("라운드스캔", spreadsheet_id)
    if df_rs.empty:
        df_rs = load_sheet_data("라운드 스캔", spreadsheet_id)
    if df_rs.empty:
        return [], []

    cols = [str(c).strip() for c in df_rs.columns]
    df_rs.columns = cols

    def _find_col(exact_list, contains_list, exclude_list=()):
        for ex in exact_list:
            if ex in cols:
                return ex
        for c in cols:
            cl = c.lower()
            if any(x in cl for x in exclude_list):
                continue
            if any(k in cl for k in contains_list):
                return c
        return None

    hm_col = _find_col(["홈팀", "홈", "Home"], ["홈팀", "home"], ["배당", "핸디", "득점", "오버", "언더", "배트맨"])
    aw_col = _find_col(["원정팀", "원정", "Away"], ["원정팀", "away"], ["배당", "핸디", "득점", "오버", "언더", "배트맨"])
    lg_col = _find_col(["리그명", "리그", "대회"], ["리그", "대회", "league"])
    dt_col = _find_col(["경기날짜", "날짜", "일시"], ["날짜", "일시", "시간", "date"])
    match_col = _find_col(["경기명", "대진", "매치"], ["경기명", "대진", "매치"])

    hc_col = _find_col(["핸디캡기준", "핸디기준", "핸디캡", "핸디", "HC"], ["핸디", "handicap", "hc"], ["배당", "승", "패", "무"])
    ou_col = _find_col(["언오버기준", "언오버", "OU", "U/O"], ["언오버", "오버기준", "u/o", "ou"], ["배당", "오버배당", "언더배당"])

    fixtures, seen = [], set()

    def _extract_row(r, hm, aw):
        lg = str(r.get(lg_col, "")).strip() if lg_col else ""
        if lg.lower() == "nan": lg = ""
        dt = str(r.get(dt_col, "")).strip() if dt_col else ""
        if dt.lower() == "nan": dt = ""

        bm_h, bm_d, bm_a = _extract_bookmaker_odds_from_row(r, cols, "배트맨")
        ov_odds_dict = {}
        for obm in overseas_bookmakers:
            oh, od, oa = _extract_bookmaker_odds_from_row(r, cols, obm)
            if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                ov_odds_dict[obm] = (oh, od, oa)

        hc_lines = parse_hc_lines(r.get(hc_col, ""), [-1.0]) if hc_col else [-1.0]
        hc_line = hc_lines[0] if hc_lines else -1.0
        ou_line = parse_ou_line(r.get(ou_col, ""), 2.5) if ou_col else 2.5

        key = (hm, aw, lg)
        if hm and aw and key not in seen:
            seen.add(key)
            fixtures.append({
                "home": hm, "away": aw, "league": lg, "date": dt,
                "bm_h": bm_h, "bm_d": bm_d, "bm_a": bm_a,
                "ov_odds_dict": ov_odds_dict,
                "hc_line": float(hc_line),
                "ou_line": float(ou_line),
            })

    if hm_col and aw_col:
        for _, r in df_rs.iterrows():
            hm, aw = str(r.get(hm_col, "")).strip(), str(r.get(aw_col, "")).strip()
            if hm and aw and hm.lower() != "nan" and aw.lower() != "nan":
                _extract_row(r, hm, aw)
    elif match_col:
        for _, r in df_rs.iterrows():
            raw = str(r.get(match_col, "")).strip()
            if not raw or raw.lower() == "nan": continue
            parts = re.split(r"\s+(?:vs|VS|Vs|v|V|대)\s+|\s*[-:]\s*", raw, maxsplit=1)
            if len(parts) >= 2:
                _extract_row(r, parts[0].strip(), parts[1].strip())

    return fixtures, cols


def _analyze_round_matchups(fixtures, df_rank, bm_lookup, spreadsheet_id, overseas_bookmakers):
    """라운드스캔 경기 종합 분석 (무승부 특화 + 배트맨 환급률 마진 포함)"""
    if df_rank.empty or not fixtures:
        return pd.DataFrame()

    df_sorted = df_rank.sort_values(by=["대회구분", "경기"], ascending=[True, False])
    exact_by_lg, norm_by_lg, exact_map, norm_map = {}, {}, {}, {}
    for _, r in df_sorted.iterrows():
        tn, lg = str(r["팀명"]).strip(), str(r["리그"]).strip()
        nk, lk = _norm_team_key(tn), _norm_team_key(lg)
        exact_by_lg.setdefault((tn, lg), r)
        norm_by_lg.setdefault((nk, lk), r)
        exact_map.setdefault(tn, r)
        norm_map.setdefault(nk, r)

    def _find_team(raw_name, raw_lg=""):
        t, lg = str(raw_name).strip(), str(raw_lg).strip()
        nk, lk = _norm_team_key(t), _norm_team_key(lg)
        if lg:
            if (t, lg) in exact_by_lg: return exact_by_lg[(t, lg)]
            if (nk, lk) in norm_by_lg: return norm_by_lg[(nk, lk)]
        if t in exact_map: return exact_map[t]
        if nk in norm_map: return norm_map[nk]
        for k, v in norm_map.items():
            if nk and (nk in k or k in nk): return v
        return None

    results = []
    for fx in fixtures:
        h_raw, a_raw = fx["home"], fx["away"]
        lg_raw, dt_raw = fx.get("league", ""), fx.get("date", "")
        hc_l, ou_l = fx.get("hc_line", -1.0), fx.get("ou_line", 2.5)
        bm_h, bm_d, bm_a = fx.get("bm_h", 0.0), fx.get("bm_d", 0.0), fx.get("bm_a", 0.0)
        ov_odds_dict = fx.get("ov_odds_dict", {})
        hr, ar = _find_team(h_raw, lg_raw), _find_team(a_raw, lg_raw)

        if bm_h < 1.01 or bm_a < 1.01:
            t_h = hr["팀명"] if hr is not None else h_raw
            t_a = ar["팀명"] if ar is not None else a_raw
            bm_auto = _lookup_odds(bm_lookup, _norm_date(dt_raw), "", t_h, t_a)
            if bm_auto:
                bm_h, bm_d, bm_a = bm_auto[0], bm_auto[1], bm_auto[2]

        div_sig = _calc_odds_divergence_signal((bm_h, bm_d, bm_a), ov_odds_dict)
        pay_info = _calc_payout_margin_info(bm_h, bm_d, bm_a, ov_odds_dict)

        if hr is None or ar is None:
            results.append({
                "날짜": dt_raw or "-", "리그": lg_raw or "-",
                "경기": f"{h_raw} vs {a_raw}", "주목점수": 0.0, "주요태그": "⚠️ 데이터 매칭 실패",
                "선정이유": "경기내용 시트에 해당 팀 데이터가 부족하거나 팀명이 다릅니다.",
                "예상스코어": "-", "동일배당(±0.03)": "-",
                "배당시그널": " · ".join(div_sig["tags"]) if div_sig["tags"] else "-",
                "환급마진": pay_info["badge"],
                "가치배당(+EV)": "-", "기준점적중": "-",
                "_is_draw_spec": False, "_margin_diff": pay_info["margin_diff"], "_bm_pay": pay_info["bm_pay"],
                "홈팀_실제명": hr["팀명"] if hr is not None else "",
                "원정팀_실제명": ar["팀명"] if ar is not None else "",
                "홈배당": bm_h, "무배당": bm_d, "원정배당": bm_a, "ov_odds_dict": ov_odds_dict,
                "핸디기준": hc_l, "언오버기준": ou_l,
            })
            continue

        lam_h = ((hr["평균xG"] + ar["평균xGA"]) / 2.0) * 1.08
        lam_a = ((ar["평균xG"] + hr["평균xGA"]) / 2.0) * 0.94
        poiss = _poisson_match_probs(lam_h, lam_a, ou_line=ou_l, hc_line=hc_l)
        ev_badges, _ = _calc_ev_badges(poiss, bm_h, bm_d, bm_a)

        bm_so, ov_so = _query_all_bookmakers_same_odds(
            spreadsheet_id, overseas_bookmakers, (bm_h, bm_d, bm_a), ov_odds_dict, tol=SAME_ODDS_TOL
        )

        so_bonus = 0.0
        so_align_txt = ""
        poiss_fav = "H" if poiss["hw_pct"] >= max(poiss["dr_pct"], poiss["aw_pct"]) else ("A" if poiss["aw_pct"] >= poiss["dr_pct"] else "D")
        if bm_so and ov_so and bm_so["n"] >= 3 and ov_so["n"] >= 5:
            bm_fav = "H" if bm_so["h_pct"] >= max(bm_so["d_pct"], bm_so["a_pct"]) else ("A" if bm_so["a_pct"] >= bm_so["d_pct"] else "D")
            ov_fav = "H" if ov_so["h_pct"] >= max(ov_so["d_pct"], ov_so["a_pct"]) else ("A" if ov_so["a_pct"] >= ov_so["d_pct"] else "D")
            if poiss_fav == bm_fav == ov_fav and poiss_fav in ("H", "A"):
                so_bonus = 7.5
                so_align_txt = "전력+배트맨/해외 동일배당 일치"

        h_xpts_d = float(hr.get("승점차(xPts)", 0.0))
        a_xpts_d = float(ar.get("승점차(xPts)", 0.0))
        xpts_rev_txt = ""
        xpts_bonus = 0.0
        if h_xpts_d >= 3.0 and a_xpts_d <= -3.0:
            xpts_rev_txt = f"홈 xPts 상회({h_xpts_d:+.1f}) vs 원정 하회({a_xpts_d:+.1f})"
            xpts_bonus = 5.5
        elif a_xpts_d >= 3.0 and h_xpts_d <= -3.0:
            xpts_rev_txt = f"홈 xPts 하회({h_xpts_d:+.1f}) vs 원정 상회({a_xpts_d:+.1f})"
            xpts_bonus = 5.5

        avg_dr_rate = (float(hr.get("무승부율", 0.0)) + float(ar.get("무승부율", 0.0))) / 2.0
        odd_gap = abs(bm_h - bm_a) if (bm_h >= 1.01 and bm_a >= 1.01) else 9.9
        is_draw_spec = (poiss["dr_pct"] >= 27.5) or (avg_dr_rate >= 29.0 and odd_gap <= 0.55) or ((lam_h + lam_a) <= 2.15 and odd_gap <= 0.50)

        so_str_parts = []
        if bm_so: so_str_parts.append(f"배트맨({bm_so['n']}건): 승{bm_so['h_pct']}%/무{bm_so['d_pct']}%/패{bm_so['a_pct']}%")
        if ov_so: so_str_parts.append(f"해외{ov_so['bms']}사({ov_so['n']}건): 승{ov_so['h_pct']}%/무{ov_so['d_pct']}%/패{ov_so['a_pct']}%")
        so_summary = " | ".join(so_str_parts) if so_str_parts else "유사배당(±0.03) 표본 부족"

        avg_power = (hr["종합점수"] + ar["종합점수"]) / 2.0
        power_gap = abs(hr["종합점수"] - ar["종합점수"])
        max_roi = max(hr["ROI"], ar["ROI"])
        avg_atk = (hr["ATK"] + ar["ATK"]) / 2.0
        form_sum = hr["최근5승점"] + ar["최근5승점"]
        margin_bonus = 2.5 if "우위마진" in pay_info["badge"] else 0.0

        rec_score = round(
            avg_power * 0.48
            + max(0.0, 20.0 - power_gap) * 0.70
            + max(0.0, min(30.0, max_roi)) * 0.35
            + (form_sum / 30.0) * 12.0
            + (7.0 if ev_badges else 0.0)
            + so_bonus
            + xpts_bonus
            + margin_bonus,
            1
        )

        tags, reasons = [], []
        if so_align_txt:
            tags.append("🔥 지표 일치")
            reasons.append(so_align_txt)
        if xpts_rev_txt:
            tags.append("🔄 xPts 회귀 구간")
            reasons.append(xpts_rev_txt)
        if is_draw_spec:
            tags.append("⚖️ 무승부 빈도↑")
            reasons.append(f"무승부 확률 {poiss['dr_pct']}% · 양팀 무율 {avg_dr_rate:.1f}%")
        if avg_power >= 65 and power_gap <= 12:
            tags.append("⚔️ 빅매치")
            reasons.append("상위권 강팀 정면 충돌")
        if ev_badges:
            tags.append("💎 가치배당(+EV)")
            reasons.append(f"{ev_badges[0]} 관측")
        if div_sig["has_conflict"]:
            tags.append("⚠️ 해외 의견충돌")
        if avg_atk >= 68 or poiss["ov_pct"] >= 62:
            tags.append("⚽ 다득점 흐름")
            reasons.append(f"{ou_l} 오버 확률 {poiss['ov_pct']}%")
        if not tags:
            tags.append("📊 밸런스 매치")
            reasons.append("양 팀 전력 균형·데이터 분석 가치 우수")

        top_sc = poiss["top3_scores"][0]
        results.append({
            "날짜": dt_raw or "-", "리그": lg_raw or hr["리그"],
            "경기": f"{hr['팀명']} vs {ar['팀명']}", "주목점수": rec_score,
            "주요태그": " · ".join(tags[:2]),
            "선정이유": " + ".join(reasons[:2]),
            "예상스코어": f"{top_sc[0]} ({top_sc[1]}%) · 승{poiss['hw_pct']}%/무{poiss['dr_pct']}%/패{poiss['aw_pct']}%",
            "동일배당(±0.03)": so_summary,
            "배당시그널": " · ".join(div_sig["tags"]) if div_sig["tags"] else "균형",
            "환급마진": pay_info["badge"],
            "가치배당(+EV)": " / ".join(ev_badges) if ev_badges else "-",
            "기준점적중": f"핸디({format_hc_label(hc_l)}) {poiss['hc_w_pct']}% · {ou_l}오버 {poiss['ov_pct']}%",
            "_is_draw_spec": is_draw_spec,
            "_margin_diff": pay_info["margin_diff"] if pay_info["margin_diff"] is not None else -999.0,
            "_bm_pay": pay_info["bm_pay"] if pay_info["bm_pay"] is not None else -1.0,
            "홈팀_실제명": hr["팀명"], "원정팀_실제명": ar["팀명"],
            "홈배당": bm_h, "무배당": bm_d, "원정배당": bm_a, "ov_odds_dict": ov_odds_dict,
            "핸디기준": hc_l, "언오버기준": ou_l,
        })

    df_res = pd.DataFrame(results)
    if not df_res.empty:
        df_res = df_res.sort_values(by="주목점수", ascending=False).reset_index(drop=True)
    return df_res
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================

def _disclaimer_tr(colspan, is_dark=True, pure_blog=False, include_disclaimer=True):
    """모든 블로그/카페 표 하단에 선택 부착되는 합법 안내 및 법적 면책 조항 행"""
    if not include_disclaimer:
        return ""
    lines = (
        "• 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>"
        "• 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>"
        "• 제공되는 모든 통계 및 AI 시뮬레이션 지표는 과거 데이터와 해외 배당 흐름을 기반으로 한 순수 참고용 통계 자료입니다.<br>"
        "• 스포츠 경기 특성상 돌발 변수(부상, 판정, 기후, 전술 변화 등)가 존재하므로 특정 결과의 적중을 확정하거나 보장하지 않습니다.<br>"
        "• 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속되며, 채널 운영자는 일체의 민·형사상 손해배상 책임을 부담하지 않습니다."
    )
    if pure_blog:
        return f"""
        <tr>
            <td colspan="{colspan}" style="padding: 12px 14px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 11.5px; color: #4b5563; line-height: 1.75; text-align: left;">
                <div style="font-weight: 800; color: #111827; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
                {lines}
            </td>
        </tr>
        """
    bg = "#0f172a" if is_dark else "#f1f5f9"
    bd = "#334155" if is_dark else "#cbd5e1"
    title_fg = "#fbbf24" if is_dark else "#1e293b"
    body_fg = "#94a3b8" if is_dark else "#475569"
    return f"""
    <tr>
        <td colspan="{colspan}" bgcolor="{bg}" style="background-color: {bg}; padding: 12px 18px; font-size: 11.5px; color: {body_fg}; line-height: 1.75; text-align: left; border-top: 1px solid {bd};">
            <div style="font-weight: 800; color: {title_fg}; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
            {lines}
        </td>
    </tr>
    """


def generate_naver_power_ranking_infographic(df_top, season, league, sort_label, theme_mode="dark", include_disclaimer=True):
    """네이버 블로그/카페용 전체 팀 파워 랭킹 TOP N 인포그래픽 HTML"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "tbl_hdr_bg": "#1e293b" if is_dark else "#e2e8f0",
        "tbl_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "txt_main": "#f8fafc" if is_dark else "#0f172a",
        "txt_body": "#cbd5e1" if is_dark else "#334155",
        "c_blue": "#38bdf8" if is_dark else "#1d4ed8",
        "c_green": "#34d399" if is_dark else "#047857",
        "c_red": "#fb7185" if is_dark else "#e11d48",
    }

    rows_html = ""
    for rank_i, (_, r) in enumerate(df_top.iterrows(), 1):
        bg = p["row_bg1"] if rank_i % 2 == 1 else p["row_bg2"]
        roi_fg = p["c_green"] if r["ROI"] >= 0 else p["c_red"]
        xgd_fg = p["c_blue"] if r["xGD"] >= 0 else p["c_red"]
        medal = "🥇" if rank_i == 1 else ("🥈" if rank_i == 2 else ("🥉" if rank_i == 3 else f"{rank_i}"))
        delta_s = str(r.get("변동", "-"))
        delta_fg = p["c_green"] if delta_s.startswith("▲") else (p["c_red"] if delta_s.startswith("▼") else "#94a3b8")
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{medal}</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; font-weight: 800; color: {delta_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{delta_s}</td>
            <td bgcolor="{bg}" style="padding: 9px 8px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: left; border-bottom: 1px solid {p['bd']};">{r['팀명']} <span style="font-size: 11px; font-weight: 600; color: #94a3b8;">({r['리그']})</span></td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; text-align: center; border-bottom: 1px solid {p['bd']};"><span style="background-color: {r['등급색']}; color: #0f172a; font-weight: 900; padding: 2px 7px; border-radius: 5px; font-size: 12px;">{r['등급']}</span></td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 14px; font-weight: 800; color: {p['c_blue']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['종합점수']}</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['전적']} ({r['승률']}%)</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; font-weight: 700; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['최근5경기']}</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; font-weight: 700; color: {xgd_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['xGD']:+.2f}</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; font-weight: 800; color: {roi_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['ROI']:+.1f}%</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="9" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🏆 POWER RANKING LEADERBOARD ({season} · {league})</div>
                <div style="font-size: 22px; font-weight: 800; color: #ffffff;">스카우팅 종합 파워 랭킹 TOP {len(df_top)}</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">정렬 기준: {sort_label} · 리그별 분리 집계 · 직전 라운드 대비 순위 변동(▲/▼) 반영</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">순위</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">변동</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 8px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: left;">팀명 (리그)</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">등급</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">종합점수</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">전적 (승률)</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">최근 5경기</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">xGD</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">승 ROI</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="9" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 9px 16px; font-size: 11.5px; color: {p['txt_body']}; text-align: left; border-top: 1px solid {p['bd']};">
                📐 <b>등급·점수 산출 기준:</b> {GRADE_FORMULA_DESC}
            </td>
        </tr>
        {_disclaimer_tr(9, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_league_dna_infographic(df_dna, season, comp_type, theme_mode="dark", include_disclaimer=True):
    """네이버 블로그/카페용 리그별 DNA 대시보드 인포그래픽 HTML"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "tbl_hdr_bg": "#1e293b" if is_dark else "#e2e8f0",
        "tbl_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "txt_main": "#f8fafc" if is_dark else "#0f172a",
        "txt_body": "#cbd5e1" if is_dark else "#334155",
        "c_blue": "#38bdf8" if is_dark else "#1d4ed8",
        "c_green": "#34d399" if is_dark else "#047857",
        "c_red": "#fb7185" if is_dark else "#e11d48",
        "c_gold": "#fbbf24" if is_dark else "#d97706",
    }

    rows_html = ""
    for i, (_, r) in enumerate(df_dna.iterrows(), 1):
        bg = p["row_bg1"] if i % 2 == 1 else p["row_bg2"]
        ov_fg = p["c_red"] if r["2.5오버율"] >= 55 else (p["c_blue"] if r["2.5오버율"] <= 45 else p["txt_main"])
        fav_num = float(r.get("_fav_num", 0.0))
        fav_fg = p["c_green"] if fav_num >= 68 else (p["c_red"] if (0 < fav_num <= 52) else p["txt_body"])
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="padding: 9px 8px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: left; border-bottom: 1px solid {p['bd']};">{r['리그명']}<br><span style="font-size: 11px; font-weight: 700; color: {p['c_gold']};">{r['리그 성향']}</span></td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['경기수']}전</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['평균득점']}골</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">홈 {r['홈승률']}% · 무 {r['무승부율']}% · 원 {r['원정승률']}%</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; font-weight: 800; color: {ov_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['2.5오버율']}%</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['전반0.5오버']}% / {r['BTTS']}%</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; font-weight: 800; color: {fav_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['정배(≤1.7)적중']}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="7" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🌍 LEAGUE DNA DASHBOARD ({season} · {comp_type})</div>
                <div style="font-size: 22px; font-weight: 800; color: #ffffff;">주요 리그별 득점·승무패·정배 신뢰도 DNA 비교표</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">리그별 평균 득점, 무승부 빈도 및 정배(≤1.7) 실제 적중 비율 비교</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 8px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: left;">리그명 &amp; 성향</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">표본</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">평균득점</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">홈 / 무 / 원 비율</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">2.5 오버</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">전반0.5↑ / BTTS</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">정배(≤1.7) 적중</th>
        </tr>
        {rows_html}
        {_disclaimer_tr(7, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_round_rec_infographic(df_rec, theme_mode="dark", include_disclaimer=True):
    """네이버 블로그/카페용 이번 라운드 주목할 주요 매치 TOP 카드"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "tbl_hdr_bg": "#1e293b" if is_dark else "#e2e8f0",
        "tbl_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "txt_main": "#f8fafc" if is_dark else "#0f172a",
        "txt_body": "#cbd5e1" if is_dark else "#334155",
        "c_blue": "#38bdf8" if is_dark else "#1d4ed8",
        "c_green": "#34d399" if is_dark else "#047857",
        "c_gold": "#fbbf24" if is_dark else "#d97706",
    }

    rows_html = ""
    for i, (_, r) in enumerate(df_rec.head(10).iterrows(), 1):
        bg = p["row_bg1"] if i % 2 == 1 else p["row_bg2"]
        ev_txt = r.get("가치배당(+EV)", "-")
        sig_txt = r.get("배당시그널", "-")
        mgn_txt = r.get("환급마진", "-")
        ev_color = p["c_green"] if ev_txt != "-" else p["txt_body"]
        so_txt = r.get("동일배당(±0.03)", "-")
        tag_txt = r.get("주요태그", r.get("추천태그", ""))
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="padding: 10px 5px; font-size: 13px; font-weight: 800; color: {p['c_gold']}; text-align: center; border-bottom: 1px solid {p['bd']};">{i}</td>
            <td bgcolor="{bg}" style="padding: 10px 6px; font-size: 12px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['리그']}</td>
            <td bgcolor="{bg}" style="padding: 10px 8px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: left; border-bottom: 1px solid {p['bd']};">{r['경기']}<br><span style="font-size: 11px; font-weight: 600; color: {p['c_blue']};">{tag_txt}</span></td>
            <td bgcolor="{bg}" style="padding: 10px 6px; font-size: 12px; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['예상스코어']}<br><span style="font-size: 11px; color: {p['txt_body']};">{so_txt}</span></td>
            <td bgcolor="{bg}" style="padding: 10px 6px; font-size: 11.5px; font-weight: 800; color: {ev_color}; text-align: center; border-bottom: 1px solid {p['bd']};">{ev_txt}<br><span style="font-size: 11px; font-weight: 600; color: {p['c_gold']};">{sig_txt} · {mgn_txt}</span></td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="5" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🎯 ROUND MATCHUP SPOTLIGHT</div>
                <div style="font-size: 22px; font-weight: 800; color: #ffffff;">이번 라운드 데이터 주목 매치 &amp; 가치 지표 TOP {min(10, len(df_rec))}</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">양 팀 6각형 지수 · 포아송 · 업체별 1:1 동일배당(±0.03) · 환급마진 · +EV 교차 분석</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">순위</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">리그</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 8px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: left;">대진 &amp; 주요 지표</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">포아송 모델 &amp; 동일배당(±0.03)</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">가치배당(+EV) &amp; 환급마진</th>
        </tr>
        {rows_html}
        {_disclaimer_tr(5, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def _generate_charts_image(rpt, theme_mode="dark"):
    """개별 리포트용: 좌측 6각형 레이더 / 우측 최근 10경기 xGD 네온 에어리어 웨이브"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    is_dark = (theme_mode == "dark")
    bg_c = "#0f172a" if is_dark else "#ffffff"
    panel_c = "#1e293b" if is_dark else "#f8fafc"
    txt_c = "#f8fafc" if is_dark else "#0f172a"
    sub_c = "#cbd5e1" if is_dark else "#475569"
    grid_c = "#334155" if is_dark else "#cbd5e1"
    c_main = "#38bdf8" if is_dark else "#2563eb"
    c_opp = "#fb7185" if is_dark else "#e11d48"
    c_gold = "#fbbf24" if is_dark else "#d97706"
    c_mint = "#34d399" if is_dark else "#059669"

    fig = plt.figure(figsize=(11.8, 4.9), dpi=170, facecolor=bg_c)

    ax1 = fig.add_subplot(1, 2, 1, polar=True, facecolor=panel_c)
    labels = ["ATK", "DEF", "CTL", "FIN", "MNT", "VAL"]
    angles = np.linspace(0, 2 * np.pi, len(labels), endpoint=False).tolist()
    angles += angles[:1]

    scores = list(rpt["radar_scores"]) + [rpt["radar_scores"][0]]
    ax1.set_theta_offset(np.pi / 2)
    ax1.set_theta_direction(-1)
    ax1.set_ylim(0, 100)
    ax1.set_yticks([25, 50, 75, 100])
    ax1.set_yticklabels(["25", "50", "75", ""], color=sub_c, fontsize=9, fontweight="bold")
    ax1.set_xticks(angles[:-1])
    ax1.set_xticklabels(labels, color=txt_c, fontsize=12, fontweight="bold")
    ax1.spines["polar"].set_color(grid_c)
    ax1.grid(color=grid_c, linestyle="--", linewidth=0.9, alpha=0.85)

    if rpt.get("compare_radar_scores"):
        c_scores = list(rpt["compare_radar_scores"]) + [rpt["compare_radar_scores"][0]]
        ax1.plot(angles, c_scores, color=c_opp, linewidth=2.4, linestyle="--", label="Compare")
        ax1.fill(angles, c_scores, color=c_opp, alpha=0.18)
    else:
        avg_line = [50] * (len(labels) + 1)
        ax1.plot(angles, avg_line, color=sub_c, linewidth=1.6, linestyle=":", label="Avg (50)")

    ax1.plot(angles, scores, color=c_main, linewidth=2.8, label="Target")
    ax1.fill(angles, scores, color=c_main, alpha=0.30)
    ax1.set_title("6-AXIS POWER RADAR (0-100)", color=c_gold, fontsize=12.5, fontweight="bold", pad=16)
    leg1 = ax1.legend(loc="upper right", bbox_to_anchor=(1.28, 1.13), frameon=False, fontsize=10)
    for t in leg1.get_texts():
        t.set_color(txt_c)
        t.set_fontweight("bold")

    ax2 = fig.add_subplot(1, 2, 2, facecolor=panel_c)
    xgd_vals = rpt.get("recent10_xgd", [0.0])
    res_list = rpt.get("recent10_res", ["무"])
    n_pts = len(xgd_vals)
    x_raw = np.arange(1, n_pts + 1, dtype=float)
    y_raw = np.array(xgd_vals, dtype=float)

    if n_pts >= 2:
        xs_list, ys_list = [], []
        steps = 24
        for i in range(n_pts - 1):
            t = np.linspace(0, 1, steps, endpoint=(i == n_pts - 2))
            mu = (1 - np.cos(t * np.pi)) / 2.0
            xs_list.append(x_raw[i] + t * (x_raw[i + 1] - x_raw[i]))
            ys_list.append(y_raw[i] * (1 - mu) + y_raw[i + 1] * mu)
        x_sm, y_sm = np.concatenate(xs_list), np.concatenate(ys_list)
    else:
        x_sm, y_sm = x_raw, y_raw

    ax2.axhline(0, color=sub_c, linewidth=1.2, linestyle="--", alpha=0.8)
    ax2.plot(x_sm, y_sm, color=txt_c, linewidth=2.2, alpha=0.85, zorder=3)
    ax2.fill_between(x_sm, y_sm, 0, where=(y_sm >= 0), interpolate=True, color=c_mint, alpha=0.35, zorder=2)
    ax2.fill_between(x_sm, y_sm, 0, where=(y_sm < 0), interpolate=True, color=c_opp, alpha=0.35, zorder=2)

    y_span = max(1.2, float(np.max(np.abs(y_raw))) * 1.35)
    ax2.set_ylim(-y_span, y_span)
    for xi, yi, r_ch in zip(x_raw, y_raw, res_list):
        dot_c = c_main if r_ch == "승" else (c_gold if r_ch == "무" else c_opp)
        ax2.scatter([xi], [yi], color=dot_c, edgecolor=bg_c, linewidth=1.6, s=75, zorder=5)
        offset = y_span * 0.11 if yi >= 0 else -y_span * 0.16
        ax2.text(xi, yi + offset, f"{yi:+.1f}", color=txt_c, fontsize=8.8, fontweight="bold", ha="center", va="center", zorder=6)

    ax2.set_xticks(x_raw)
    ax2.set_xticklabels([f"M{int(i)}" for i in x_raw], color=sub_c, fontsize=9.5, fontweight="bold")
    ax2.set_ylabel("xGD (xG - xGA)", color=sub_c, fontsize=10.5, fontweight="bold")
    ax2.tick_params(axis="y", colors=sub_c, labelsize=9.5)
    ax2.grid(color=grid_c, linestyle="--", linewidth=0.6, alpha=0.55)
    for sp in ax2.spines.values():
        sp.set_color(grid_c)

    ax2.set_title(f"LAST {n_pts} MATCHES MOMENTUM (xGD WAVE)", color=c_gold, fontsize=12.5, fontweight="bold", pad=12)
    ax2.scatter([], [], color=c_main, s=55, label="Win")
    ax2.scatter([], [], color=c_gold, s=55, label="Draw")
    ax2.scatter([], [], color=c_opp, s=55, label="Loss")
    leg2 = ax2.legend(loc="upper left", ncol=3, frameon=True, facecolor=panel_c, edgecolor=grid_c, fontsize=9)
    for t in leg2.get_texts():
        t.set_color(txt_c)
        t.set_fontweight("bold")

    plt.tight_layout(pad=2.0)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg_c, bbox_inches="tight")
    plt.close(fig)
    png_bytes = buf.getvalue()
    return f"data:image/png;base64,{base64.b64encode(png_bytes).decode('utf-8')}", png_bytes


def _generate_matchup_chart_image(prev, theme_mode="dark"):
    """1:1 매치 프리뷰용: 좌측 양팀 6각형 겹치기 / 우측 포아송 승무패 & TOP3 스코어 확률"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    is_dark = (theme_mode == "dark")
    bg_c = "#0f172a" if is_dark else "#ffffff"
    panel_c = "#1e293b" if is_dark else "#f8fafc"
    txt_c = "#f8fafc" if is_dark else "#0f172a"
    sub_c = "#cbd5e1" if is_dark else "#475569"
    grid_c = "#334155" if is_dark else "#cbd5e1"
    c_home = "#38bdf8" if is_dark else "#2563eb"
    c_away = "#fb7185" if is_dark else "#e11d48"
    c_gold = "#fbbf24" if is_dark else "#d97706"
    c_mint = "#34d399" if is_dark else "#059669"

    fig = plt.figure(figsize=(11.8, 4.9), dpi=170, facecolor=bg_c)

    ax1 = fig.add_subplot(1, 2, 1, polar=True, facecolor=panel_c)
    labels = ["ATK", "DEF", "CTL", "FIN", "MNT", "VAL"]
    angles = np.linspace(0, 2 * np.pi, len(labels), endpoint=False).tolist()
    angles += angles[:1]
    h_sc = list(prev["h_radar"]) + [prev["h_radar"][0]]
    a_sc = list(prev["a_radar"]) + [prev["a_radar"][0]]

    ax1.set_theta_offset(np.pi / 2)
    ax1.set_theta_direction(-1)
    ax1.set_ylim(0, 100)
    ax1.set_yticks([25, 50, 75, 100])
    ax1.set_yticklabels(["25", "50", "75", ""], color=sub_c, fontsize=9, fontweight="bold")
    ax1.set_xticks(angles[:-1])
    ax1.set_xticklabels(labels, color=txt_c, fontsize=12, fontweight="bold")
    ax1.spines["polar"].set_color(grid_c)
    ax1.grid(color=grid_c, linestyle="--", linewidth=0.9, alpha=0.85)

    ax1.plot(angles, h_sc, color=c_home, linewidth=2.8, label="HOME")
    ax1.fill(angles, h_sc, color=c_home, alpha=0.28)
    ax1.plot(angles, a_sc, color=c_away, linewidth=2.5, linestyle="--", label="AWAY")
    ax1.fill(angles, a_sc, color=c_away, alpha=0.20)
    ax1.set_title("HEAD-TO-HEAD 6-AXIS RADAR", color=c_gold, fontsize=12.5, fontweight="bold", pad=16)
    leg1 = ax1.legend(loc="upper right", bbox_to_anchor=(1.28, 1.13), frameon=False, fontsize=10)
    for t in leg1.get_texts():
        t.set_color(txt_c)
        t.set_fontweight("bold")

    ax2 = fig.add_subplot(1, 2, 2, facecolor=panel_c)
    poiss = prev["poiss"]
    cats = ["HOME WIN", "DRAW", "AWAY WIN", f"OVER {prev['ou_line']}"]
    vals = [poiss["hw_pct"], poiss["dr_pct"], poiss["aw_pct"], poiss["ov_pct"]]
    bar_cols = [c_home, c_gold, c_away, c_mint]
    y_pos = np.arange(len(cats))

    bars = ax2.barh(y_pos, vals, color=bar_cols, height=0.55, alpha=0.9)
    ax2.set_yticks(y_pos)
    ax2.set_yticklabels(cats, color=txt_c, fontsize=10.5, fontweight="bold")
    ax2.invert_yaxis()
    ax2.set_xlim(0, 100)
    ax2.set_xlabel("Poisson Probability (%)", color=sub_c, fontsize=10, fontweight="bold")
    ax2.tick_params(axis="x", colors=sub_c, labelsize=9.5)
    ax2.grid(axis="x", color=grid_c, linestyle="--", linewidth=0.6, alpha=0.6)
    for sp in ax2.spines.values():
        sp.set_color(grid_c)

    for b, v in zip(bars, vals):
        ax2.text(min(96, v + 2.0), b.get_y() + b.get_height() / 2.0, f"{v:.1f}%", color=txt_c, fontsize=10.5, fontweight="bold", va="center")

    top3_str = "  |  ".join([f"{sc} ({pr}%)" for sc, pr in poiss["top3_scores"]])
    ax2.set_title(f"POISSON WIN PROB  |  TOP3: {top3_str}", color=c_gold, fontsize=10.8, fontweight="bold", pad=12)

    plt.tight_layout(pad=2.0)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg_c, bbox_inches="tight")
    plt.close(fig)
    png_bytes = buf.getvalue()
    return f"data:image/png;base64,{base64.b64encode(png_bytes).decode('utf-8')}", png_bytes


def _build_3line_summary(rpt):
    """스카우팅 핵심 지표 기반 3줄 객관적 총평 생성"""
    lines = []
    if rpt["h_n"] >= 2 and rpt["a_n"] >= 2:
        if rpt["h_ppg"] - rpt["a_ppg"] >= 0.8:
            ha_txt = f"홈 경기당 승점 {rpt['h_ppg']}점 vs 원정 {rpt['a_ppg']}점으로 뚜렷한 안방 강세"
        elif rpt["a_ppg"] - rpt["h_ppg"] >= 0.8:
            ha_txt = f"원정 경기당 승점 {rpt['a_ppg']}점 vs 홈 {rpt['h_ppg']}점으로 원정 강세"
        else:
            ha_txt = f"홈({rpt['h_ppg']}점)·원정({rpt['a_ppg']}점) 기복이 적은 균형 잡힌 흐름"
    else:
        ha_txt = f"시즌 승률 {rpt['win_pct']}%({rpt['w']}승 {rpt['d']}무 {rpt['l']}패)"
    lines.append(f"① <b>전력·흐름:</b> 종합 <b>{rpt['grade']}등급({rpt['radar_avg']}점)</b> · {ha_txt}이며, {rpt['streak_text']}입니다.")

    if rpt["pts_diff"] >= 2.5:
        xp_txt = f"실제 승점이 기대승점(xPts)보다 {rpt['pts_diff']:+.1f}점 높아 <b>기대치 상회(과열) 구간</b>"
    elif rpt["pts_diff"] <= -2.5:
        xp_txt = f"경기 내용(xPts) 대비 승점이 {rpt['pts_diff']:+.1f}점 낮아 <b>기대치 하회(저평가) 구간</b>"
    else:
        xp_txt = f"승점({rpt['pts']})과 기대승점({rpt['xpts']})이 일치해 <b>경기력 그대로 성적</b>이 나오는 중"
    lines.append(f"② <b>내용·효율:</b> {xp_txt}이며, 평균 xGD는 <b>{rpt['xgd']:+.2f}</b>(키퍼 선방률 {rpt['gk_save_pct']}%)입니다.")

    if rpt["roi_pct"] >= 10:
        roi_txt = f"승 배당 누적 ROI <b>{rpt['roi_pct']:+.1f}%</b>로 배당 대비 실제 승률이 높은 편"
    elif rpt["roi_pct"] <= -10:
        roi_txt = f"승 배당 누적 ROI <b>{rpt['roi_pct']:+.1f}%</b>로 배당 기대치 대비 실제 승률이 낮은 편"
    else:
        roi_txt = f"승 배당 누적 ROI <b>{rpt['roi_pct']:+.1f}%</b>(정배 승률 {rpt['fav_win_pct']}%)"
    ou_bias = f"{rpt['sel_ou']} 오버 빈도 우세({rpt['sel_ov_pct']}%)" if rpt["sel_ov_pct"] >= 58 else (
        f"{rpt['sel_ou']} 언더 빈도 우세({rpt['sel_un_pct']}%)" if rpt["sel_un_pct"] >= 58 else f"{rpt['sel_ou']} 언오버 균형({rpt['sel_ov_pct']}%)"
    )
    lines.append(f"③ <b>배당·득점 성향:</b> {roi_txt}이며, 득점 패턴은 <b>{ou_bias}</b> · BTTS {rpt['btts_pct']}%입니다.")
    return lines


def generate_naver_executive_summary_card(prev, sim=None, theme_mode="dark", include_disclaimer=False):
    """[신규] 모바일 최적화 1장 핵심 요약 & 4대 지표 컨센서스 카드
    - 부상자 반영 시뮬레이션(sim)이 있으면 최종 메인 확률로 단일화해 결론 충돌 제거
    - 배트맨 vs 해외 평균 배당 및 편차 병기
    - 4개 축(배당 시장 · 6각형 전력 · 최종 시뮬 · 동일배당)의 일치도/충돌도 명시
    """
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#38bdf8" if is_dark else "#1e293b",
        "sec_bg": "#1e293b" if is_dark else "#e2e8f0",
        "sec_fg": "#38bdf8" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#cbd5e1",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#475569",
        "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "red": "#fb7185" if is_dark else "#e11d48",
        "green": "#34d399" if is_dark else "#047857",
        "gold": "#fbbf24" if is_dark else "#d97706",
    }

    hm, aw = prev["home"], prev["away"]
    po = prev["poiss"]

    # 최종 기준 확률: 부상자 반영 시뮬레이션이 있으면 우선 사용 (결론 충돌 완전 해소)
    if sim:
        fin_hw, fin_dr, fin_aw = sim["hw_pct"], sim["dr_pct"], sim["aw_pct"]
        fin_ov, fin_hc = sim["ov_pct"], sim["hc_w_pct"]
        fin_top_sc = sim["top5_scores"][0]
        model_lbl = f"부상자 반영 {sim['n_sims']:,}회 시뮬 최종 기준"
        inj_cnt_h, inj_cnt_a = sim["h_inj"]["count"], sim["a_inj"]["count"]
        inj_note = f"홈 결장 {inj_cnt_h}명(-{sim['h_inj']['atk_drop_pct']}%) · 원정 결장 {inj_cnt_a}명(-{sim['a_inj']['atk_drop_pct']}%)"
    else:
        fin_hw, fin_dr, fin_aw = po["hw_pct"], po["dr_pct"], po["aw_pct"]
        fin_ov, fin_hc = po["ov_pct"], po["hc_w_pct"]
        fin_top_sc = po["top3_scores"][0]
        model_lbl = "기본 포아송 모델 기준"
        inj_note = "결장자 보정 미적용"

    # 4대 지표 방향성 판별 (H / D / A / N)
    # 1) 배당 시장
    bm_h, bm_d, bm_a = prev["bm_h"], prev["bm_d"], prev["bm_a"]
    if bm_h >= 1.01 and bm_a >= 1.01:
        if bm_h + 0.15 < bm_a:
            s_mkt, mkt_txt = "H", f"{hm} 우세 (배트맨 {bm_h:.2f})"
        elif bm_a + 0.15 < bm_h:
            s_mkt, mkt_txt = "A", f"{aw} 우세 (배트맨 {bm_a:.2f})"
        else:
            s_mkt, mkt_txt = "D", f"박빙/접전 ({bm_h:.2f} vs {bm_a:.2f})"
    else:
        s_mkt, mkt_txt = "N", "배당 미입력"

    # 2) 6각형 전력 지수
    gap_pw = round(prev["h_avg"] - prev["a_avg"], 1)
    if gap_pw >= 5.0:
        s_pw, pw_txt = "H", f"{hm} 우세 ({prev['h_avg']} vs {prev['a_avg']}점)"
    elif gap_pw <= -5.0:
        s_pw, pw_txt = "A", f"{aw} 우세 ({prev['h_avg']} vs {prev['a_avg']}점)"
    else:
        s_pw, pw_txt = "D", f"전력 호각 ({prev['h_avg']} vs {prev['a_avg']}점)"

    # 3) 최종 확률 모델 (부상자 보정 반영)
    if fin_hw >= 48.0 and (fin_hw - fin_aw) >= 10.0:
        s_sim, sim_txt = "H", f"{hm} 우세 ({fin_hw}% · 최다 {fin_top_sc[0]})"
    elif fin_aw >= 48.0 and (fin_aw - fin_hw) >= 10.0:
        s_sim, sim_txt = "A", f"{aw} 우세 ({fin_aw}% · 최다 {fin_top_sc[0]})"
    else:
        s_sim, sim_txt = "D", f"접전/변동성↑ (승{fin_hw}%/무{fin_dr}%/패{fin_aw}%)"

    # 4) 과거 동일배당 흐름 (배트맨/해외 합산)
    so_sig = prev.get("same_odds_signal", "N")
    so_short = prev.get("same_odds_short", "유사배당 표본 부족")

    active_sigs = [s for s in [s_mkt, s_pw, s_sim, so_sig] if s != "N"]
    if active_sigs:
        top_dir, top_cnt = Counter(active_sigs).most_common(1)[0]
        dir_name = f"{hm} 우세" if top_dir == "H" else (f"{aw} 우세" if top_dir == "A" else "접전/무승부 경향")
        if top_cnt >= 3:
            cons_badge = f"🟢 지표 일치도 높음 ({len(active_sigs)}개 중 {top_cnt}개 → {dir_name})"
            cons_col = p["green"]
            cons_desc = f"주요 데이터 축이 <b>{dir_name}</b> 방향으로 수렴하고 있습니다. ({inj_note})"
        elif top_cnt == 2 and len(set(active_sigs)) <= 2:
            cons_badge = f"🟡 부분 일치 · 혼조 ({len(active_sigs)}개 중 {top_cnt}개 → {dir_name})"
            cons_col = p["gold"]
            cons_desc = f"일부 지표 간 온도차가 관측되는 구간입니다. 결장 변수와 배당 흐름을 함께 확인하세요. ({inj_note})"
        else:
            cons_badge = "🔴 지표 충돌 구간 (변동성 높음 · 신중 접근)"
            cons_col = p["red"]
            cons_desc = f"배당·전력·부상 시뮬레이션 지표가 서로 다른 방향을 가리키는 고변동성 매치입니다. ({inj_note})"
    else:
        cons_badge = "⚪ 지표 표본 누적 중"
        cons_col = p["sub"]
        cons_desc = inj_note

    # 배트맨 vs 해외 평균 배당 비교 문자열
    ov_cnt = int(prev.get("ov_cnt", 0))
    ov_avg = prev.get("ov_avg", (0.0, 0.0, 0.0))
    bm_diff = prev.get("bm_diff", (0.0, 0.0, 0.0))
    if bm_h >= 1.01 and bm_a >= 1.01:
        bm_line = f"<b>{bm_h:.2f}</b> / <b>{bm_d:.2f}</b> / <b>{bm_a:.2f}</b>"
    else:
        bm_line = "미입력"
    if ov_cnt > 0 and ov_avg[0] >= 1.01:
        ov_line = (
            f"<b>{ov_avg[0]:.2f}</b> / <b>{ov_avg[1]:.2f}</b> / <b>{ov_avg[2]:.2f}</b> "
            f"<span style='color:{p['sub']}; font-size:11.5px;'>(편차 {bm_diff[0]:+.2f} / {bm_diff[1]:+.2f} / {bm_diff[2]:+.2f})</span>"
        )
        ov_lbl = f"해외 {ov_cnt}사 평균"
    else:
        ov_line = "미입력"
        ov_lbl = "해외 평균"

    ou_dir = f"{prev['ou_line']} 오버 우세 ({fin_ov}%)" if fin_ov >= 56 else (
        f"{prev['ou_line']} 언더 우세 ({round(100 - fin_ov, 1)}%)" if fin_ov <= 44 else f"{prev['ou_line']} 기준 균형 (오버 {fin_ov}%)"
    )

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="3" bgcolor="#0f172a" style="background-color: #0f172a; padding: 15px 18px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">⚡ 1-MINUTE EXECUTIVE BRIEFING ({prev['league']} · {prev['date']})</div>
                <div style="font-size: 20px; font-weight: 900; color: #ffffff;">{hm} <span style="color:#94a3b8; font-size:14px;">({prev['h_grade']}·{prev['h_avg']}점)</span> vs {aw} <span style="color:#94a3b8; font-size:14px;">({prev['a_grade']}·{prev['a_avg']}점)</span></div>
                <div style="font-size: 12.5px; font-weight: 800; color: {cons_col}; margin-top: 6px;">{cons_badge}</div>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 11px 16px; font-size: 12.5px; color: {p['body']}; line-height: 1.75; border-bottom: 1px solid {p['bd']}; text-align: left;">
                <b style="color:{p['txt']};">📌 종합 진단:</b> {cons_desc}<br>
                <b style="color:{p['txt']};">🏢 배트맨 배당:</b> {bm_line} &nbsp;|&nbsp; <b style="color:{p['txt']};">🌐 {ov_lbl}:</b> {ov_line}
            </td>
        </tr>
        <tr>
            <td width="33%" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 12px 8px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11px; color: {p['sub']}; font-weight: 700;">🏠 {hm} 승 ({model_lbl.split()[0]})</div>
                <div style="font-size: 20px; font-weight: 900; color: {p['blue']}; margin-top: 3px;">{fin_hw}%</div>
            </td>
            <td width="34%" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 12px 8px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11px; color: {p['sub']}; font-weight: 700;">⚖️ 무승부</div>
                <div style="font-size: 20px; font-weight: 900; color: {p['gold']}; margin-top: 3px;">{fin_dr}%</div>
            </td>
            <td width="33%" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 12px 8px; text-align: center; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11px; color: {p['sub']}; font-weight: 700;">🚗 {aw} 승</div>
                <div style="font-size: 20px; font-weight: 900; color: {p['red']}; margin-top: 3px;">{fin_aw}%</div>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 11px 16px; font-size: 12.5px; color: {p['body']}; line-height: 1.85; text-align: left;">
                <b style="color:{p['txt']};">① 배당 시장:</b> {mkt_txt} &nbsp;|&nbsp; <b style="color:{p['txt']};">② 6각형 전력:</b> {pw_txt}<br>
                <b style="color:{p['txt']};">③ 최종 시뮬({model_lbl}):</b> {sim_txt} &nbsp;|&nbsp; <b style="color:{p['txt']};">④ 과거 동일배당:</b> {so_short}<br>
                <b style="color:{p['txt']};">⚽ 득점·핸디 지표:</b> {ou_dir} · 핸디({format_hc_label(prev['hc_line'])}) 홈 적중률 <b>{fin_hc}%</b> · 최다 예상 스코어 <b>{fin_top_sc[0]} ({fin_top_sc[1]}%)</b>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 8px 16px; font-size: 11px; color: {p['sub']}; text-align: left; border-top: 1px solid {p['bd']};">
                📐 <b>등급 산출 기준:</b> {GRADE_FORMULA_DESC}
            </td>
        </tr>
        {_disclaimer_tr(3, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_matchup_preview_infographic(prev, theme_mode="dark", cafe_mode=False, include_disclaimer=True):
    """네이버 블로그/카페용 1:1 매치 프리뷰 (배트맨 vs 해외 평균 배당 병기 + 객관적 리포트 어조)"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "sec_hdr_bg": "#1e293b" if is_dark else "#cbd5e1",
        "sec_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_strong": "#475569" if is_dark else "#cbd5e1",
        "txt_main": "#f8fafc" if is_dark else "#0f172a",
        "txt_body": "#cbd5e1" if is_dark else "#334155",
        "txt_sub": "#94a3b8" if is_dark else "#475569",
        "c_home": "#38bdf8" if is_dark else "#1d4ed8",
        "c_away": "#fb7185" if is_dark else "#e11d48",
        "c_green": "#34d399" if is_dark else "#047857",
        "c_gold": "#fbbf24" if is_dark else "#d97706",
    }
    empty_c = "#334155" if is_dark else "#cbd5e1"
    ov_total_bms = int(prev.get("ov_total_bms", 10))
    ov_cnt = int(prev.get("ov_cnt", 0))
    ov_avg = prev.get("ov_avg", (0.0, 0.0, 0.0))

    def _logo_tag(src, alt_name):
        if cafe_mode or not src:
            return ""
        return f"<img src='{src}' alt='{alt_name}' width='56' height='56' style='width: 56px; height: 56px; object-fit: contain; border: 0;' />"

    def _tape_row(label, h_val, a_val, h_txt, a_txt, lower_better=False, idx=0):
        bg = p["row_bg1"] if idx % 2 == 0 else p["row_bg2"]
        h_win = (h_val < a_val) if lower_better else (h_val > a_val)
        a_win = (a_val < h_val) if lower_better else (a_val > h_val)
        h_fg = p["c_home"] if h_win else p["txt_body"]
        a_fg = p["c_away"] if a_win else p["txt_body"]
        tot = abs(h_val) + abs(a_val)
        h_w = max(8, min(92, int(round((abs(h_val) / tot) * 100)))) if tot > 0 else 50
        if cafe_mode:
            h_blk = max(1, min(13, int(round((h_w / 100.0) * 14))))
            a_blk = 14 - h_blk
            bar_block = (
                f"<div style='font-size: 12px; letter-spacing: 1px; line-height: 1.2;'>"
                f"<span style='color: {p['c_home']};'>{'█' * h_blk}</span>"
                f"<span style='color: {p['c_away']};'>{'█' * a_blk}</span>"
                f"</div>"
            )
        else:
            bar_block = (
                f"<div style='width: 100%; height: 8px; background-color: {p['c_away']}; border-radius: 4px; overflow: hidden;'>"
                f"<div style='width: {h_w}%; height: 8px; background-color: {p['c_home']};'></div>"
                f"</div>"
            )
        return f"""
        <tr>
            <td colspan="1" width="26%" bgcolor="{bg}" style="background-color: {bg}; padding: 10px 10px; width: 26%; font-size: 13.5px; font-weight: 800; color: {h_fg}; text-align: right; white-space: nowrap; border-bottom: 1px solid {p['bd']};">{h_txt}</td>
            <td colspan="3" width="48%" bgcolor="{bg}" style="background-color: {bg}; padding: 10px 8px; width: 48%; text-align: center; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 12px; font-weight: 700; color: {p['txt_sub']}; margin-bottom: 5px;">{label}</div>
                {bar_block}
            </td>
            <td colspan="1" width="26%" bgcolor="{bg}" style="background-color: {bg}; padding: 10px 10px; width: 26%; font-size: 13.5px; font-weight: 800; color: {a_fg}; text-align: left; white-space: nowrap; border-bottom: 1px solid {p['bd']};">{a_txt}</td>
        </tr>
        """

    hs, as_ = prev["h_split"], prev["a_split"]
    tape_html = ""
    tape_html += _tape_row("홈 성적 승률 vs 원정 성적 승률", hs["win_pct"], as_["win_pct"], f"{hs['win_pct']}% ({hs['n']}전)", f"{as_['win_pct']}% ({as_['n']}전)", False, 0)
    tape_html += _tape_row("경기당 승점 (홈 vs 원정)", hs["ppg"], as_["ppg"], f"{hs['ppg']}점", f"{as_['ppg']}점", False, 1)
    tape_html += _tape_row("평균 득점 (홈 vs 원정)", hs["gf"], as_["gf"], f"{hs['gf']}골", f"{as_['gf']}골", False, 2)
    tape_html += _tape_row("평균 실점 (홈 vs 원정 · 낮을수록 우수)", hs["ga"], as_["ga"], f"{hs['ga']}실점", f"{as_['ga']}실점", True, 3)
    tape_html += _tape_row("기대득점 xG (홈 vs 원정)", hs["xg"], as_["xg"], f"{hs['xg']}", f"{as_['xg']}", False, 4)
    tape_html += _tape_row(f"언오버 {prev['ou_line']} 오버율", hs["ov_pct"], as_["ov_pct"], f"{hs['ov_pct']}%", f"{as_['ov_pct']}%", False, 5)
    tape_html += _tape_row("시즌 승 배당 ROI", prev["h_roi"], prev["a_roi"], f"{prev['h_roi']:+.1f}%", f"{prev['a_roi']:+.1f}%", False, 6)

    poiss = prev["poiss"]
    top3_html = " &nbsp;|&nbsp; ".join([f"<b style='color: {p['txt_main']};'>{sc}</b> ({pr}%)" for sc, pr in poiss["top3_scores"]])
    ev_badges_html = " &nbsp; ".join([f"<span style='background-color: #064e3b; color: #34d399; padding: 3px 9px; border-radius: 5px; font-size: 12px; font-weight: 800;'>{b}</span>" for b in prev["ev_badges"]]) if prev["ev_badges"] else f"<span style='color: {p['txt_sub']};'>배당 대비 뚜렷한 +EV 구간 없음 (균형 구간)</span>"

    odds_lines = []
    if prev["bm_h"] >= 1.01 and prev["bm_a"] >= 1.01:
        odds_lines.append(f"배트맨<br><b style='color:#e2e8f0; font-size:11.5px;'>{prev['bm_h']:.2f} · {prev['bm_d']:.2f} · {prev['bm_a']:.2f}</b>")
    if ov_cnt > 0 and ov_avg[0] >= 1.01:
        odds_lines.append(f"해외 {ov_cnt}사 평균<br><b style='color:#38bdf8; font-size:11px;'>{ov_avg[0]:.2f} · {ov_avg[1]:.2f} · {ov_avg[2]:.2f}</b>")
    odds_html = (
        "<div style='font-size: 10.5px; color: #94a3b8; margin-top: 5px; line-height: 1.45; white-space: nowrap;'>"
        + "<div style='margin-top:4px;'></div>".join(odds_lines)
        + "</div>"
    ) if odds_lines else "<div style='font-size: 11px; color: #94a3b8; margin-top: 6px; white-space: nowrap;'>배당 미입력</div>"

    if cafe_mode:
        axis_meta = [
            ("ATK · 공격력", 0), ("DEF · 수비력", 1), ("CTL · 주도권", 2),
            ("FIN · 결정력", 3), ("MNT · 멘탈/집중", 4), ("VAL · 배당가치", 5),
        ]
        radar_trs = ""
        for r_i, (a_lbl, a_idx) in enumerate(axis_meta):
            hv = float(prev["h_radar"][a_idx])
            av = float(prev["a_radar"][a_idx])
            radar_trs += _tape_row(a_lbl, hv, av, f"{hv:.1f}점", f"{av:.1f}점", False, r_i)

        prob_items = [
            (f"🏠 {prev['home']} 승", poiss["hw_pct"], p["c_home"]),
            ("⚖️ 무승부", poiss["dr_pct"], p["c_gold"]),
            (f"🚗 {prev['away']} 승", poiss["aw_pct"], p["c_away"]),
            (f"⚡ {prev['ou_line']} 오버", poiss["ov_pct"], p["c_green"]),
        ]
        prob_trs = ""
        for p_i, (p_lbl, p_val, p_col) in enumerate(prob_items):
            bg_p = p["row_bg1"] if p_i % 2 == 0 else p["row_bg2"]
            filled = max(1, min(16, int(round((p_val / 100.0) * 16))))
            empty = 16 - filled
            bar_p = f"<span style='color:{p_col}; letter-spacing:1px;'>{'█' * filled}</span><span style='color:{empty_c}; letter-spacing:1px;'>{'░' * empty}</span>"
            prob_trs += f"""
            <tr>
                <td colspan="1" width="26%" bgcolor="{bg_p}" style="background-color: {bg_p}; padding: 8px 10px; font-size: 12.5px; font-weight: 800; color: {p['txt_main']}; text-align: right; white-space: nowrap; border-bottom: 1px solid {p['bd']};">{p_lbl}</td>
                <td colspan="3" width="48%" bgcolor="{bg_p}" style="background-color: {bg_p}; padding: 8px 8px; font-size: 13px; text-align: center; white-space: nowrap; border-bottom: 1px solid {p['bd']};">{bar_p}</td>
                <td colspan="1" width="26%" bgcolor="{bg_p}" style="background-color: {bg_p}; padding: 8px 10px; font-size: 13px; font-weight: 900; color: {p_col}; text-align: left; white-space: nowrap; border-bottom: 1px solid {p['bd']};">{p_val:.1f}%</td>
            </tr>
            """

        chart_section_html = f"""
        <tr>
            <th colspan="5" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                📊 양 팀 6각형 전력 비교 (🔵 {prev['home']} vs 🔴 {prev['away']})
            </th>
        </tr>
        {radar_trs}
        <tr>
            <th colspan="5" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                🎲 기본 포아송 모델 승부 확률 (부상자 보정 전 · {prev['ou_line']} 오버 포함)
            </th>
        </tr>
        {prob_trs}
        """
    else:
        chart_section_html = f"""
        <tr>
            <th colspan="5" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                ⬡ 양 팀 6각형 전력 비교 &amp; 기본 포아송 승부 확률 (부상자 보정 전)
            </th>
        </tr>
        <tr>
            <td colspan="5" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 14px 12px; text-align: center; border-bottom: 1px solid {p['bd_strong']};">
                <img src="{prev['chart_uri']}" alt="Head to Head Preview Chart" style="width: 100%; max-width: 780px; height: auto; border-radius: 8px; border: 1px solid {p['bd']};" />
            </td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; table-layout: fixed; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <colgroup>
            <col style="width: 26%;" />
            <col style="width: 13%;" />
            <col style="width: 22%;" />
            <col style="width: 13%;" />
            <col style="width: 26%;" />
        </colgroup>
        <tr>
            <td colspan="5" bgcolor="#0f172a" style="background-color: #0f172a; padding: 12px 16px 4px 16px; text-align: center; font-size: 12px; color: #fbbf24; font-weight: 800;">
                ⚔️ 1:1 MATCHUP PREVIEW &amp; POISSON MODEL ({prev['league']} · {prev['date']})
            </td>
        </tr>
        <tr>
            <td colspan="2" width="39%" bgcolor="#0f172a" style="background-color: #0f172a; width: 39%; padding: 12px 8px 18px 8px; text-align: center; vertical-align: middle;">
                {_logo_tag(prev['h_logo'], prev['home'])}
                <div style="font-size: 19px; font-weight: 900; color: #38bdf8; margin-top: 6px; white-space: nowrap;">{prev['home']}</div>
                <div style="font-size: 11.5px; color: #cbd5e1; margin-top: 4px; white-space: nowrap;">HOME · <b style="color: #f8fafc;">{prev['h_grade']}등급</b> ({prev['h_avg']}점) · {prev['h_r5']}</div>
            </td>
            <td colspan="1" width="22%" bgcolor="#0f172a" style="background-color: #0f172a; width: 22%; padding: 12px 4px 18px 4px; text-align: center; vertical-align: middle;">
                <div style="font-size: 26px; font-weight: 900; color: #fbbf24; line-height: 1.1;">VS</div>
                {odds_html}
            </td>
            <td colspan="2" width="39%" bgcolor="#0f172a" style="background-color: #0f172a; width: 39%; padding: 12px 8px 18px 8px; text-align: center; vertical-align: middle;">
                {_logo_tag(prev['a_logo'], prev['away'])}
                <div style="font-size: 19px; font-weight: 900; color: #fb7185; margin-top: 6px; white-space: nowrap;">{prev['away']}</div>
                <div style="font-size: 11.5px; color: #cbd5e1; margin-top: 4px; white-space: nowrap;">AWAY · <b style="color: #f8fafc;">{prev['a_grade']}등급</b> ({prev['a_avg']}점) · {prev['a_r5']}</div>
            </td>
        </tr>
        <tr>
            <td colspan="5" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 14px 18px; font-size: 13.5px; color: {p['txt_body']}; line-height: 1.9; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                <b style="color: {p['c_gold']};">🎲 기본 포아송 예상 스코어 TOP 3:</b> {top3_html} &nbsp;(기대득점 {poiss['lam_h']} vs {poiss['lam_a']})<br>
                <b style="color: {p['txt_main']};">📊 동일배당 역대 흐름 (±0.03):</b> {prev['same_odds_summary']}<br>
                <b style="color: {p['txt_main']};">📡 배트맨 vs 해외 배당 비교:</b> {prev['odds_div_summary']}<br>
                <b style="color: {p['txt_main']};">🔄 xPts 기대승점 괴리 진단:</b> {prev['xpts_note']}<br>
                <b style="color: {p['txt_main']};">📐 기준점 통계 분포:</b> 핸디({format_hc_label(prev['hc_line'])}) 홈 적중 <b style="color: {p['c_home']};">{poiss['hc_w_pct']}%</b> · 언오버({prev['ou_line']}) 오버 <b style="color: {p['c_green']};">{poiss['ov_pct']}%</b><br>
                <b style="color: {p['c_gold']};">🎯 배당·기준점 엇박자 진단:</b> {prev.get('mismatch_note', '-')}<br>
                <b style="color: {p['txt_main']};">🛡️ 팀별 경기력 변동성:</b> {prev.get('stability_note', '-')}<br>
                <b style="color: {p['txt_main']};">📈 리그 평균 대비 득실 편차:</b> {prev.get('league_rel_note', '-')}<br>
                <b style="color: {p['txt_main']};">💎 가치 배당(+EV) 지표:</b> {ev_badges_html}<br>
                <b style="color: {p['txt_main']};">⚔️ 역대 맞대결(H2H):</b> {prev['h2h_summary']}
            </td>
        </tr>
        {chart_section_html}
        <tr>
            <th colspan="5" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                ⚖️ TALE OF THE TAPE — 🔵 {prev['home']}(홈 성적) vs 🔴 {prev['away']}(원정 성적)
            </th>
        </tr>
        {tape_html}
        <tr>
            <th colspan="5" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                ♟️ 전술·경기 양상 &amp; 전반전(HT) 0.5 오버 · 골 타이밍 상성
            </th>
        </tr>
        <tr>
            <td colspan="5" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 13px 18px; font-size: 13.5px; color: {p['txt_body']}; line-height: 1.85; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                <b style="color: {p['txt_main']};">• 포메이션 &amp; 템포:</b> {prev['tactics_matchup']}<br>
                <b style="color: {p['txt_main']};">• 전반전(HT) 특화:</b> {prev['ht_note']}<br>
                <b style="color: {p['txt_main']};">• 골 타이밍 분포:</b> {prev['goal_timing_note']}
            </td>
        </tr>
        <tr>
            <th colspan="5" bgcolor="#0f172a" style="background-color: #0f172a; padding: 10px 16px; font-size: 14px; color: #34d399; text-align: left;">
                📊 기본 모델 지표 요약 &amp; 주요 변동 변수
            </th>
        </tr>
        <tr>
            <td colspan="5" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 14px 18px; font-size: 14px; color: {p['txt_main']}; line-height: 1.9; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                <b style="color: {p['c_green']};">✅ 데이터 우세 방향:</b> {prev['main_pick']}<br>
                <b style="color: {p['c_home']};">📌 득점·기준점 경향:</b> {prev['sub_pick']}<br>
                <b style="color: {p['c_away']};">⚠️ 주요 체크 변수:</b> <span style="color: {p['txt_body']};">{prev['risk_warning']}</span>
            </td>
        </tr>
        <tr>
            <th colspan="5" bgcolor="#0f172a" style="background-color: #0f172a; padding: 9px 16px; font-size: 13px; color: #fbbf24; text-align: left;">
                📖 지표 산출 기준 및 용어 안내
            </th>
        </tr>
        <tr>
            <td colspan="5" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 12px 18px; font-size: 12.5px; color: {p['txt_body']}; line-height: 1.8; text-align: left;">
                <b style="color: {p['txt_main']};">① 포아송(Poisson) 모델이란?</b> 홈팀 공격력(xG)과 원정팀 수비력(xGA)을 확률 모델에 대입해 스코어별 출현 확률을 산출하는 통계 기법입니다. (결장자 보정 수치는 하단 시뮬레이션 및 상단 핵심 요약 카드 기준)<br>
                <b style="color: {p['txt_main']};">② 등급·점수 산출 방식:</b> {GRADE_FORMULA_DESC}<br>
                <b style="color: {p['txt_main']};">③ 동일배당 역대 흐름(±0.03):</b> 배트맨 및 해외 {ov_total_bms}개사 각각 자기 배당과 유사(±0.03)했던 과거 경기의 실제 승·무·패 분포 통계입니다.
            </td>
        </tr>
        {_disclaimer_tr(5, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """
# ==================== PART 2 끝 (엔터 1번 후 PART 3 붙여넣기) ====================
# ==================== PART 3 시작 ====================

def generate_naver_scouting_infographic(rpt, theme_mode="dark", cafe_mode=False, include_disclaimer=True):
    """네이버 블로그/카페용 개별 팀 종합 스카우팅 리포트 (등급 기준 명시 + 해외 업체 수 자동 통일)"""
    is_dark = (theme_mode == "dark")

    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "banner_bg": "#0f172a",
        "kpi_bg": "#111827" if is_dark else "#f1f5f9",
        "sec_hdr_bg": "#1e293b" if is_dark else "#cbd5e1",
        "sec_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "tbl_hdr_bg": "#0f172a" if is_dark else "#e2e8f0",
        "tbl_hdr_fg": "#cbd5e1" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_strong": "#475569" if is_dark else "#cbd5e1",
        "txt_main": "#f8fafc" if is_dark else "#0f172a",
        "txt_body": "#cbd5e1" if is_dark else "#334155",
        "txt_sub": "#94a3b8" if is_dark else "#475569",
        "c_blue": "#38bdf8" if is_dark else "#1d4ed8",
        "c_red": "#fb7185" if is_dark else "#e11d48",
        "c_green": "#34d399" if is_dark else "#047857",
        "c_gold": "#fbbf24" if is_dark else "#d97706",
    }

    ov_bms_cnt = int(rpt.get("ov_total_bms", 10))

    tags_html = "".join(
        f"<span style='display: inline-block; background-color: #1e293b; border: 1px solid #475569; color: #38bdf8; font-size: 12px; font-weight: 800; padding: 4px 9px; border-radius: 5px; margin-right: 6px; margin-top: 6px;'>{t}</span>"
        for t in rpt["tags"][:5]
    )

    recent_cells = ""
    for res_ch in rpt["recent5_list"]:
        bg = "#2563eb" if res_ch == "승" else ("#10b981" if res_ch == "무" else "#e11d48")
        recent_cells += f"<span style='display: inline-block; background-color: {bg}; color: #ffffff; font-size: 12px; font-weight: 800; padding: 4px 8px; border-radius: 5px; margin-left: 3px;'>{res_ch}</span>"

    logo_src = "" if cafe_mode else rpt.get("logo_src", "")
    is_transparent = rpt.get("logo_transparent", True)
    if logo_src:
        title_colspan = 27
        if is_transparent:
            logo_cell_html = f"""
            <td colspan="5" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 0 18px 18px; vertical-align: middle; text-align: center;">
                <img src="{logo_src}" alt="{rpt['team']}" width="58" height="58" style="width: 58px; height: 58px; object-fit: contain; vertical-align: middle; border: 0;" />
            </td>
            """
        else:
            logo_cell_html = f"""
            <td colspan="5" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 0 18px 18px; vertical-align: middle; text-align: center;">
                <div style="width: 58px; height: 58px; background-color: #ffffff; border-radius: 12px; text-align: center; line-height: 58px; padding: 4px; box-sizing: border-box; margin: 0 auto;">
                    <img src="{logo_src}" alt="{rpt['team']}" width="50" height="50" style="width: 50px; height: 50px; object-fit: contain; vertical-align: middle; border: 0;" />
                </div>
            </td>
            """
    else:
        title_colspan = 32
        logo_cell_html = ""

    top_scores_str = " / ".join([f"{sc} ({cnt}회)" for sc, cnt in rpt["top_scores"]]) if rpt["top_scores"] else "-"
    top_htft_str = " / ".join([f"{sc} ({pct}%)" for sc, pct in rpt["top_htft"]]) if rpt["top_htft"] else "-"

    xg_fg = p["c_blue"] if rpt["xg_diff"] >= 0.1 else (p["c_red"] if rpt["xg_diff"] <= -0.1 else p["txt_body"])
    xga_fg = p["c_green"] if rpt["xga_diff"] <= -0.1 else (p["c_red"] if rpt["xga_diff"] >= 0.1 else p["txt_body"])
    roi_fg = p["c_green"] if rpt["roi_pct"] >= 0 else p["c_red"]
    draw_roi_fg = p["c_green"] if rpt["draw_roi_pct"] >= 0 else p["c_red"]
    xpts_fg = p["c_red"] if rpt["pts_diff"] >= 2.0 else (p["c_blue"] if rpt["pts_diff"] <= -2.0 else p["txt_body"])

    hc_lines_html = ""
    for h_item in rpt["hc_stats"]:
        hc_lines_html += (
            f"<b style='color: {p['txt_main']};'>• 핸디캡 ({h_item['label']}):</b> "
            f"승 <b style='color: {p['c_blue']};'>{h_item['w_pct']}%</b> · "
            f"무 {h_item['d_pct']}% · 패 {h_item['l_pct']}%<br>"
        )

    tac_html = " / ".join([f"<b style='color: {p['txt_main']};'>{t['tac']}</b> {t['cnt']}회(승률 {t['win_pct']}%)" for t in rpt["top_tactics"]]) if rpt["top_tactics"] else "-"

    log_rows_html = ""
    for idx_l, m in enumerate(rpt["recent5_detail"]):
        bg_l = p["row_bg1"] if idx_l % 2 == 0 else p["row_bg2"]
        ha_badge = "홈" if m["is_home"] else "원정"
        res_fg_l = p["c_blue"] if m["res"] == "승" else (p["c_green"] if m["res"] == "무" else p["c_red"])
        odd_txt = f"{m['team_bm_odd']:.2f}" if m["team_bm_odd"] >= 1.01 else "-"
        log_rows_html += f"""
        <tr>
            <td colspan="7" bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 9px 6px; font-size: 13px; color: {p['txt_sub']}; text-align: center; border-bottom: 1px solid {p['bd']};">{m['date']}</td>
            <td colspan="5" bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 9px 6px; font-size: 13px; color: {p['txt_main']}; font-weight: 700; text-align: center; border-bottom: 1px solid {p['bd']};">{ha_badge}</td>
            <td colspan="11" bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 9px 10px; font-size: 13px; color: {p['txt_main']}; font-weight: 700; text-align: left; border-bottom: 1px solid {p['bd']};">{m['opp']}</td>
            <td colspan="7" bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 9px 6px; font-size: 14px; color: {res_fg_l}; font-weight: 800; text-align: center; border-bottom: 1px solid {p['bd']};">{int(m['gf'])}:{int(m['ga'])} ({m['res']})</td>
            <td colspan="6" bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 9px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{m['xg']:.2f} / {m['xga']:.2f}</td>
            <td colspan="6" bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 9px 6px; font-size: 13px; color: {p['txt_main']}; font-weight: 700; text-align: center; border-bottom: 1px solid {p['bd']};">{odd_txt}</td>
        </tr>
        """

    chart_uri = rpt.get("chart_uri", "")
    compare_note = f" (🔵 {rpt['team']} vs 🔴 {rpt['compare_team']})" if rpt.get("compare_team") else f" (🔵 {rpt['team']} vs ⚪ 리그 평균 50점)"
    radar_vals_txt = f"ATK(공격) {rpt['radar_scores'][0]} · DEF(수비) {rpt['radar_scores'][1]} · CTL(주도) {rpt['radar_scores'][2]} · FIN(결정) {rpt['radar_scores'][3]} · MNT(멘탈) {rpt['radar_scores'][4]} · VAL(가치) {rpt['radar_scores'][5]}"
    summary_html = "<br>".join(_build_3line_summary(rpt))

    if cafe_mode:
        axis_meta = [
            ("ATK · 공격력", 0), ("DEF · 수비력", 1), ("CTL · 주도권", 2),
            ("FIN · 결정력", 3), ("MNT · 멘탈/집중", 4), ("VAL · 배당가치", 5),
        ]
        empty_c = "#334155" if is_dark else "#cbd5e1"
        cmp_scores = rpt.get("compare_radar_scores")
        cmp_name = rpt.get("compare_team") or ""
        gauge_trs = ""
        for g_i, (a_lbl, a_idx) in enumerate(axis_meta):
            sc_v = float(rpt["radar_scores"][a_idx])
            filled = max(1, min(20, int(round(sc_v / 5.0))))
            empty = 20 - filled
            bar_c = p["c_blue"] if sc_v >= 70 else (p["c_green"] if sc_v >= 55 else (p["c_gold"] if sc_v >= 45 else p["c_red"]))
            bar_html = f"<span style='color:{bar_c}; letter-spacing:1px;'>{'█' * filled}</span><span style='color:{empty_c}; letter-spacing:1px;'>{'░' * empty}</span>"
            cmp_txt = f" <span style='font-size:11px; color:{p['txt_sub']};'>(vs {cmp_name} {cmp_scores[a_idx]})</span>" if cmp_scores else ""
            bg_g = p["row_bg1"] if g_i % 2 == 0 else p["row_bg2"]
            gauge_trs += f"""
            <tr>
                <td colspan="10" bgcolor="{bg_g}" style="background-color: {bg_g}; padding: 7px 10px; font-size: 12.5px; font-weight: 800; color: {p['txt_main']}; text-align: left; border-bottom: 1px solid {p['bd']}; white-space: nowrap;">{a_lbl}</td>
                <td colspan="20" bgcolor="{bg_g}" style="background-color: {bg_g}; padding: 7px 6px; font-size: 13px; text-align: left; border-bottom: 1px solid {p['bd']}; white-space: nowrap;">{bar_html}</td>
                <td colspan="12" bgcolor="{bg_g}" style="background-color: {bg_g}; padding: 7px 10px; font-size: 12.5px; font-weight: 800; color: {bar_c}; text-align: right; border-bottom: 1px solid {p['bd']}; white-space: nowrap;">{sc_v:.1f}점{cmp_txt}</td>
            </tr>
            """

        xgd_vals = rpt.get("recent10_xgd", [0.0])
        res_list = rpt.get("recent10_res", ["무"])
        avg_r10_xgd = round(float(np.mean(xgd_vals)), 2) if xgd_vals else 0.0
        trend_txt = "🔥 상승세 (경기력 우위)" if avg_r10_xgd >= 0.35 else ("📉 하락세 (경기력 열세)" if avg_r10_xgd <= -0.35 else "⚖️ 보합세 (균형 흐름)")
        trend_c = p["c_green"] if avg_r10_xgd >= 0.35 else (p["c_red"] if avg_r10_xgd <= -0.35 else p["c_gold"])

        n_m = max(1, len(xgd_vals))
        base_cs, rem_cs = divmod(42, n_m)
        mom_tds = ""
        for m_i, (xv, rc) in enumerate(zip(xgd_vals, res_list), 1):
            cs = base_cs + (1 if m_i <= rem_cs else 0)
            b_bg = "#2563eb" if rc == "승" else ("#d97706" if rc == "무" else "#e11d48")
            xv_c = p["c_green"] if xv >= 0 else p["c_red"]
            bd_r = f"border-right: 1px solid {p['bd']};" if m_i < n_m else ""
            mom_tds += f"""
            <td colspan="{cs}" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 8px 2px; text-align: center; border-bottom: 1px solid {p['bd_strong']}; {bd_r}">
                <div style="font-size: 10.5px; color: {p['txt_sub']}; font-weight: 700;">M{m_i}</div>
                <div style="margin: 3px 0;"><span style="background-color: {b_bg}; color: #ffffff; font-size: 11px; font-weight: 800; padding: 2px 5px; border-radius: 4px;">{rc}</span></div>
                <div style="font-size: 11.5px; font-weight: 800; color: {xv_c};">{xv:+.1f}</div>
            </td>
            """

        visual_section_html = f"""
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                📊 6각형 전력 게이지 &amp; 최근 {len(xgd_vals)}경기 모멘텀 (xGD 흐름){compare_note}
            </th>
        </tr>
        {gauge_trs}
        <tr>
            <td colspan="42" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 8px 14px; font-size: 12.5px; font-weight: 800; color: {p['txt_main']}; text-align: left; border-bottom: 1px solid {p['bd']};">
                🌊 최근 {len(xgd_vals)}경기 xGD 모멘텀 배지 &nbsp;|&nbsp; 평균 xGD <span style="color:{trend_c};">{avg_r10_xgd:+.2f}</span> · <span style="color:{trend_c};">{trend_txt}</span>
            </td>
        </tr>
        <tr>
            {mom_tds}
        </tr>
        """
    else:
        visual_section_html = f"""
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                ⬡ 6각형 전력 레이더 &amp; 최근 경기력 모멘텀 (xGD 웨이브){compare_note}
            </th>
        </tr>
        <tr>
            <td colspan="42" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 14px 12px 10px 12px; text-align: center;">
                <img src="{chart_uri}" alt="Scouting Radar and Momentum Wave" style="width: 100%; max-width: 780px; height: auto; border-radius: 8px; border: 1px solid {p['bd']};" />
            </td>
        </tr>
        <tr>
            <td colspan="42" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 10px 16px; font-size: 12.5px; color: {p['txt_body']}; line-height: 1.75; border-top: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                <b style="color: {p['txt_main']};">📌 좌측 6각형 세부 점수:</b> {radar_vals_txt}<br>
                <b style="color: {p['txt_main']};">🌊 우측 xGD 모멘텀 웨이브 보는 법:</b>
                최근 10경기의 기대득실차(xG-xGA) 흐름입니다.
                <b style="color: {p['c_green']};">0선 위(민트)</b>는 경기 우위, <b style="color: {p['c_red']};">0선 아래(레드)</b>는 열세이며, 꼭짓점 색상은 실제 승(파랑)·무(노랑)·패(빨강)입니다.
            </td>
        </tr>
        """

    h2h_row_html = ""
    if rpt.get("h2h_summary"):
        h2h_row_html = f"""
        <tr>
            <td colspan="42" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 9px 16px; font-size: 13px; color: {p['c_gold']}; font-weight: 700; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                ⚔️ 맞대결(H2H) 미니 요약: <span style="color: {p['txt_main']};">{rpt['h2h_summary']}</span>
            </td>
        </tr>
        """

    html = f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            {logo_cell_html}
            <td colspan="{title_colspan}" bgcolor="#0f172a" style="background-color: #0f172a; padding: 20px 18px; vertical-align: middle; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; letter-spacing: 0.6px; margin-bottom: 5px;">
                    📋 TEAM COMPREHENSIVE SCOUTING REPORT ({rpt['season']} · {rpt['league']})
                </div>
                <div style="font-size: 25px; font-weight: 800; color: #ffffff; line-height: 1.3;">
                    {rpt['team']} 종합 전력 분석 리포트
                    <span style="display: inline-block; background-color: {rpt['grade_color']}; color: #0f172a; font-size: 14px; font-weight: 900; padding: 2px 9px; border-radius: 6px; vertical-align: middle; margin-left: 6px;">{rpt['grade']}등급</span>
                </div>
                <div style="font-size: 13px; font-weight: 600; color: #cbd5e1; margin-top: 5px;">
                    총 {rpt['total_n']}경기 · {rpt['streak_text']} · {rpt['ha_gap_label']} · {rpt.get('stability_label', '-')} · 종합 지수 {rpt['radar_avg']}점
                </div>
                <div style="margin-top: 4px;">{tags_html}</div>
            </td>
            <td colspan="10" bgcolor="#0f172a" style="background-color: #0f172a; padding: 20px 18px 20px 8px; text-align: right; vertical-align: middle; white-space: nowrap;">
                <div style="font-size: 12px; color: #94a3b8; font-weight: 700; margin-bottom: 6px;">최근 5경기 흐름</div>
                <div>{recent_cells}</div>
            </td>
        </tr>
        <tr>
            <td colspan="14" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 14px 10px; text-align: center; border-right: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                <div style="font-size: 12px; color: {p['txt_sub']}; font-weight: 700; margin-bottom: 4px;">📊 시즌 성적 &amp; 기대승점(xPts)</div>
                <div style="font-size: 17px; font-weight: 800; color: {p['txt_main']};">
                    {rpt['w']}승 {rpt['d']}무 {rpt['l']}패 <span style="color: {p['c_blue']};">({rpt['win_pct']}%)</span>
                </div>
                <div style="font-size: 12px; color: {p['txt_sub']}; font-weight: 700; margin-top: 4px;">
                    승점 {rpt['pts']}점 vs xPts {rpt['xpts']}점 (<span style="color: {xpts_fg};">{rpt['pts_diff']:+.1f}</span>)
                </div>
            </td>
            <td colspan="14" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 14px 10px; text-align: center; border-right: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                <div style="font-size: 12px; color: {p['txt_sub']}; font-weight: 700; margin-bottom: 4px;">⚽ 평균 득점 / 실점</div>
                <div style="font-size: 17px; font-weight: 800; color: {p['txt_main']};">
                    <span style="color: {p['c_blue']};">{rpt['avg_gf']}골</span> / <span style="color: {p['c_red']};">{rpt['avg_ga']}실점</span>
                </div>
                <div style="font-size: 12px; color: {p['txt_sub']}; font-weight: 600; margin-top: 4px;">
                    2득점↑ {rpt['gf2_pct']}% · 2실점↑ {rpt['ga2_pct']}% · CS {rpt['cs_pct']}%
                </div>
            </td>
            <td colspan="14" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 14px 10px; text-align: center; border-bottom: 1px solid {p['bd_strong']};">
                <div style="font-size: 12px; color: {p['txt_sub']}; font-weight: 700; margin-bottom: 4px;">💰 배당 수익률 (배트맨 {rpt['bm_matched_n']}건)</div>
                <div style="font-size: 17px; font-weight: 800; color: {roi_fg};">
                    승 ROI {rpt['roi_pct']:+.1f}%
                </div>
                <div style="font-size: 12px; color: {p['txt_sub']}; font-weight: 600; margin-top: 4px;">
                    정배 승률 {rpt['fav_win_pct']}% · 역배 승점 {rpt['dog_pts_pct']}%
                </div>
            </td>
        </tr>
        <tr>
            <td colspan="42" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 12px 18px; font-size: 13.5px; color: {p['txt_body']}; line-height: 1.85; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                <div style="font-size: 12.5px; font-weight: 800; color: {p['c_gold']}; margin-bottom: 4px;">✍️ 스카우팅 3줄 핵심 총평</div>
                {summary_html}
            </td>
        </tr>
        {visual_section_html}
        {h2h_row_html}
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                🏠 홈 vs 원정 정밀 비교표 (설정 언오버 {rpt['sel_ou']} 기준)
            </th>
        </tr>
        <tr>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">구분</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">전적 (승률)</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">평균 득/실</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">xG / xGA</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">점유율</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['sel_ou']} 오버</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">경기당 승점</th>
        </tr>
        <tr>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; font-weight: 800; color: {p['c_blue']}; text-align: center; border-bottom: 1px solid {p['bd']};">🏠 홈 ({rpt['h_n']}전)</td>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; font-weight: 700; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['hw']}승{rpt['hd']}무{rpt['hl']}패 ({rpt['h_win_pct']}%)</td>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['h_gf']} / {rpt['h_ga']}</td>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['h_xg']} / {rpt['h_xga']}</td>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['h_poss']}%</td>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; color: {p['c_red']}; font-weight: 700; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['h_ov_pct']}%</td>
            <td colspan="6" bgcolor="{p['row_bg1']}" style="padding: 10px 6px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{rpt['h_ppg']}점</td>
        </tr>
        <tr>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; font-weight: 800; color: {p['c_red']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">🚗 원정 ({rpt['a_n']}전)</td>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; font-weight: 700; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">{rpt['aw']}승{rpt['ad']}무{rpt['al']}패 ({rpt['a_win_pct']}%)</td>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">{rpt['a_gf']} / {rpt['a_ga']}</td>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">{rpt['a_xg']} / {rpt['a_xga']}</td>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">{rpt['a_poss']}%</td>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; color: {p['c_red']}; font-weight: 700; text-align: center; border-bottom: 1px solid {p['bd_strong']};">{rpt['a_ov_pct']}%</td>
            <td colspan="6" bgcolor="{p['row_bg2']}" style="padding: 10px 6px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">{rpt['a_ppg']}점</td>
        </tr>
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                ⚔️ 공격·수비·키퍼 퀄리티 &amp; 전·후반 패턴 · 멘탈 지표
            </th>
        </tr>
        <tr>
            <td colspan="21" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 14px 16px; border-bottom: 1px solid {p['bd']}; border-right: 1px solid {p['bd']}; font-size: 14px; color: {p['txt_body']}; line-height: 1.85; vertical-align: top; text-align: left;">
                <b style="color: {p['txt_main']};">• xG 결정력:</b> xG {rpt['avg_xg']} vs 득점 {rpt['avg_gf']} (<b style="color: {xg_fg};">{rpt['xg_diff']:+.2f}</b>)<br>
                <b style="color: {p['txt_main']};">• xGA 수비력:</b> xGA {rpt['avg_xga']} vs 실점 {rpt['avg_ga']} (<b style="color: {xga_fg};">{rpt['xga_diff']:+.2f}</b>)<br>
                <b style="color: {p['txt_main']};">• 압도 지표:</b> xGD <b style="color: {p['txt_main']};">{rpt['xgd']:+.2f}</b> · 유효슈팅 마진 <b style="color: {p['txt_main']};">{rpt['sot_margin']:+.1f}회</b><br>
                <b style="color: {p['txt_main']};">• 리그 대비 편차:</b> <b style="color: {p['c_gold']};">{rpt.get('rel_league_note', '-')}</b><br>
                <b style="color: {p['txt_main']};">• 공격 슈팅:</b> 슈팅당 xG <b style="color: {p['txt_main']};">{rpt['xg_per_shot']}</b> · 정확도 <b style="color: {p['txt_main']};">{rpt['shot_acc_pct']}%</b> · 전환율 <b style="color: {p['txt_main']};">{rpt['sot_conv_pct']}%</b><br>
                <b style="color: {p['txt_main']};">• 수비/키퍼:</b> 허용 xGA/슛 <b style="color: {p['txt_main']};">{rpt['xga_per_shot']}</b> · 선방률 <b style="color: {p['c_green']};">{rpt['gk_save_pct']}%</b><br>
                <b style="color: {p['txt_main']};">• 소속 리그 순위:</b> 득점 <b style="color: {p['txt_main']};">{rpt['rank_gf']}</b> · 최소실점 <b style="color: {p['txt_main']};">{rpt['rank_ga']}</b> · xG <b style="color: {p['txt_main']};">{rpt['rank_xg']}</b>
            </td>
            <td colspan="21" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 14px 16px; border-bottom: 1px solid {p['bd']}; font-size: 14px; color: {p['txt_body']}; line-height: 1.85; vertical-align: top; text-align: left;">
                <b style="color: {p['txt_main']};">• 경기력 변동성:</b> <b style="color: {p['c_blue']};">{rpt.get('stability_label', '-')}</b> (변동지수 {rpt.get('stability_vol', 0.0)})<br>
                <b style="color: {p['txt_main']};">• 전반 흐름:</b> 전반 득점률 <b style="color: {p['txt_main']};">{rpt['fh_score_pct']}%</b> · 전반 무실점 <b style="color: {p['txt_main']};">{rpt['fh_cs_pct']}%</b><br>
                <b style="color: {p['txt_main']};">• 후반 집중력:</b> 후반 득실마진 <b style="color: {p['txt_main']};">{rpt['sh_gd_avg']:+.2f}골</b> · 후반 실점비중 <b style="color: {p['txt_main']};">{rpt['sh_ga_share']}%</b><br>
                <b style="color: {p['txt_main']};">• 전반 리드 굳히기:</b> 승률 <b style="color: {p['c_blue']};">{rpt['ht_lead_win_pct']}%</b> ({rpt['ht_lead_str']})<br>
                <b style="color: {p['txt_main']};">• 전반 무승부 시:</b> 승 {rpt['ht_draw_w']}% · 무 {rpt['ht_draw_d']}% · 패 {rpt['ht_draw_l']}% ({rpt['ht_draw_n']}전)<br>
                <b style="color: {p['txt_main']};">• 전반 열세 반격:</b> 승점 획득 <b style="color: {p['c_green']};">{rpt['ht_trail_pts_pct']}%</b> ({rpt['ht_trail_str']})<br>
                <b style="color: {p['txt_main']};">• 기세/멘탈:</b> 승 직후 <b style="color: {p['txt_main']};">{rpt['after_win_pct']}</b> · 패 직후 반등 <b style="color: {p['txt_main']};">{rpt['bounce_win_pct']}</b> (무패 {rpt['bounce_unb_pct']})<br>
                <b style="color: {p['txt_main']};">• 시나리오 TOP3:</b> {top_htft_str}
            </td>
        </tr>
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                🎯 배당·득점 성향 · 핸디캡/언오버 분포 · 상대전력별 통계
            </th>
        </tr>
        <tr>
            <td colspan="21" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 14px 16px; border-bottom: 1px solid {p['bd']}; border-right: 1px solid {p['bd']}; font-size: 14px; color: {p['txt_body']}; line-height: 1.85; vertical-align: top; text-align: left;">
                <b style="color: {p['txt_main']};">• 설정 {rpt['sel_ou']} 언오버:</b> 오버 <b style="color: {p['c_red']};">{rpt['sel_ov_pct']}%</b> / 언더 <b style="color: {p['c_blue']};">{rpt['sel_un_pct']}%</b><br>
                <b style="color: {p['txt_main']};">• 기준점별 오버:</b> 1.5↑ <b style="color: {p['txt_main']};">{rpt['ov15_pct']}%</b> · 2.5↑ <b style="color: {p['txt_main']};">{rpt['ov25_pct']}%</b> · 3.5↑ <b style="color: {p['txt_main']};">{rpt['ov35_pct']}%</b><br>
                <b style="color: {p['txt_main']};">• 양팀득점(BTTS):</b> <b style="color: {p['txt_main']};">{rpt['btts_pct']}%</b> · 최다 스코어: {top_scores_str}<br>
                <b style="color: {p['txt_main']};">• 무승부 지수:</b> 무 {rpt['draw_pct']}% (0:0·1:1 {rpt['low_draw_cnt']}회) · 무 ROI <b style="color: {draw_roi_fg};">{rpt['draw_roi_pct']:+.1f}%</b><br>
                {hc_lines_html}
            </td>
            <td colspan="21" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 14px 16px; border-bottom: 1px solid {p['bd']}; font-size: 14px; color: {p['txt_body']}; line-height: 1.85; vertical-align: top; text-align: left;">
                <b style="color: {p['txt_main']};">• 약팀 상대 (≤1.7):</b> 승률 <b style="color: {p['txt_main']};">{rpt['vs_weak_pct']}</b> ({rpt['vs_weak_rec']})<br>
                <b style="color: {p['txt_main']};">• 호각세 (1.7~2.8):</b> 승률 <b style="color: {p['txt_main']};">{rpt['vs_mid_pct']}</b> ({rpt['vs_mid_rec']})<br>
                <b style="color: {p['txt_main']};">• 강팀 상대 (&gt;2.8):</b> 승률 <b style="color: {p['txt_main']};">{rpt['vs_strong_pct']}</b> ({rpt['vs_strong_rec']})<br>
                <b style="color: {p['txt_main']};">• 정배 심화:</b> 정배 시 -1.0 마핸 <b style="color: {p['txt_main']};">{rpt['fav_m1_pct']}</b> · 초정배(≤1.5) 미적중 <b style="color: {p['c_red']};">{rpt['trap_pct']}</b><br>
                <b style="color: {p['txt_main']};">• 배트맨 경계 vs 가치:</b> 경계 <b style="color: {p['c_blue']};">{rpt['bm_tight_pct']}</b> · 가치 <b style="color: {p['c_green']};">{rpt['bm_value_pct']}</b><br>
                <b style="color: {p['txt_main']};">• 해외 {ov_bms_cnt}개사 일치도:</b> 의견일치 <b style="color: {p['txt_main']};">{rpt['ov_cons_pct']}</b> · 의견분분 <b style="color: {p['txt_main']};">{rpt['ov_div_pct']}</b>
            </td>
        </tr>
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                ♟️ 주력 전술 · 경기 스타일 · 점유율/득점대/수비 상성
            </th>
        </tr>
        <tr>
            <td colspan="42" bgcolor="{p['row_bg1']}" style="background-color: {p['row_bg1']}; padding: 14px 16px; border-bottom: 1px solid {p['bd_strong']}; font-size: 14px; color: {p['txt_body']}; line-height: 1.85; text-align: left;">
                <b style="color: {p['txt_main']};">• 주력 포메이션:</b> {tac_html} &nbsp;(전술 유연성: 총 <b style="color: {p['txt_main']};">{rpt['tac_cnt']}종</b> · 주력 비중 <b style="color: {p['txt_main']};">{rpt['main_tac_pct']}%</b>)<br>
                <b style="color: {p['txt_main']};">• 경기 스타일:</b> 평균 점유율 <b style="color: {p['txt_main']};">{rpt['avg_poss']}%</b> · 패스 <b style="color: {p['txt_main']};">{rpt['avg_pass']}%</b> · 경고 <b style="color: {p['txt_main']};">{rpt['avg_yc']}장</b>(퇴장 {rpt['tot_rc']}회) · 상대 경고 유도 <b style="color: {p['txt_main']};">{rpt['opp_avg_yc']}장</b><br>
                <b style="color: {p['txt_main']};">• 점유율별 승률:</b> 지공형(55%↑) <b style="color: {p['txt_main']};">{rpt['pos_high_str']}</b> &nbsp;|&nbsp; 역습형(45%↓) <b style="color: {p['txt_main']};">{rpt['pos_low_str']}</b><br>
                <b style="color: {p['txt_main']};">• 경기 양상별:</b> 화력전(3골↑) 승률 <b style="color: {p['txt_main']};">{rpt['high_g_win']}</b> &nbsp;|&nbsp; 진흙탕(2골↓) 승률 <b style="color: {p['txt_main']};">{rpt['low_g_win']}</b> &nbsp;|&nbsp; 1골차↓ 접전 <b style="color: {p['txt_main']};">{rpt['tight_g_pct']}%</b> · 4골↑ 난타전 <b style="color: {p['txt_main']};">{rpt['wild_g_pct']}%</b><br>
                <b style="color: {p['txt_main']};">• 상대 수비 상성:</b> vs 3백 <b style="color: {p['txt_main']};">{rpt['vs_3b_str']}</b> &nbsp;|&nbsp; vs 4백 <b style="color: {p['txt_main']};">{rpt['vs_4b_str']}</b> &nbsp;|&nbsp; 최근 5경기 폼: 득점 {rpt['r5_gf']} ({rpt['r5_gf_diff']:+.2f}) · xG {rpt['r5_xg']} ({rpt['r5_xg_diff']:+.2f})
            </td>
        </tr>
        <tr>
            <th colspan="42" bgcolor="{p['sec_hdr_bg']}" style="background-color: {p['sec_hdr_bg']}; padding: 10px 16px; font-size: 14px; color: {p['sec_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                📅 최근 5경기 상세 매치 로그
            </th>
        </tr>
        <tr>
            <th colspan="7" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">날짜</th>
            <th colspan="5" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">장소</th>
            <th colspan="11" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 10px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: left; border-bottom: 1px solid {p['bd']};">상대팀</th>
            <th colspan="7" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">스코어</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">xG / xGA</th>
            <th colspan="6" bgcolor="{p['tbl_hdr_bg']}" style="padding: 8px 6px; font-size: 13px; color: {p['tbl_hdr_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">배트맨 승배당</th>
        </tr>
        {log_rows_html}
        <tr>
            <th colspan="42" bgcolor="#0f172a" style="background-color: #0f172a; padding: 10px 16px; font-size: 14px; color: #fbbf24; text-align: left; border-top: 1px solid {p['bd_strong']};">
                📖 핵심 용어·지표 및 등급 산출 기준
            </th>
        </tr>
        <tr>
            <td colspan="42" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 14px 18px; font-size: 13px; color: {p['txt_body']}; line-height: 1.85; border-top: 1px solid {p['bd']}; text-align: left;">
                <b style="color: {p['txt_main']};">① 등급·점수 산출 방식:</b> {GRADE_FORMULA_DESC}<br>
                <b style="color: {p['txt_main']};">② xG(기대득점) · xGA(기대실점) · xGD(기대득실차):</b> 슈팅 위치와 찬스 난이도를 바탕으로 산출한 경기력 지표입니다.<br>
                <b style="color: {p['txt_main']};">③ xPts(기대승점) &amp; ROI:</b> 경기 내용(xG/xGA) 기준 기대 승점과 동일 금액 기준 누적 수익률(%) 통계입니다.
            </td>
        </tr>
        {_disclaimer_tr(42, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """
    return html


CATEGORY_RANK_OPTIONS = [
    "🏆 종합 파워 랭킹",
    "💣 정배(≤1.7) 지뢰 팀",
    "👹 역배(≥2.8) 도깨비 팀",
    "📈 최근 5경기 폼 급상승 팀",
    "📉 최근 5경기 폼 급락 팀",
    "💪 마핸(-1.0) 대승 머신",
    "🛡️ 플핸(+1.0) 철벽 방어 팀",
    "🏠 극단적 안방 여포 팀",
    "🚗 원정 깡패 팀",
]


def _get_category_ranking_bundle(df_rank, cat_key, top_n, season, league):
    """9개 분야별 TOP N 데이터프레임 + 제목/부제 + 컬럼 정의 + 객관적 지표 설명서 반환"""
    meta = f"{season} · {league}"

    if cat_key == "🏆 종합 파워 랭킹":
        sub = df_rank.sort_values(by=["종합점수", "xGD"], ascending=False).head(top_n).copy()
        cols = [
            ("변동", "변동", "center", "delta"),
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("종합점수", "종합점수", "center", "blue"),
            ("전적", "전적 (승률)", "center", "rec_win"),
            ("최근5경기", "최근 5전", "center", "bold"),
            ("xGD", "xGD", "center", "sign_blue"),
            ("ROI", "승 ROI", "center", "sign_green"),
        ]
        title = f"종합 파워 랭킹 TOP {len(sub)}"
        subtitle = f"{meta} · 6각형 종합 지수 기준 · 직전 라운드 대비 순위 변동(▲/▼) 반영"
        guides = [
            f"① <b>종합점수 &amp; 등급 산출 기준:</b> {GRADE_FORMULA_DESC}",
            "② <b>xGD(기대득실차):</b> 경기당 기대득점(xG)에서 기대실점(xGA)을 뺀 값으로, (+)가 클수록 경기 내용상 우위를 점한 팀입니다.",
            "③ <b>승 ROI(누적 수익률):</b> 매 경기 해당 팀 승리에 동일 금액을 대입했을 때의 통계적 수익률입니다."
        ]

    elif cat_key == "💣 정배(≤1.7) 지뢰 팀":
        sub = df_rank[df_rank["_fav_mine_pct"] >= 0].sort_values(by=["_fav_mine_pct", "_fav_n"], ascending=False).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("_fav_n", "정배 경기", "center", "cnt_g"),
            ("_fav_mine_pct", "미적중률", "center", "pct_red"),
            ("전적", "시즌 전적", "center", "text"),
            ("최근5경기", "최근 5전", "center", "bold"),
            ("ROI", "승 ROI", "center", "sign_green"),
        ]
        title = f"정배(≤1.7) 미적중 빈도 TOP {len(sub)}"
        subtitle = f"{meta} · 배트맨 1.70 이하 정배 경기에서 무승부·패배가 발생한 비율 순 (최소 5경기 이상 표본)"
        guides = [
            "① <b>정배(≤1.7) 기준:</b> 배트맨 승리 배당 1.70 이하로 시장에서 우세 평가를 받았던 경기만 집계했습니다. (신뢰도를 위해 5경기 이상 표본만 포함)",
            "② <b>미적중률:</b> 해당 정배 구간에서 실제 승리를 거두지 못한(무승부·패배) 비율입니다.",
            "③ <b>지표 해석:</b> 미적중률이 높고 승 ROI가 마이너스(-)인 구간은 시장 기대치 대비 실제 승률이 낮게 형성되는 패턴이 관측됩니다."
        ]

    elif cat_key == "👹 역배(≥2.8) 도깨비 팀":
        sub = df_rank[df_rank["_dog_pts_pct"] >= 0].sort_values(by=["_dog_pts_pct", "_dog_n"], ascending=False).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("_dog_n", "역배 경기", "center", "cnt_g"),
            ("_dog_pts_pct", "승점획득률", "center", "pct_green"),
            ("전적", "시즌 전적", "center", "text"),
            ("최근5경기", "최근 5전", "center", "bold"),
            ("ROI", "승 ROI", "center", "sign_green"),
        ]
        title = f"역배(≥2.8) 승점 획득률 TOP {len(sub)}"
        subtitle = f"{meta} · 배트맨 2.80 이상 역배 상황에서 승점(승/무)을 기록한 비율 순 (최소 5경기 이상 표본)"
        guides = [
            "① <b>역배(≥2.8) 기준:</b> 배트맨 승리 배당 2.80 이상으로 약체 평가를 받았던 경기만 집계했습니다. (5경기 이상 표본 한정)",
            "② <b>승점획득률:</b> 열세 평가를 딛고 실제 승리 또는 무승부를 기록한 비율입니다.",
            "③ <b>지표 해석:</b> 상위권 팀들은 강팀 상대 원정·언더독 매치업에서도 실점을 억제하며 이변을 만드는 빈도가 평균 대비 높게 나타납니다."
        ]

    elif cat_key == "📈 최근 5경기 폼 급상승 팀":
        sub = df_rank.sort_values(by=["_form_xgd_delta", "_r5_xgd"], ascending=False).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("xGD", "시즌 xGD", "center", "sign_blue"),
            ("_r5_xgd", "최근 5전 xGD", "center", "sign_blue"),
            ("_form_xgd_delta", "상승폭", "center", "sign_green_plain"),
            ("최근5경기", "최근 5전", "center", "bold"),
            ("ROI", "승 ROI", "center", "sign_green"),
        ]
        title = f"최근 5경기 폼 급상승 팀 TOP {len(sub)}"
        subtitle = f"{meta} · 시즌 평균 xGD 대비 최근 5경기 경기력(xGD) 상승폭 순"
        guides = [
            "① <b>시즌 xGD vs 최근 5전 xGD:</b> 시즌 전체 평균 경기력과 최근 5경기 경기력을 비교한 수치입니다.",
            "② <b>상승폭(+):</b> 최근 5경기 동안 찬스 창출이 늘고 실점 위기가 줄어 경기력이 뚜렷하게 개선된 구간입니다.",
            "③ <b>지표 해석:</b> 순위표 반영 전 단계에서 경기력 반등이 먼저 포착되는 흐름을 확인할 수 있습니다."
        ]

    elif cat_key == "📉 최근 5경기 폼 급락 팀":
        sub = df_rank.sort_values(by=["_form_xgd_delta", "_r5_xgd"], ascending=True).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("xGD", "시즌 xGD", "center", "sign_blue"),
            ("_r5_xgd", "최근 5전 xGD", "center", "sign_blue"),
            ("_form_xgd_delta", "하락폭", "center", "sign_red_plain"),
            ("최근5경기", "최근 5전", "center", "bold"),
            ("ROI", "승 ROI", "center", "sign_green"),
        ]
        title = f"최근 5경기 폼 급락 팀 TOP {len(sub)}"
        subtitle = f"{meta} · 시즌 평균 xGD 대비 최근 5경기 경기력(xGD) 하락폭 순"
        guides = [
            "① <b>하락폭(-):</b> 시즌 평균 대비 최근 5경기 공수 지표가 크게 하락한 구간입니다.",
            "② <b>체크 포인트:</b> 주축 결장, 일정 과밀, 전술 대응 노출 등으로 최근 경기력이 저하된 팀들이 주로 상위권에 집계됩니다.",
            "③ <b>지표 해석:</b> 시즌 누적 순위와 최근 5경기 실제 경기력 사이에 괴리가 발생한 팀을 식별하는 참고 지표입니다."
        ]

    elif cat_key == "💪 마핸(-1.0) 대승 머신":
        sub = df_rank.sort_values(by=["_mh_win_pct", "경기"], ascending=False).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("경기", "경기수", "center", "cnt_g"),
            ("_mh_wins", "대승 횟수", "center", "cnt_t"),
            ("_mh_win_pct", "마핸(-1.0) 비율", "center", "pct_blue"),
            ("평균득점", "평균 득점", "center", "goal"),
            ("평균실점", "평균 실점", "center", "text"),
        ]
        title = f"2골 차 이상 완승(마핸 -1.0) 비율 TOP {len(sub)}"
        subtitle = f"{meta} · 상대를 2골 차 이상으로 제압한 경기 비율 순"
        guides = [
            "① <b>마핸(-1.0) 비율:</b> 전체 경기 중 2골 차 이상 승리를 거둔 경기의 비중입니다.",
            "② <b>지표 해석:</b> 다득점 화력과 실점 억제력을 겸비해 점수 차를 벌리는 빈도가 높은 팀들의 통계입니다."
        ]

    elif cat_key == "🛡️ 플핸(+1.0) 철벽 방어 팀":
        sub = df_rank.sort_values(by=["_ph_def_pct", "경기"], ascending=False).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("경기", "경기수", "center", "cnt_g"),
            ("_ph_def", "방어 횟수", "center", "cnt_t"),
            ("_ph_def_pct", "플핸(+1.0) 방어율", "center", "pct_green"),
            ("평균실점", "평균 실점", "center", "text"),
            ("최근5경기", "최근 5전", "center", "bold"),
        ]
        title = f"1골 차 이내 방어(플핸 +1.0) 비율 TOP {len(sub)}"
        subtitle = f"{meta} · 승리·무승부 및 1골 차 이내 석패(2골 차 이상 대패 없음) 비율 순"
        guides = [
            "① <b>플핸(+1.0) 방어율:</b> 승리·무승부 및 1골 차 패배까지 포함해 대패하지 않은 경기 비율입니다.",
            "② <b>지표 해석:</b> 수비 조직력이 안정되어 2골 차 이상 무너지는 빈도가 극히 낮은 팀들의 통계입니다."
        ]

    elif cat_key == "🏠 극단적 안방 여포 팀":
        sub = df_rank[df_rank["_h_ppg"].notna() & df_rank["_a_ppg"].notna()].sort_values(by="_ha_ppg_diff", ascending=False).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("_h_ppg", "홈 PPG", "center", "ppg_blue"),
            ("_a_ppg", "원정 PPG", "center", "ppg_red"),
            ("_ha_ppg_diff", "홈-원정 격차", "center", "sign_green_plain"),
            ("전적", "시즌 전적", "center", "text"),
            ("최근5경기", "최근 5전", "center", "bold"),
        ]
        title = f"홈·원정 격차(안방 강세) TOP {len(sub)}"
        subtitle = f"{meta} · 홈 경기당 승점(PPG)이 원정보다 크게 높은 팀 순 (홈/원정 각 4경기↑)"
        guides = [
            "① <b>PPG(경기당 승점):</b> 승 3점, 무 1점, 패 0점을 경기 수로 나눈 값입니다(최대 3.00점).",
            "② <b>안방 강세 특징:</b> 홈 경기 성적 대비 원정 경기 승점 획득률이 큰 폭으로 떨어지는 패턴을 보입니다.",
            "③ <b>지표 해석:</b> 시즌 전체 승률보다 홈/원정 분리 성적을 구분해 해석할 필요가 큰 팀들입니다."
        ]

    else:  # "🚗 원정 깡패 팀"
        sub = df_rank[df_rank["_h_ppg"].notna() & df_rank["_a_ppg"].notna()].sort_values(by="_ha_ppg_diff", ascending=True).head(top_n).copy()
        cols = [
            ("팀명", "팀명 (리그)", "left", "team_lg"),
            ("등급", "등급", "center", "grade"),
            ("_h_ppg", "홈 PPG", "center", "ppg_plain"),
            ("_a_ppg", "원정 PPG", "center", "ppg_blue"),
            ("_ha_ppg_diff", "홈-원정 격차", "center", "sign_blue"),
            ("전적", "시즌 전적", "center", "text"),
            ("최근5경기", "최근 5전", "center", "bold"),
        ]
        title = f"원정 강세 팀 TOP {len(sub)}"
        subtitle = f"{meta} · 원정 경기당 승점(PPG)이 홈보다 높게 유지되는 팀 순 (홈/원정 각 4경기↑)"
        guides = [
            "① <b>원정 강세 특징:</b> 홈보다 원정 경기에서 승점 획득률(PPG)이 더 높게 나타나는 유형입니다.",
            "② <b>지표 해석:</b> 원정 경기에서 선수비 후역습 효율이 높게 나타나며, 원정 언더독 구간에서도 승점 획득 빈도가 높게 관측됩니다."
        ]

    return sub.reset_index(drop=True), title, subtitle, cols, guides


def _fmt_cat_cell(r, col_key, fmt_type, p):
    """분야별 표 셀 포맷팅 공용 헬퍼 (원정 깡패 홈 PPG 단위·소수점 통일 포함)"""
    v = r.get(col_key, "-")
    if fmt_type == "team_lg":
        return f"<b>{r['팀명']}</b> <span style='font-size: 11px; color: {p['sub']};'>({r['리그']})</span>", p["txt"]
    if fmt_type == "grade":
        return f"<span style='background-color: {r['등급색']}; color: #0f172a; font-weight: 900; padding: 2px 7px; border-radius: 5px; font-size: 12px;'>{v}</span>", p["txt"]
    if fmt_type == "delta":
        s = str(v)
        fg = p["green"] if s.startswith("▲") else (p["red"] if s.startswith("▼") else p["sub"])
        return f"<b>{s}</b>", fg
    if fmt_type == "rec_win":
        return f"{r['전적']} ({r['승률']}%)", p["body"]
    if fmt_type == "blue":
        return f"<b>{v}</b>", p["blue"]
    if fmt_type == "bold":
        return f"<b>{v}</b>", p["txt"]
    if fmt_type == "sign_blue":
        fv = float(v)
        return f"<b>{fv:+.2f}</b>", (p["blue"] if fv >= 0 else p["red"])
    if fmt_type == "sign_green":
        fv = float(v)
        return f"<b>{fv:+.1f}%</b>", (p["green"] if fv >= 0 else p["red"])
    if fmt_type == "sign_green_plain":
        fv = float(v)
        return f"<b>{fv:+.2f}</b>", (p["green"] if fv >= 0 else p["red"])
    if fmt_type == "sign_red_plain":
        fv = float(v)
        return f"<b>{fv:+.2f}</b>", (p["red"] if fv < 0 else p["green"])
    if fmt_type == "cnt_g":
        return f"{int(v)}전", p["body"]
    if fmt_type == "cnt_t":
        return f"{int(v)}회", p["body"]
    if fmt_type == "pct_red":
        return f"<b>{float(v):.1f}%</b>", p["red"]
    if fmt_type == "pct_green":
        return f"<b>{float(v):.1f}%</b>", p["green"]
    if fmt_type == "pct_blue":
        return f"<b>{float(v):.1f}%</b>", p["blue"]
    if fmt_type == "goal":
        return f"<b>{float(v):.2f}골</b>", p["txt"]
    if fmt_type == "ppg_blue":
        return f"<b>{float(v):.2f}점</b>", p["blue"]
    if fmt_type == "ppg_red":
        return f"<b>{float(v):.2f}점</b>", p["red"]
    if fmt_type == "ppg_plain":
        return f"<b>{float(v):.2f}점</b>", p["body"]
    return str(v), p["body"]


def generate_naver_blog_pure_table_html(df_cat, title, subtitle, cols_meta, guide_lines, include_disclaimer=True):
    """[네이버 블로그 저품질 방지용] 단일 테이블 순수 HTML 표 + 객관적 설명서"""
    p = {"txt": "#111827", "body": "#374151", "sub": "#6b7280", "blue": "#1d4ed8", "green": "#047857", "red": "#dc2626"}
    total_cols = len(cols_meta) + 1
    th_html = "<th style='padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; color: #111827; text-align: center;'>순위</th>"
    for _, label, align, _ in cols_meta:
        th_html += f"<th style='padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; color: #111827; text-align: {align};'>{label}</th>"

    rows_html = ""
    for i, (_, r) in enumerate(df_cat.iterrows(), 1):
        bg = "#ffffff" if i % 2 == 1 else "#f9fafb"
        row_tds = f"<td style='padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; color: #111827; text-align: center;'>{i}</td>"
        for ck, _, align, ftype in cols_meta:
            val_html, fg = _fmt_cat_cell(r, ck, ftype, p)
            row_tds += f"<td style='padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; color: {fg}; text-align: {align};'>{val_html}</td>"
        rows_html += f"<tr>{row_tds}</tr>"

    guide_html = "<br>".join(guide_lines)
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; border: 1px solid #d1d5db; background-color: #ffffff; color: #111827;">
        <tr>
            <td colspan="{total_cols}" style="padding: 14px 16px; border: 1px solid #d1d5db; background-color: #ffffff; text-align: left;">
                <div style="font-size: 18px; font-weight: 800; color: #111827;">📊 {title}</div>
                <div style="font-size: 12.5px; color: #4b5563; margin-top: 4px;">{subtitle}</div>
            </td>
        </tr>
        <tr>{th_html}</tr>
        {rows_html}
        <tr>
            <td colspan="{total_cols}" style="padding: 12px 14px; border: 1px solid #d1d5db; background-color: #f9fafb; font-size: 12.5px; color: #374151; line-height: 1.8; text-align: left;">
                <div style="font-weight: 800; color: #111827; margin-bottom: 4px;">📖 지표 산출 기준 및 해석 안내</div>
                {guide_html}
            </td>
        </tr>
        {_disclaimer_tr(total_cols, pure_blog=True, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_cafe_category_infographic(df_cat, title, subtitle, cols_meta, guide_lines, theme_mode="dark", include_disclaimer=True):
    """[네이버 카페용] 단일 테이블 프리미엄 분야별 인포그래픽 + 객관적 설명서"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "tbl_hdr_bg": "#1e293b" if is_dark else "#e2e8f0",
        "tbl_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#64748b",
        "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "green": "#34d399" if is_dark else "#047857",
        "red": "#fb7185" if is_dark else "#e11d48",
    }

    total_cols = len(cols_meta) + 1
    th_html = f"<th bgcolor='{p['tbl_hdr_bg']}' style='padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;'>순위</th>"
    for _, label, align, _ in cols_meta:
        th_html += f"<th bgcolor='{p['tbl_hdr_bg']}' style='padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: {align};'>{label}</th>"

    rows_html = ""
    for i, (_, r) in enumerate(df_cat.iterrows(), 1):
        bg = p["row_bg1"] if i % 2 == 1 else p["row_bg2"]
        medal = "🥇" if i == 1 else ("🥈" if i == 2 else ("🥉" if i == 3 else f"{i}"))
        row_tds = f"<td bgcolor='{bg}' style='padding: 9px 5px; font-size: 13px; font-weight: 800; color: {p['txt']}; text-align: center; border-bottom: 1px solid {p['bd']};'>{medal}</td>"
        for ck, _, align, ftype in cols_meta:
            val_html, fg = _fmt_cat_cell(r, ck, ftype, p)
            row_tds += f"<td bgcolor='{bg}' style='padding: 9px 6px; font-size: 13px; color: {fg}; text-align: {align}; border-bottom: 1px solid {p['bd']};'>{val_html}</td>"
        rows_html += f"<tr>{row_tds}</tr>"

    guide_html = "<br>".join(guide_lines)
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="{total_cols}" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🏆 CATEGORY SCOUTING LEADERBOARD</div>
                <div style="font-size: 22px; font-weight: 800; color: #ffffff;">{title}</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">{subtitle}</div>
            </td>
        </tr>
        <tr>{th_html}</tr>
        {rows_html}
        <tr>
            <th colspan="{total_cols}" bgcolor="#0f172a" style="padding: 9px 16px; font-size: 13px; color: #fbbf24; text-align: left;">
                📖 지표 산출 기준 및 해석 안내
            </th>
        </tr>
        <tr>
            <td colspan="{total_cols}" bgcolor="{p['row_bg2']}" style="padding: 12px 18px; font-size: 12.5px; color: {p['body']}; line-height: 1.8; text-align: left;">
                {guide_html}
            </td>
        </tr>
        {_disclaimer_tr(total_cols, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def _build_odds_bands_top3_summary(df_bands):
    """배당 구간별 ROI 표 상단용 3줄 핵심 요약 (최고 수익 TOP 3 / 최악의 정배 함정 TOP 3)"""
    if df_bands is None or df_bands.empty:
        return ""
    top_roi = df_bands.sort_values(by=["_roi_num", "_cnt_num"], ascending=[False, False]).head(3)
    top_roi_str = " · ".join([f"<b>{r['리그명']} {r['배당 구간']}</b> ({r['ROI']}, {r['적중률']})" for _, r in top_roi.iterrows()])

    traps = df_bands[df_bands["구간 판정"].astype(str).str.contains("함정")].sort_values(by="_roi_num", ascending=True).head(3)
    if traps.empty:
        traps = df_bands.sort_values(by="_roi_num", ascending=True).head(3)
        trap_lbl = "🔻 최저 수익(손실) 구간 TOP 3:"
    else:
        trap_lbl = "🚨 초정배 함정 구간 TOP 3:"
    trap_str = " · ".join([f"<b>{r['리그명']} {r['배당 구간']}</b> ({r['적중률']}, {r['ROI']})" for _, r in traps.iterrows()])
    return f"🔥 <b>최고 수익(ROI) 구간 TOP 3:</b> {top_roi_str}<br>{trap_lbl} {trap_str}"


def generate_naver_blog_round_rec_table_html(df_rec, include_disclaimer=True):
    """[2번 탭 · 네이버 블로그용] 단일 테이블 주목 매치 순수 HTML 표"""
    rows_html = ""
    for i, (_, r) in enumerate(df_rec.head(15).iterrows(), 1):
        bg = "#ffffff" if i % 2 == 1 else "#f9fafb"
        ev_txt = r.get("가치배당(+EV)", "-")
        sig_txt = r.get("배당시그널", "-")
        mgn_txt = r.get("환급마진", "-")
        ev_fg = "#047857" if ev_txt != "-" else "#4b5563"
        tag_txt = r.get("주요태그", r.get("추천태그", ""))
        rows_html += f"""
        <tr>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; text-align: center;">{i}</td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12px; color: #4b5563; text-align: center;">{r['리그']}</td>
            <td style="padding: 8px 8px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; color: #111827; text-align: left;"><b>{r['경기']}</b><br><span style="font-size: 11.5px; color: #1d4ed8;">{tag_txt}</span></td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12px; color: #111827; text-align: center;">{r['예상스코어']}<br><span style="font-size: 11px; color: #6b7280;">{r.get('동일배당(±0.03)', '-')}</span></td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12px; font-weight: 700; color: {ev_fg}; text-align: center;">{ev_txt}<br><span style="font-size: 11px; font-weight: 600; color: #b45309;">{sig_txt} · {mgn_txt}</span></td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; border: 1px solid #d1d5db; background-color: #ffffff; color: #111827;">
        <tr>
            <td colspan="5" style="padding: 14px 16px; border: 1px solid #d1d5db; background-color: #ffffff; text-align: left;">
                <div style="font-size: 18px; font-weight: 800; color: #111827;">🎯 이번 라운드 데이터 주목 매치 &amp; 가치 지표 TOP {min(15, len(df_rec))}</div>
                <div style="font-size: 12.5px; color: #4b5563; margin-top: 4px;">포아송 모델 · 배트맨/해외 동일배당(±0.03) · 환급마진 · 가치배당(+EV) 교차 분석</div>
            </td>
        </tr>
        <tr>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">순위</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">리그</th>
            <th style="padding: 8px 8px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: left;">대진 &amp; 주요 지표</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">포아송 모델 &amp; 동일배당(±0.03)</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">가치배당(+EV) &amp; 환급마진</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="5" style="padding: 12px 14px; border: 1px solid #d1d5db; background-color: #f9fafb; font-size: 12.5px; color: #374151; line-height: 1.8; text-align: left;">
                <div style="font-weight: 800; color: #111827; margin-bottom: 4px;">📖 지표 산출 기준 안내</div>
                ① <b>포아송 모델 &amp; 동일배당(±0.03):</b> 양 팀 기대득점(xG) 기반 확률과 과거 유사 배당(±0.03)의 실제 승·무·패 분포입니다.<br>
                ② <b>가치배당(+EV) &amp; 우위마진:</b> 모델 확률 대비 배당 기대값이 플러스(+)인 구간과 배트맨 환급률이 높은 경기를 표기합니다.
            </td>
        </tr>
        {_disclaimer_tr(5, pure_blog=True, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_blog_league_dna_table_html(df_dna, season, comp_type, include_disclaimer=True):
    """[5번 탭 · 네이버 블로그용] 단일 테이블 리그별 DNA 비교 순수 HTML 표"""
    rows_html = ""
    for i, (_, r) in enumerate(df_dna.iterrows(), 1):
        bg = "#ffffff" if i % 2 == 1 else "#f9fafb"
        ov_fg = "#dc2626" if r["2.5오버율"] >= 55 else ("#1d4ed8" if r["2.5오버율"] <= 45 else "#111827")
        fav_num = float(r.get("_fav_num", 0.0))
        fav_fg = "#047857" if fav_num >= 68 else ("#dc2626" if (0 < fav_num <= 52) else "#374151")
        rows_html += f"""
        <tr>
            <td style="padding: 8px 8px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; color: #111827; text-align: left;"><b>{r['리그명']}</b><br><span style="font-size: 11.5px; color: #b45309;">{r['리그 성향']}</span></td>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12.5px; color: #4b5563; text-align: center;">{r['경기수']}전</td>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; color: #111827; text-align: center;">{r['평균득점']}골</td>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12px; color: #374151; text-align: center;">홈 {r['홈승률']}% · 무 {r['무승부율']}% · 원 {r['원정승률']}%</td>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; color: {ov_fg}; text-align: center;">{r['2.5오버율']}%</td>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12.5px; color: #111827; text-align: center;">{r['전반0.5오버']}% / {r['BTTS']}%</td>
            <td style="padding: 8px 5px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12.5px; font-weight: 700; color: {fav_fg}; text-align: center;">{r['정배(≤1.7)적중']}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; border: 1px solid #d1d5db; background-color: #ffffff; color: #111827;">
        <tr>
            <td colspan="7" style="padding: 14px 16px; border: 1px solid #d1d5db; background-color: #ffffff; text-align: left;">
                <div style="font-size: 18px; font-weight: 800; color: #111827;">🌍 주요 리그별 득점·승무패·정배 신뢰도 DNA 비교표</div>
                <div style="font-size: 12.5px; color: #4b5563; margin-top: 4px;">{season} · {comp_type} 기준 · 리그별 다득점·무승부·정배(≤1.7) 적중 성향 비교</div>
            </td>
        </tr>
        <tr>
            <th style="padding: 8px 8px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: left;">리그명 &amp; 성향</th>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">표본</th>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">평균득점</th>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">홈 / 무 / 원 비율</th>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">2.5 오버</th>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">전반0.5↑ / BTTS</th>
            <th style="padding: 8px 5px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">정배(≤1.7) 적중</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="7" style="padding: 12px 14px; border: 1px solid #d1d5db; background-color: #f9fafb; font-size: 12.5px; color: #374151; line-height: 1.8; text-align: left;">
                <div style="font-weight: 800; color: #111827; margin-bottom: 4px;">📖 지표 산출 기준 안내</div>
                ① <b>2.5 오버율 &amp; BTTS:</b> 경기 합산 3골 이상 나온 비율(2.5 오버)과 양 팀 모두 득점한 비율(BTTS)입니다.<br>
                ② <b>정배(≤1.7) 적중:</b> 배트맨 1.70 이하 정배 팀이 실제로 승리한 비율 통계입니다.
            </td>
        </tr>
        {_disclaimer_tr(7, pure_blog=True, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_blog_odds_bands_table_html(df_bands, league_label, season, include_disclaimer=True):
    """[5번 탭 · 네이버 블로그용] 배당 구간별 ROI & 함정 배당 (+ 상단 3줄 핵심 요약 추가)"""
    top3_sum = _build_odds_bands_top3_summary(df_bands)
    rows_html = ""
    for i, (_, r) in enumerate(df_bands.iterrows(), 1):
        bg = "#ffffff" if i % 2 == 1 else "#f9fafb"
        roi_num = float(r.get("_roi_num", 0.0))
        roi_fg = "#047857" if roi_num >= 0 else "#dc2626"
        note_s = str(r.get("구간 판정", ""))
        note_fg = "#047857" if "수익" in note_s else ("#dc2626" if ("함정" in note_s or "손실" in note_s) else "#4b5563")
        rows_html += f"""
        <tr>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; text-align: center;">{i}</td>
            <td style="padding: 8px 8px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; color: #111827; text-align: left;">{r['리그명']}</td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; color: #111827; text-align: center;">{r['배당 구간']}</td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12.5px; color: #4b5563; text-align: center;">{r['표본수']}</td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 700; color: #1d4ed8; text-align: center;">{r['적중률']}</td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 13px; font-weight: 800; color: {roi_fg}; text-align: center;">{r['ROI']}</td>
            <td style="padding: 8px 6px; border: 1px solid #e5e7eb; background-color: {bg}; font-size: 12.5px; font-weight: 700; color: {note_fg}; text-align: center;">{note_s}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; border: 1px solid #d1d5db; background-color: #ffffff; color: #111827;">
        <tr>
            <td colspan="7" style="padding: 14px 16px; border: 1px solid #d1d5db; background-color: #ffffff; text-align: left;">
                <div style="font-size: 18px; font-weight: 800; color: #111827;">💰 배트맨 배당 구간별 수익률(ROI) &amp; 함정 배당 분석 ({league_label})</div>
                <div style="font-size: 12.5px; color: #4b5563; margin-top: 4px;">{season} 기준 · 초정배(≤1.40)부터 역배(&gt;3.00)까지 실제 적중률과 누적 수익률(ROI) 비교</div>
            </td>
        </tr>
        <tr>
            <td colspan="7" style="padding: 10px 14px; border: 1px solid #d1d5db; background-color: #eff6ff; font-size: 12.5px; color: #1e3a8a; line-height: 1.75; text-align: left;">
                {top3_sum}
            </td>
        </tr>
        <tr>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">순위</th>
            <th style="padding: 8px 8px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: left;">리그명</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">배당 구간</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">표본수</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">적중률</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">ROI</th>
            <th style="padding: 8px 6px; border: 1px solid #d1d5db; background-color: #f3f4f6; font-size: 13px; text-align: center;">구간 판정</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="7" style="padding: 12px 14px; border: 1px solid #d1d5db; background-color: #f9fafb; font-size: 12.5px; color: #374151; line-height: 1.8; text-align: left;">
                <div style="font-weight: 800; color: #111827; margin-bottom: 4px;">📖 지표 산출 기준 안내</div>
                ① <b>ROI(누적 수익률):</b> 해당 배당 구간에 동일 금액을 대입했을 때의 통계적 수익률입니다.<br>
                ② <b>정배 함정 주의:</b> 초정배(≤1.40) 구간임에도 실제 적중률이 65% 미만으로 낮게 집계된 구간입니다.
            </td>
        </tr>
        {_disclaimer_tr(7, pure_blog=True, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_cafe_odds_bands_infographic(df_bands, league_label, season, theme_mode="dark", include_disclaimer=True):
    """[5번 탭 · 네이버 카페용] 배당 구간별 ROI & 함정 배당 (+ 상단 3줄 핵심 요약 추가)"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "tbl_hdr_bg": "#1e293b" if is_dark else "#e2e8f0",
        "tbl_hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row_bg1": "#111827" if is_dark else "#ffffff",
        "row_bg2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "txt_main": "#f8fafc" if is_dark else "#0f172a",
        "txt_body": "#cbd5e1" if is_dark else "#334155",
        "c_blue": "#38bdf8" if is_dark else "#1d4ed8",
        "c_green": "#34d399" if is_dark else "#047857",
        "c_red": "#fb7185" if is_dark else "#e11d48",
    }

    top3_sum = _build_odds_bands_top3_summary(df_bands)
    rows_html = ""
    for i, (_, r) in enumerate(df_bands.iterrows(), 1):
        bg = p["row_bg1"] if i % 2 == 1 else p["row_bg2"]
        medal = "🥇" if i == 1 else ("🥈" if i == 2 else ("🥉" if i == 3 else f"{i}"))
        roi_num = float(r.get("_roi_num", 0.0))
        roi_fg = p["c_green"] if roi_num >= 0 else p["c_red"]
        note_s = str(r.get("구간 판정", ""))
        note_fg = p["c_green"] if "수익" in note_s else (p["c_red"] if ("함정" in note_s or "손실" in note_s) else p["txt_body"])
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{medal}</td>
            <td bgcolor="{bg}" style="padding: 9px 8px; font-size: 13px; font-weight: 800; color: {p['txt_main']}; text-align: left; border-bottom: 1px solid {p['bd']};">{r['리그명']}</td>
            <td bgcolor="{bg}" style="padding: 9px 6px; font-size: 13px; color: {p['txt_main']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['배당 구간']}</td>
            <td bgcolor="{bg}" style="padding: 9px 5px; font-size: 12px; color: {p['txt_body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['표본수']}</td>
            <td bgcolor="{bg}" style="padding: 9px 6px; font-size: 13px; font-weight: 800; color: {p['c_blue']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['적중률']}</td>
            <td bgcolor="{bg}" style="padding: 9px 6px; font-size: 13px; font-weight: 800; color: {roi_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['ROI']}</td>
            <td bgcolor="{bg}" style="padding: 9px 6px; font-size: 12px; font-weight: 800; color: {note_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{note_s}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="7" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">💰 ODDS BAND ROI &amp; TRAP ANALYSIS ({season} · {league_label})</div>
                <div style="font-size: 22px; font-weight: 800; color: #ffffff;">배트맨 배당 구간별 수익률(ROI) &amp; 함정 배당 분석</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">초정배(≤1.40)부터 역배(&gt;3.00)까지 실제 적중률과 누적 수익률(ROI) 비교</div>
            </td>
        </tr>
        <tr>
            <td colspan="7" bgcolor="{p['row_bg2']}" style="background-color: {p['row_bg2']}; padding: 11px 16px; font-size: 12.5px; color: {p['txt_body']}; line-height: 1.8; border-bottom: 1px solid {p['bd']}; text-align: left;">
                <div style="font-size: 11.5px; font-weight: 800; color: #fbbf24; margin-bottom: 3px;">⚡ 핵심 요약 (모바일 한눈에 보기)</div>
                {top3_sum}
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">순위</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 8px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: left;">리그명</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">배당 구간</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 5px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">표본수</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">적중률</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">ROI</th>
            <th bgcolor="{p['tbl_hdr_bg']}" style="padding: 9px 6px; font-size: 12px; color: {p['tbl_hdr_fg']}; text-align: center;">구간 판정</th>
        </tr>
        {rows_html}
        <tr>
            <th colspan="7" bgcolor="#0f172a" style="padding: 9px 16px; font-size: 13px; color: #fbbf24; text-align: left;">
                📖 지표 산출 기준 안내
            </th>
        </tr>
        <tr>
            <td colspan="7" bgcolor="{p['row_bg2']}" style="padding: 12px 18px; font-size: 12.5px; color: {p['txt_body']}; line-height: 1.8; text-align: left;">
                ① <b>ROI(누적 수익률):</b> 해당 배당 구간에 동일 금액을 대입했을 때의 통계적 수익률입니다.<br>
                ② <b>정배 함정 주의:</b> 초정배(≤1.40) 구간임에도 실제 적중률이 65% 미만으로 낮게 집계된 구간입니다.
            </td>
        </tr>
        {_disclaimer_tr(7, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """
# ==================== PART 3 끝 (엔터 1번 후 PART 4 붙여넣기) ====================
# ==================== PART 4 시작 ====================

INJURY_SPREADSHEET_ID = "1-b-QusmoSnsvMhToNFe1B1IK7dJUKjjANs89y5ZekAQ"
INJURY_SHEET_NAME = "부상자명단"


@st.cache_data(ttl=300, show_spinner=False)
def _load_injury_sheet_cached():
    """별도 부상자 명단 스프레드시트 로드 (5분 캐싱, 오류 시 빈 DF)"""
    try:
        df = load_sheet_data(INJURY_SHEET_NAME, INJURY_SPREADSHEET_ID)
        if df is not None and not df.empty:
            df.columns = [str(c).strip() for c in df.columns]
            return df
    except Exception:
        pass
    return pd.DataFrame()


def _get_team_injury_impact(df_inj, team_name, season_filter="전체"):
    """부상자 명단에서 팀별 결장자 목록과 공격/수비 전력 손실 계수 산출"""
    empty_res = {
        "players": [], "count": 0, "atk_mult": 1.0, "def_vuln_mult": 1.0,
        "atk_drop_pct": 0.0, "def_risk_pct": 0.0, "summary": "등록된 결장자 없음 (정상 전력)"
    }
    if df_inj is None or df_inj.empty or "팀명" not in df_inj.columns:
        return empty_res

    df_w = df_inj.copy()
    if season_filter != "전체" and "시즌" in df_w.columns:
        sub_s = df_w[df_w["시즌"].astype(str).str.strip() == str(season_filter).strip()]
        if not sub_s.empty:
            df_w = sub_s

    target_k = _norm_team_key(team_name)
    matched = df_w[df_w["팀명"].astype(str).apply(lambda x: _norm_team_key(x) == target_k)]
    if matched.empty:
        return empty_res

    players, atk_loss, def_loss = [], 0.0, 0.0
    for _, r in matched.iterrows():
        kor_n = str(r.get("선수한글명", "")).strip()
        eng_n = str(r.get("선수영문명", "")).strip()
        p_name = kor_n if kor_n and kor_n != "-" else (eng_n or "미상")
        pos = str(r.get("포지션", "")).strip().upper()
        starts, subs = _to_float(r.get("선발", 0)), _to_float(r.get("교체", 0))
        goals, assists = _to_float(r.get("골", 0)), _to_float(r.get("도움", 0))
        role = str(r.get("역할", "")).strip()
        reason = str(r.get("결장사유", "")).strip()
        note = str(r.get("특이사항", "")).strip()

        status_txt = f"{reason} {note}".lower()
        sev = 0.5 if any(k in status_txt for k in ["의심", "불투명", "doubt", "questionable"]) else 1.0
        rb = 1.25 if any(k in role for k in ["주전", "핵심", "에이스", "주장", "키플레이어"]) else 1.0

        if any(k in pos for k in ["FW", "ST", "CF", "LW", "RW", "공격"]):
            atk_loss += (goals * 1.3 + assists * 0.9 + starts * 0.18 + 0.6) * sev * rb
        elif any(k in pos for k in ["MF", "CM", "AM", "DM", "LM", "RM", "미드"]):
            atk_loss += (goals * 1.1 + assists * 1.0 + starts * 0.12 + 0.3) * sev * rb
            def_loss += (starts * 0.16 + 0.3) * sev * rb
        elif any(k in pos for k in ["DF", "CB", "LB", "RB", "WB", "수비"]):
            atk_loss += (goals * 0.7 + assists * 0.7) * sev
            def_loss += (starts * 0.30 + 0.8) * sev * rb
        elif any(k in pos for k in ["GK", "골키퍼"]):
            def_loss += (starts * 0.38 + (2.5 if starts >= 3 else 0.6)) * sev * rb
        else:
            atk_loss += (goals * 1.0 + assists * 0.8 + starts * 0.10) * sev * rb
            def_loss += (starts * 0.12) * sev * rb

        players.append({
            "선수명": p_name, "포지션": pos or "-", "선발/교체": f"{int(starts)}/{int(subs)}",
            "골/도움": f"{int(goals)}골 {int(assists)}도움", "역할": role or "-",
            "결장사유": reason or "-", "_impact": round(goals * 2 + assists * 1.5 + starts * 0.5, 1)
        })

    players.sort(key=lambda x: x["_impact"], reverse=True)
    atk_mult = round(max(0.72, 1.0 - min(0.28, atk_loss * 0.012)), 3)
    def_vuln_mult = round(min(1.25, 1.0 + min(0.25, def_loss * 0.015)), 3)
    atk_drop = round((1.0 - atk_mult) * 100, 1)
    def_risk = round((def_vuln_mult - 1.0) * 100, 1)

    top_names = ", ".join([f"{pl['선수명']}({pl['포지션']})" for pl in players[:3]])
    extra = f" 외 {len(players)-3}명" if len(players) > 3 else ""
    return {
        "players": players, "count": len(players), "atk_mult": atk_mult, "def_vuln_mult": def_vuln_mult,
        "atk_drop_pct": atk_drop, "def_risk_pct": def_risk,
        "summary": f"결장 {len(players)}명 [{top_names}{extra}] · 공격 -{atk_drop}% / 수비위험 +{def_risk}%"
    }


def _run_monte_carlo_match_sim(lam_h, lam_a, h_inj, a_inj, ou_line=2.5, hc_line=-1.0, n_sims=10000):
    """부상자 반영 10,000회 몬테카를로 시뮬레이션 (+ 승무패·언오버 복합 시나리오 TOP 3 & 팀별 개별 득점 확률)"""
    adj_h = max(0.2, min(4.5, float(lam_h) * h_inj["atk_mult"] * a_inj["def_vuln_mult"]))
    adj_a = max(0.2, min(4.5, float(lam_a) * a_inj["atk_mult"] * h_inj["def_vuln_mult"]))
    rng = np.random.default_rng(42)
    sim_h, sim_a = rng.poisson(adj_h, n_sims), rng.poisson(adj_a, n_sims)

    tot_g = sim_h + sim_a
    is_ov = tot_g > ou_line
    is_un = ~is_ov
    ov_pct = round(float(np.mean(is_ov) * 100), 1)

    combos = [
        (f"홈승 + {ou_line}오버", round(float(np.mean((sim_h > sim_a) & is_ov) * 100), 1)),
        (f"홈승 + {ou_line}언더", round(float(np.mean((sim_h > sim_a) & is_un) * 100), 1)),
        (f"무승부 + {ou_line}오버", round(float(np.mean((sim_h == sim_a) & is_ov) * 100), 1)),
        (f"무승부 + {ou_line}언더", round(float(np.mean((sim_h == sim_a) & is_un) * 100), 1)),
        (f"원정승 + {ou_line}오버", round(float(np.mean((sim_h < sim_a) & is_ov) * 100), 1)),
        (f"원정승 + {ou_line}언더", round(float(np.mean((sim_h < sim_a) & is_un) * 100), 1)),
    ]
    combos.sort(key=lambda x: x[1], reverse=True)

    sc_cnt = Counter(zip(sim_h.tolist(), sim_a.tolist()))
    return {
        "n_sims": n_sims,
        "base_lam_h": round(float(lam_h), 2), "base_lam_a": round(float(lam_a), 2),
        "adj_lam_h": round(adj_h, 2), "adj_lam_a": round(adj_a, 2),
        "hw_pct": round(float(np.mean(sim_h > sim_a) * 100), 1),
        "dr_pct": round(float(np.mean(sim_h == sim_a) * 100), 1),
        "aw_pct": round(float(np.mean(sim_h < sim_a) * 100), 1),
        "ov_pct": ov_pct, "un_pct": round(100.0 - ov_pct, 1),
        "btts_pct": round(float(np.mean((sim_h > 0) & (sim_a > 0)) * 100), 1),
        "hc_w_pct": round(float(np.mean((sim_h + hc_line) > sim_a) * 100), 1),
        "h_1g_pct": round(float(np.mean(sim_h >= 1) * 100), 1),
        "h_2g_pct": round(float(np.mean(sim_h >= 2) * 100), 1),
        "a_1g_pct": round(float(np.mean(sim_a >= 1) * 100), 1),
        "a_2g_pct": round(float(np.mean(sim_a >= 2) * 100), 1),
        "combo_top3": combos[:3],
        "top5_scores": [(f"{hg}:{ag}", round((c / n_sims) * 100, 1)) for (hg, ag), c in sc_cnt.most_common(5)],
        "h_inj": h_inj, "a_inj": a_inj
    }


def _compute_team_custom_odds_band_stats(
    df_source, team_name, bm_lookup, min_odd, max_odd,
    venue_mode="전체", hc_line=-1.0, ou_line=2.5, base_odd=None
):
    """특정 팀이 사용자 설정 배트맨 배당 구간(min_odd~max_odd)을 받았을 때의 맞춤 전적 산출"""
    lo, hi = min(float(min_odd), float(max_odd)), max(float(min_odd), float(max_odd))
    valid_range = (hi >= 1.01)

    filtered = []
    if valid_range:
        for m in _extract_team_matches(df_source, team_name, bm_lookup):
            if m["odd"] < 1.01:
                continue
            if venue_mode == "홈만" and not m["is_home"]:
                continue
            if venue_mode == "원정만" and m["is_home"]:
                continue
            if (lo - 1e-6) <= m["odd"] <= (hi + 1e-6):
                filtered.append(m)

    n = len(filtered)
    info = {
        "team": team_name, "valid_range": valid_range,
        "base_odd": round(float(base_odd), 2) if (base_odd is not None and float(base_odd) >= 1.01) else None,
        "min_odd": round(lo, 2), "max_odd": round(hi, 2),
        "venue_mode": venue_mode, "hc_line": float(hc_line), "ou_line": float(ou_line), "n": n
    }
    if n == 0:
        info.update({
            "w": 0, "d": 0, "l": 0, "win_pct": 0.0, "draw_pct": 0.0, "loss_pct": 0.0, "unbeaten_pct": 0.0,
            "roi_pct": 0.0, "avg_gf": 0.0, "avg_ga": 0.0, "avg_xg": 0.0, "avg_xga": 0.0,
            "hc_w": 0, "hc_d": 0, "hc_l": 0, "hc_w_pct": 0.0, "hc_no_loss_pct": 0.0,
            "ov_cnt": 0, "ov_pct": 0.0, "un_pct": 0.0, "btts_pct": 0.0, "recent_logs": []
        })
        return info

    w = sum(1 for m in filtered if m["res"] == "승")
    d = sum(1 for m in filtered if m["res"] == "무")
    l = n - w - d
    hc_w = sum(1 for m in filtered if (m["gf"] + hc_line) > m["ga"])
    hc_d = sum(1 for m in filtered if (m["gf"] + hc_line) == m["ga"])
    ov_cnt = sum(1 for m in filtered if (m["gf"] + m["ga"]) > ou_line)
    ov_pct = round((ov_cnt / n) * 100, 1)

    info.update({
        "w": w, "d": d, "l": l,
        "win_pct": round((w / n) * 100, 1), "draw_pct": round((d / n) * 100, 1),
        "loss_pct": round((l / n) * 100, 1), "unbeaten_pct": round(((w + d) / n) * 100, 1),
        "roi_pct": round(((sum(m["odd"] for m in filtered if m["res"] == "승") - n) / n) * 100, 1),
        "avg_gf": round(float(np.mean([m["gf"] for m in filtered])), 2),
        "avg_ga": round(float(np.mean([m["ga"] for m in filtered])), 2),
        "avg_xg": round(float(np.mean([m["xg"] for m in filtered])), 2),
        "avg_xga": round(float(np.mean([m["xga"] for m in filtered])), 2),
        "hc_w": hc_w, "hc_d": hc_d, "hc_l": n - hc_w - hc_d,
        "hc_w_pct": round((hc_w / n) * 100, 1), "hc_no_loss_pct": round(((hc_w + hc_d) / n) * 100, 1),
        "ov_cnt": ov_cnt, "ov_pct": ov_pct, "un_pct": round(100.0 - ov_pct, 1),
        "btts_pct": round((sum(1 for m in filtered if m["gf"] > 0 and m["ga"] > 0) / n) * 100, 1),
        "recent_logs": list(reversed(filtered[-5:]))
    })
    return info


def generate_naver_single_team_odds_band_infographic(stat, scope_label, theme_mode="dark", include_disclaimer=True):
    """[서브탭 3] 단일 팀 사용자 지정 배당대 맞춤 전적 카드"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff", "wrap_bd": "#334155" if is_dark else "#1e293b",
        "sec_bg": "#1e293b" if is_dark else "#e2e8f0", "sec_fg": "#38bdf8" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff", "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0", "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155", "sub": "#94a3b8" if is_dark else "#64748b",
        "blue": "#38bdf8" if is_dark else "#1d4ed8", "red": "#fb7185" if is_dark else "#e11d48",
        "green": "#34d399" if is_dark else "#047857", "gold": "#fbbf24" if is_dark else "#d97706",
    }

    range_str = f"{stat['min_odd']:.2f} ~ {stat['max_odd']:.2f}"
    if stat.get("base_odd"):
        range_str = f"기준 {stat['base_odd']:.2f} ({range_str})"
    hc_lbl = format_hc_label(stat["hc_line"])
    roi_fg = p["green"] if stat["roi_pct"] >= 0 else p["red"]

    if stat["n"] == 0:
        body_html = f"""
        <tr>
            <td colspan="6" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 18px 16px; text-align: center; font-size: 13.5px; color: {p['sub']};">
                설정한 배당 구간({range_str} · {stat['venue_mode']})에 해당하는 과거 배트맨 매칭 경기 기록이 없습니다.
            </td>
        </tr>
        """
    else:
        log_rows = ""
        for idx_l, m in enumerate(stat["recent_logs"]):
            bg_l = p["row1"] if idx_l % 2 == 0 else p["row2"]
            ha_txt = "홈" if m["is_home"] else "원정"
            res_fg = p["blue"] if m["res"] == "승" else (p["green"] if m["res"] == "무" else p["red"])
            hc_res = "적중" if (m["gf"] + stat["hc_line"]) > m["ga"] else ("무" if (m["gf"] + stat["hc_line"]) == m["ga"] else "미적")
            ou_res = "오버" if (m["gf"] + m["ga"]) > stat["ou_line"] else "언더"
            log_rows += f"""
            <tr>
                <td bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 8px 6px; font-size: 12px; color: {p['sub']}; text-align: center; border-bottom: 1px solid {p['bd']};">{m['date']}</td>
                <td bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 8px 5px; font-size: 12px; font-weight: 700; color: {p['txt']}; text-align: center; border-bottom: 1px solid {p['bd']};">{ha_txt}</td>
                <td bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 8px 8px; font-size: 12.5px; font-weight: 700; color: {p['txt']}; text-align: left; border-bottom: 1px solid {p['bd']};">{m['opp']}</td>
                <td bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 8px 5px; font-size: 12.5px; font-weight: 800; color: {p['gold']}; text-align: center; border-bottom: 1px solid {p['bd']};">{m['odd']:.2f}</td>
                <td bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 8px 5px; font-size: 13px; font-weight: 800; color: {res_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{int(m['gf'])}:{int(m['ga'])} ({m['res']})</td>
                <td bgcolor="{bg_l}" style="background-color: {bg_l}; padding: 8px 5px; font-size: 12px; color: {p['body']}; text-align: center; border-bottom: 1px solid {p['bd']};">핸디 {hc_res} · {ou_res}</td>
            </tr>
            """

        body_html = f"""
        <tr>
            <td colspan="2" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 13px 10px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11.5px; color: {p['sub']}; font-weight: 700;">구간 전적 (표본 {stat['n']}경기)</div>
                <div style="font-size: 18px; font-weight: 900; color: {p['blue']}; margin-top: 3px;">{stat['w']}승 {stat['d']}무 {stat['l']}패 ({stat['win_pct']}%)</div>
                <div style="font-size: 11.5px; color: {p['body']}; margin-top: 2px;">무패율 {stat['unbeaten_pct']}% · 승 ROI <b style="color: {roi_fg};">{stat['roi_pct']:+.1f}%</b></div>
            </td>
            <td colspan="2" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 13px 10px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11.5px; color: {p['sub']}; font-weight: 700;">핸디캡 ({hc_lbl}) 적중률</div>
                <div style="font-size: 18px; font-weight: 900; color: {p['green']}; margin-top: 3px;">{stat['hc_w_pct']}%</div>
                <div style="font-size: 11.5px; color: {p['body']}; margin-top: 2px;">승 {stat['hc_w']} · 무 {stat['hc_d']} · 패 {stat['hc_l']} (적특포함 {stat['hc_no_loss_pct']}%)</div>
            </td>
            <td colspan="2" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 13px 10px; text-align: center; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11.5px; color: {p['sub']}; font-weight: 700;">언오버 ({stat['ou_line']}) · 평균 득실</div>
                <div style="font-size: 18px; font-weight: 900; color: {p['gold']}; margin-top: 3px;">오버 {stat['ov_pct']}%</div>
                <div style="font-size: 11.5px; color: {p['body']}; margin-top: 2px;">득/실 {stat['avg_gf']}:{stat['avg_ga']} · xG {stat['avg_xg']}:{stat['avg_xga']} · BTTS {stat['btts_pct']}%</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['sec_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['sec_fg']}; text-align: center;">날짜</th>
            <th bgcolor="{p['sec_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['sec_fg']}; text-align: center;">장소</th>
            <th bgcolor="{p['sec_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['sec_fg']}; text-align: left;">상대팀</th>
            <th bgcolor="{p['sec_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['sec_fg']}; text-align: center;">배트맨 배당</th>
            <th bgcolor="{p['sec_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['sec_fg']}; text-align: center;">스코어</th>
            <th bgcolor="{p['sec_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['sec_fg']}; text-align: center;">핸디·언오버</th>
        </tr>
        {log_rows}
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="6" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🎯 CUSTOM ODDS-BAND TEAM RECORD ({scope_label} · {stat['venue_mode']})</div>
                <div style="font-size: 20px; font-weight: 800; color: #ffffff;">{stat['team']} — 배당 [{range_str}] 맞춤 전적 리포트</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">적용 기준점: 핸디캡 {hc_lbl} · 언오버 {stat['ou_line']} (최근 최대 5경기 상세 로그 포함)</div>
            </td>
        </tr>
        {body_html}
        {_disclaimer_tr(6, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_matchup_odds_band_infographic(home_stat, away_stat, scope_label, theme_mode="dark", include_disclaimer=True):
    """[서브탭 4] 1:1 매치업 양 팀의 사용자 설정 배당대 맞춤 전적 비교 카드"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff", "wrap_bd": "#334155" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff", "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0", "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155", "sub": "#94a3b8" if is_dark else "#64748b",
        "blue": "#38bdf8" if is_dark else "#1d4ed8", "red": "#fb7185" if is_dark else "#e11d48",
        "green": "#34d399" if is_dark else "#047857", "gold": "#fbbf24" if is_dark else "#d97706",
    }

    def _side_cell(st_obj, side_title, accent_c):
        hc_lbl = format_hc_label(st_obj["hc_line"])
        if not st_obj["valid_range"]:
            return f"""
            <div style="font-size: 13px; font-weight: 800; color: {accent_c}; margin-bottom: 6px;">{side_title} {st_obj['team']}</div>
            <div style="font-size: 12.5px; color: {p['sub']}; line-height: 1.7;">배당이 입력되지 않았습니다.<br>배당 입력 또는 구간 직접 지정 시 자동 산출됩니다.</div>
            """
        rng_txt = f"{st_obj['min_odd']:.2f}~{st_obj['max_odd']:.2f}"
        if st_obj.get("base_odd"):
            rng_txt = f"기준 {st_obj['base_odd']:.2f} ({rng_txt})"
        if st_obj["n"] == 0:
            return f"""
            <div style="font-size: 13.5px; font-weight: 900; color: {accent_c}; margin-bottom: 4px;">{side_title} {st_obj['team']}</div>
            <div style="font-size: 11.5px; color: {p['gold']}; font-weight: 700; margin-bottom: 6px;">배당 [{rng_txt}] · {st_obj['venue_mode']}</div>
            <div style="font-size: 12.5px; color: {p['sub']};">해당 배당대 과거 경기 표본 없음 (0전)</div>
            """

        roi_fg = p["green"] if st_obj["roi_pct"] >= 0 else p["red"]
        logs_html = ""
        for m in st_obj["recent_logs"][:3]:
            r_fg = p["blue"] if m["res"] == "승" else (p["green"] if m["res"] == "무" else p["red"])
            ha_s = "홈" if m["is_home"] else "원"
            logs_html += f"<div style='font-size: 11.5px; color: {p['body']}; margin-top: 2px;'>• {m['date']} ({ha_s}) vs {m['opp']} <b style='color:{r_fg};'>{int(m['gf'])}:{int(m['ga'])} {m['res']}</b> <span style='color:{p['sub']};'>(배당 {m['odd']:.2f})</span></div>"

        return f"""
        <div style="font-size: 14px; font-weight: 900; color: {accent_c}; margin-bottom: 3px;">{side_title} {st_obj['team']}</div>
        <div style="font-size: 11.5px; color: {p['gold']}; font-weight: 700; margin-bottom: 8px;">배당 [{rng_txt}] · {st_obj['venue_mode']} ({st_obj['n']}전)</div>
        <div style="font-size: 13px; color: {p['body']}; line-height: 1.8;">
• <b style="color: {p['txt']};">전적:</b> <b style="color: {accent_c};">{st_obj['w']}승 {st_obj['d']}무 {st_obj['l']}패 (승률 {st_obj['win_pct']}%)</b> · 무패 {st_obj['unbeaten_pct']}%<br>
• <b style="color: {p['txt']};">승 ROI:</b> <b style="color: {roi_fg};">{st_obj['roi_pct']:+.1f}%</b> · 평균 득/실 {st_obj['avg_gf']}:{st_obj['avg_ga']}<br>
• <b style="color: {p['txt']};">핸디({hc_lbl}):</b> 적중 <b style="color: {p['green']};">{st_obj['hc_w_pct']}%</b> (승{st_obj['hc_w']}/무{st_obj['hc_d']}/패{st_obj['hc_l']})<br>
• <b style="color: {p['txt']};">언오버({st_obj['ou_line']}):</b> 오버 <b style="color: {p['gold']};">{st_obj['ov_pct']}%</b> · BTTS {st_obj['btts_pct']}%
        </div>
        <div style="margin-top: 8px; padding-top: 6px; border-top: 1px dashed {p['bd']};">
            <div style="font-size: 11px; font-weight: 800; color: {p['sub']}; margin-bottom: 2px;">최근 해당 배당대 경기 (최대 3건)</div>
            {logs_html}
        </div>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; table-layout: fixed; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <colgroup>
            <col style="width: 50%;" />
            <col style="width: 50%;" />
        </colgroup>
        <tr>
            <td colspan="2" bgcolor="#0f172a" style="background-color: #0f172a; padding: 15px 20px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🎯 TEAM-SPECIFIC ODDS-BAND RECORD ({scope_label})</div>
                <div style="font-size: 19px; font-weight: 800; color: #ffffff;">{home_stat['team']} vs {away_stat['team']} — 오늘 설정 배당대 맞춤 전적</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 3px;">각 팀이 설정한 배당 구간을 받았을 때의 실제 승률 · 핸디캡 · 언오버 적중 흐름</div>
            </td>
        </tr>
        <tr>
            <td width="50%" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 14px 16px; vertical-align: top; text-align: left; border-right: 1px solid {p['bd']};">
                {_side_cell(home_stat, "🏠 홈", p["blue"])}
            </td>
            <td width="50%" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 14px 16px; vertical-align: top; text-align: left;">
                {_side_cell(away_stat, "🚗 원정", p["red"])}
            </td>
        </tr>
        {_disclaimer_tr(2, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def generate_naver_simulation_infographic(prev, sim, theme_mode="dark", include_disclaimer=True):
    """네이버 블로그/카페용 부상자 반영 10,000회 가상 경기 시뮬레이션 카드"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff", "wrap_bd": "#334155" if is_dark else "#1e293b",
        "sec_bg": "#1e293b" if is_dark else "#cbd5e1", "sec_fg": "#38bdf8" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff", "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0", "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155", "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "red": "#fb7185" if is_dark else "#e11d48", "green": "#34d399" if is_dark else "#047857",
        "gold": "#fbbf24" if is_dark else "#d97706",
    }

    po = prev["poiss"]
    dh, dd, da = round(sim["hw_pct"] - po["hw_pct"], 1), round(sim["dr_pct"] - po["dr_pct"], 1), round(sim["aw_pct"] - po["aw_pct"], 1)
    top5_str = " &nbsp;|&nbsp; ".join([f"<b style='color:{p['txt']};'>{sc}</b> ({pr}%)" for sc, pr in sim["top5_scores"]])
    combo_list = sim.get("combo_top3", [])
    combo_str = " &nbsp;|&nbsp; ".join([f"<b style='color:{p['green'] if i == 0 else p['txt']};'>{'①②③'[i]} {lbl}</b> ({pr}%)" for i, (lbl, pr) in enumerate(combo_list)]) if combo_list else "-"

    def _inj_list_html(inj):
        if not inj["players"]:
            return f"<span style='color:{p['green']};'>등록된 결장자 없음 (정상 전력)</span>"
        lines = [f"• <b style='color:{p['txt']};'>{pl['선수명']}</b> ({pl['포지션']} · 선발{pl['선발/교체']} · {pl['골/도움']}) — {pl['결장사유']}" for pl in inj["players"][:6]]
        if len(inj["players"]) > 6:
            lines.append(f"• 외 {len(inj['players'])-6}명")
        return "<br>".join(lines)

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="3" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🎮 MONTE CARLO VIRTUAL MATCH SIMULATION ({sim['n_sims']:,}회 · 부상자 반영 최종 기준)</div>
                <div style="font-size: 21px; font-weight: 800; color: #ffffff;">{prev['home']} vs {prev['away']} 가상 경기 시뮬레이션 결과</div>
                <div style="font-size: 12.5px; color: #cbd5e1; margin-top: 4px;">기대득점 보정: 홈 {sim['base_lam_h']} ➔ <b>{sim['adj_lam_h']}</b> &nbsp;|&nbsp; 원정 {sim['base_lam_a']} ➔ <b>{sim['adj_lam_a']}</b></div>
            </td>
        </tr>
        <tr>
            <td bgcolor="{p['row2']}" style="background-color: {p['row2']}; width: 33%; padding: 14px 10px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 12px; color: {p['body']}; font-weight: 700;">🏠 {prev['home']} 승</div>
                <div style="font-size: 22px; font-weight: 900; color: {p['blue']}; margin-top: 4px;">{sim['hw_pct']}%</div>
                <div style="font-size: 11.5px; color: {p['body']};">부상 반영 변화: {dh:+.1f}%p</div>
            </td>
            <td bgcolor="{p['row2']}" style="background-color: {p['row2']}; width: 34%; padding: 14px 10px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 12px; color: {p['body']}; font-weight: 700;">⚖️ 무승부</div>
                <div style="font-size: 22px; font-weight: 900; color: {p['gold']}; margin-top: 4px;">{sim['dr_pct']}%</div>
                <div style="font-size: 11.5px; color: {p['body']};">부상 반영 변화: {dd:+.1f}%p</div>
            </td>
            <td bgcolor="{p['row2']}" style="background-color: {p['row2']}; width: 33%; padding: 14px 10px; text-align: center; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 12px; color: {p['body']}; font-weight: 700;">🚗 {prev['away']} 승</div>
                <div style="font-size: 22px; font-weight: 900; color: {p['red']}; margin-top: 4px;">{sim['aw_pct']}%</div>
                <div style="font-size: 11.5px; color: {p['body']};">부상 반영 변화: {da:+.1f}%p</div>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 13px 18px; font-size: 13.5px; color: {p['body']}; line-height: 1.9; border-bottom: 1px solid {p['bd']}; text-align: left;">
                <b style="color: {p['gold']};">🎲 최다 출현 예상 스코어 TOP 5:</b> {top5_str}<br>
                <b style="color: {p['green']};">🎯 승무패 + 언오버 복합 시나리오 TOP 3:</b> {combo_str}<br>
                <b style="color: {p['txt']};">⚽ 득점·기준점 시뮬레이션:</b> {prev['ou_line']} 오버 <b style="color: {p['green']};">{sim['ov_pct']}%</b> / 언더 {sim['un_pct']}% · 양팀득점(BTTS) <b style="color: {p['txt']};">{sim['btts_pct']}%</b> · 핸디({format_hc_label(prev['hc_line'])}) 홈 적중 <b style="color: {p['blue']};">{sim['hc_w_pct']}%</b><br>
                <b style="color: {p['txt']};">🔥 팀별 개별 득점 확률:</b> 홈 {prev['home']} <b style="color: {p['blue']};">1골↑ {sim.get('h_1g_pct', 0)}% · 2골↑ {sim['h_2g_pct']}%</b> &nbsp;|&nbsp; 원정 {prev['away']} <b style="color: {p['red']};">1골↑ {sim.get('a_1g_pct', 0)}% · 2골↑ {sim['a_2g_pct']}%</b>
            </td>
        </tr>
        <tr>
            <th colspan="3" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 16px; font-size: 13.5px; color: {p['sec_fg']}; text-align: left; border-bottom: 1px solid {p['bd']};">
                🏥 시뮬레이션에 반영된 양 팀 결장자 공백 영향도
            </th>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 12px 18px; font-size: 12.5px; color: {p['body']}; line-height: 1.8; border-bottom: 1px solid {p['bd']}; text-align: left;">
                <div style="font-weight: 800; color: {p['blue']}; margin-bottom: 4px;">🏠 {prev['home']} — {sim['h_inj']['summary']}</div>
                {_inj_list_html(sim['h_inj'])}
                <div style="font-weight: 800; color: {p['red']}; margin-top: 10px; margin-bottom: 4px;">🚗 {prev['away']} — {sim['a_inj']['summary']}</div>
                {_inj_list_html(sim['a_inj'])}
            </td>
        </tr>
        {_disclaimer_tr(3, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def _strip_disclaimer_tr_t8(html_str):
    """통합 복사 시 개별 카드 하단의 중복 면책 조항 행(<tr>) 제거"""
    return re.sub(
        r'<tr\b[^>]*>(?:(?!<tr\b)[\s\S])*?⚖️\s*이용 안내 및 법적 면책 조항[\s\S]*?</tr>',
        '',
        str(html_str),
        flags=re.IGNORECASE
    )


def _standalone_disclaimer_html_t8(theme_mode="dark"):
    """통합 복사 맨 하단에 1회만 부착되는 단일 테이블 법적 면책 조항"""
    return build_disclaimer_table(theme_mode)


def _calc_team_stability_grade(ms):
    """경기별 득실차·xGD 표준편차 기반 팀 경기력 변동성 등급 산출 (객관적 표현)"""
    if len(ms) < 3:
        return "표본 누적 중", 0.0
    gd_std = float(np.std([m["gf"] - m["ga"] for m in ms]))
    xgd_std = float(np.std([m["xg"] - m["xga"] for m in ms]))
    vol_idx = round((gd_std * 0.6 + xgd_std * 0.4), 2)
    if vol_idx <= 1.15:
        return "🛡️ 안정형 (낮은 변동성)", vol_idx
    if vol_idx <= 1.65:
        return "⚖️ 보통 (표준 기복)", vol_idx
    return "🎢 고변동성 (기복 주의)", vol_idx


def _generate_match_grouped_scouting_summary_html(match_pairs, season_label, theme_mode="dark", custom_title=None, include_disclaimer=True):
    """[서브탭 3] 경기별(홈 vs 원정)로 묶인 팀 종합 스카우팅 요약표"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff", "wrap_bd": "#334155" if is_dark else "#1e293b",
        "hdr_bg": "#1e293b" if is_dark else "#e2e8f0", "hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "grp_bg": "#162032" if is_dark else "#f1f5f9", "grp_fg": "#fbbf24" if is_dark else "#1e3a8a",
        "row1": "#111827" if is_dark else "#ffffff", "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0", "txt": "#f8fafc" if is_dark else "#0f172a",
        "blue": "#38bdf8" if is_dark else "#1d4ed8", "green": "#34d399" if is_dark else "#047857",
        "red": "#fb7185" if is_dark else "#e11d48",
    }

    title_txt = custom_title or f"이번 라운드 경기별 팀 종합 스카우팅 한눈에 보기 ({len(match_pairs)}경기)"
    rows_html = ""
    for m_idx, mp in enumerate(match_pairs, 1):
        dt_str = f" · {mp['date']}" if mp.get("date") and mp["date"] != "-" else ""
        rows_html += f"""
        <tr>
            <td colspan="7" bgcolor="{p['grp_bg']}" style="background-color: {p['grp_bg']}; padding: 7px 12px; font-size: 12px; font-weight: 800; color: {p['grp_fg']}; text-align: left; border-top: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                ⚽ MATCH {m_idx} &nbsp;|&nbsp; [{mp['league']}{dt_str}] {mp['home']} (홈) vs {mp['away']} (원정)
            </td>
        </tr>
        """
        for side_lbl, side_fg, r in [("🏠 홈", p["blue"], mp.get("h_rpt")), ("🚗 원정", p["red"], mp.get("a_rpt"))]:
            bg = p["row1"] if side_lbl.startswith("🏠") else p["row2"]
            if not r:
                t_nm = mp["home"] if side_lbl.startswith("🏠") else mp["away"]
                rows_html += f"""
                <tr>
                    <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 11.5px; font-weight: 800; color: {side_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{side_lbl}</td>
                    <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 8px; font-size: 13px; font-weight: 800; color: {p['txt']}; text-align: left; border-bottom: 1px solid {p['bd']};">{t_nm}</td>
                    <td colspan="5" bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12px; color: #94a3b8; text-align: center; border-bottom: 1px solid {p['bd']};">시즌 경기 기록 없음</td>
                </tr>
                """
                continue

            roi_fg = p["green"] if r["roi_pct"] >= 0 else p["red"]
            xgd_fg = p["blue"] if r["xgd"] >= 0 else p["red"]
            r5_str = "".join(r["recent5_list"])
            rows_html += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 11.5px; font-weight: 800; color: {side_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{side_lbl}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 8px; font-size: 13px; font-weight: 800; color: {p['txt']}; text-align: left; border-bottom: 1px solid {p['bd']};">{r['team']} <span style="font-size: 11px; color: #94a3b8;">({r['total_n']}전)</span></td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12.5px; text-align: center; border-bottom: 1px solid {p['bd']};"><span style="background-color: {r['grade_color']}; color: #0f172a; font-weight: 900; padding: 2px 7px; border-radius: 5px;">{r['grade']} ({r['radar_avg']})</span></td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12px; color: {p['txt']}; font-weight: 700; text-align: center; border-bottom: 1px solid {p['bd']};">{r['w']}승{r['d']}무{r['l']}패 ({r['win_pct']}%)</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12px; font-weight: 700; color: {p['txt']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r5_str}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12.5px; font-weight: 800; color: {xgd_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['xgd']:+.2f}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12.5px; font-weight: 800; color: {roi_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['roi_pct']:+.1f}%</td>
            </tr>
            """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="7" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">📋 MATCHUP TEAM SCOUTING SUMMARY ({season_label})</div>
                <div style="font-size: 20px; font-weight: 800; color: #ffffff;">{title_txt}</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">구분</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['hdr_fg']}; text-align: left;">팀명 (경기)</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">등급 (지수)</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">전적 (승률)</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">최근 5전</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">xGD</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">승 ROI</th>
        </tr>
        {rows_html}
        {_disclaimer_tr(7, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def _generate_batch_preview_summary_html(batch_prevs, theme_mode="dark", include_disclaimer=True):
    """[서브탭 4 라운드스캔 일괄 복사] 전체 경기 1:1 프리뷰 & 시뮬레이션 통합 요약표"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff", "wrap_bd": "#334155" if is_dark else "#1e293b",
        "hdr_bg": "#1e293b" if is_dark else "#e2e8f0", "hdr_fg": "#38bdf8" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff", "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0", "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155", "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "green": "#34d399" if is_dark else "#047857", "gold": "#fbbf24" if is_dark else "#d97706",
    }
    rows_html = ""
    for i, item in enumerate(batch_prevs, 1):
        pv, sm = item["prev"], item["sim"]
        bg = p["row1"] if i % 2 == 1 else p["row2"]
        top_sc = sm["top5_scores"][0]
        inj_cnt = sm["h_inj"]["count"] + sm["a_inj"]["count"]
        inj_txt = f"홈 {sm['h_inj']['count']}명 / 원 {sm['a_inj']['count']}명" if inj_cnt > 0 else "정상 전력"
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 9px 6px; font-size: 12px; color: {p['body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{pv['league']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 9px 8px; font-size: 13px; font-weight: 800; color: {p['txt']}; text-align: left; border-bottom: 1px solid {p['bd']};">{pv['home']} vs {pv['away']}<br><span style="font-size: 11px; color: #94a3b8;">홈({pv['h_grade']}) vs 원정({pv['a_grade']}) · 결장 {inj_txt}</span></td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 9px 6px; font-size: 12.5px; color: {p['txt']}; text-align: center; border-bottom: 1px solid {p['bd']};"><b style="color: {p['gold']};">{top_sc[0]} ({top_sc[1]}%)</b><br><span style="font-size: 11px; color: {p['body']};">승{sm['hw_pct']}% / 무{sm['dr_pct']}% / 패{sm['aw_pct']}%</span></td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 9px 6px; font-size: 12px; color: {p['green']}; font-weight: 700; text-align: left; border-bottom: 1px solid {p['bd']};">{pv['main_pick']}<br><span style="font-size: 11px; color: {p['blue']}; font-weight: 600;">득점경향: {pv['sub_pick']}</span></td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="4" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">⚔️ ROUND SCAN 1:1 PREVIEW &amp; SIMULATION SUMMARY</div>
                <div style="font-size: 20px; font-weight: 800; color: #ffffff;">이번 라운드 전체 경기 1:1 프리뷰 &amp; 부상자 반영 시뮬레이션 ({len(batch_prevs)}경기)</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">리그</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['hdr_fg']}; text-align: left;">대진 &amp; 등급·결장</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['hdr_fg']}; text-align: center;">시뮬 예상스코어 &amp; 승무패</th>
            <th bgcolor="{p['hdr_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['hdr_fg']}; text-align: left;">데이터 우세 방향 &amp; 득점경향</th>
        </tr>
        {rows_html}
        {_disclaimer_tr(4, is_dark=is_dark, include_disclaimer=include_disclaimer)}
    </table>
    """


def _compute_single_team_scouting_report(
    df_filtered, df_stats, sel_team, sel_season, league_label,
    bm_lookup, ov_lookup, logo_map, hc_lines_used, sel_ou_line,
    compare_team=None, use_transparent_logo=True, ov_total_bms=10
):
    """단일 팀 종합 스카우팅 리포트 생성 (소속 리그 기준 순위 버그 수정 + 날짜 컬럼 자동 대응)"""
    raw_logo_url = _get_team_logo_url(logo_map, sel_team)
    logo_src = _make_transparent_logo_data_uri(raw_logo_url) if (raw_logo_url and use_transparent_logo) else raw_logo_url

    # [버그 수정] 해당 팀의 주 소속 리그만 필터링해 리그 순위·리그 평균 득실 산출 (전체 138팀 혼입 방지)
    df_rank_scope = df_filtered
    if "리그명" in df_filtered.columns:
        team_rows = df_filtered[
            (df_filtered["홈팀"].astype(str).str.strip() == sel_team)
            | (df_filtered["원정팀"].astype(str).str.strip() == sel_team)
        ]
        team_lgs = [
            str(x).strip() for x in team_rows["리그명"].dropna().tolist()
            if str(x).strip() and not _is_international_league(x)
        ]
        if not team_lgs:
            team_lgs = [str(x).strip() for x in team_rows["리그명"].dropna().tolist() if str(x).strip()]
        if team_lgs:
            primary_lg = Counter(team_lgs).most_common(1)[0][0]
            sub_lg_df = df_filtered[df_filtered["리그명"].astype(str).str.strip() == primary_lg]
            if not sub_lg_df.empty:
                df_rank_scope = sub_lg_df

    team_league_agg = {}
    all_gf_pool, all_ga_pool = [], []
    for _, r in df_rank_scope.iterrows():
        hm, aw = str(r.get("홈팀", "")).strip(), str(r.get("원정팀", "")).strip()
        if not hm or not aw:
            continue
        hg = _to_float(r.get("전반득점_홈")) + _to_float(r.get("후반득점_홈"))
        ag = _to_float(r.get("전반득점_원")) + _to_float(r.get("후반득점_원"))
        h_xg, a_xg = _to_float(r.get("xG_홈")), _to_float(r.get("xG_원"))
        all_gf_pool.extend([hg, ag])
        all_ga_pool.extend([ag, hg])
        for t_name, gf, ga, xg in [(hm, hg, ag, h_xg), (aw, ag, hg, a_xg)]:
            team_league_agg.setdefault(t_name, {"gf": [], "ga": [], "xg": []})
            team_league_agg[t_name]["gf"].append(gf)
            team_league_agg[t_name]["ga"].append(ga)
            team_league_agg[t_name]["xg"].append(xg)

    lg_avg_gf = float(np.mean(all_gf_pool)) if all_gf_pool else 1.35
    lg_avg_ga = float(np.mean(all_ga_pool)) if all_ga_pool else 1.35

    def _get_rank_str(metric_key, ascending=False):
        avgs = [(tn, float(np.mean(v[metric_key]))) for tn, v in team_league_agg.items() if v[metric_key]]
        if not avgs:
            return "-"
        avgs.sort(key=lambda x: x[1], reverse=not ascending)
        for idx_r, (tn, _) in enumerate(avgs, 1):
            if tn == sel_team:
                return f"{idx_r}위/{len(avgs)}팀"
        return "-"

    matches = []
    for _, r in df_filtered.iterrows():
        hm, aw = str(r.get("홈팀", "")).strip(), str(r.get("원정팀", "")).strip()
        if hm != sel_team and aw != sel_team:
            continue
        is_home = (hm == sel_team)
        sn, dt = str(r.get("시즌", "")).strip(), _get_row_date(r, "-")
        ndt = _norm_date(dt)

        gf_1h = _to_float(r.get("전반득점_홈" if is_home else "전반득점_원"))
        gf_2h = _to_float(r.get("후반득점_홈" if is_home else "후반득점_원"))
        ga_1h = _to_float(r.get("전반득점_원" if is_home else "전반득점_홈"))
        ga_2h = _to_float(r.get("후반득점_원" if is_home else "후반득점_홈"))
        gf, ga = gf_1h + gf_2h, ga_1h + ga_2h

        xg = _to_float(r.get("xG_홈" if is_home else "xG_원"))
        xga = _to_float(r.get("xG_원" if is_home else "xG_홈"))
        shots = _to_float(r.get("슈팅_홈" if is_home else "슈팅_원"))
        opp_shots = _to_float(r.get("슈팅_원" if is_home else "슈팅_홈"))
        sot = _to_float(r.get("유효슈팅_홈" if is_home else "유효슈팅_원"))
        opp_sot = _to_float(r.get("유효슈팅_원" if is_home else "유효슈팅_홈"))
        poss = _to_float(r.get("점유율_홈" if is_home else "점유율_원"))
        pass_pct = _to_float(r.get("패스성공률_홈" if is_home else "패스성공률_원"))
        yc = _to_float(r.get("경고_홈" if is_home else "경고_원"))
        opp_yc = _to_float(r.get("경고_원" if is_home else "경고_홈"))
        rc = _to_float(r.get("퇴장_홈" if is_home else "퇴장_원"))
        my_tac = str(r.get("전술_홈" if is_home else "전술_원", "")).strip()
        opp_tac = str(r.get("전술_원" if is_home else "전술_홈", "")).strip()

        res = "승" if gf > ga else ("무" if gf == ga else "패")
        ht_res = "승" if gf_1h > ga_1h else ("무" if gf_1h == ga_1h else "패")

        bm_odds = _lookup_odds(bm_lookup, ndt, sn, hm, aw)
        ov_odds = _lookup_odds(ov_lookup, ndt, sn, hm, aw)

        team_bm_odd = (bm_odds[0] if is_home else bm_odds[2]) if bm_odds else 0.0
        draw_bm_odd = bm_odds[1] if bm_odds else 0.0
        opp_bm_odd = (bm_odds[2] if is_home else bm_odds[0]) if bm_odds else 0.0
        is_fav = (team_bm_odd > 0 and opp_bm_odd > 0 and team_bm_odd < opp_bm_odd)
        is_dog = (team_bm_odd > 0 and opp_bm_odd > 0 and team_bm_odd > opp_bm_odd)

        bm_react, ov_std = None, -1.0
        if bm_odds and ov_odds:
            bm_inv = (1 / bm_odds[0]) + (1 / bm_odds[1]) + (1 / bm_odds[2])
            ov_inv = (1 / ov_odds[0]) + (1 / ov_odds[1]) + (1 / ov_odds[2])
            if bm_inv > 0 and ov_inv > 0:
                bm_prob = (1 / team_bm_odd) / bm_inv
                ov_team_odd = ov_odds[0] if is_home else ov_odds[2]
                ov_prob = (1 / ov_team_odd) / ov_inv
                bm_react = "tight" if bm_prob > ov_prob else "value"
        if ov_odds:
            ov_std = ov_odds[3] if is_home else ov_odds[4]

        matches.append({
            "sort_k": ndt, "date": dt, "is_home": is_home, "opp": aw if is_home else hm,
            "gf_1h": gf_1h, "gf_2h": gf_2h, "ga_1h": ga_1h, "ga_2h": ga_2h,
            "gf": gf, "ga": ga, "xg": xg, "xga": xga,
            "shots": shots, "opp_shots": opp_shots, "sot": sot, "opp_sot": opp_sot,
            "poss": poss, "pass_pct": pass_pct, "yc": yc, "opp_yc": opp_yc, "rc": rc,
            "my_tac": my_tac, "opp_tac": opp_tac, "res": res, "ht_res": ht_res,
            "team_bm_odd": team_bm_odd, "draw_bm_odd": draw_bm_odd,
            "is_fav": is_fav, "is_dog": is_dog, "bm_react": bm_react, "ov_std": ov_std
        })

    matches.sort(key=lambda x: x["sort_k"])
    total_n = len(matches)
    if total_n == 0:
        return None

    r10 = matches[-10:]
    recent10_xgd = [round(m["xg"] - m["xga"], 2) for m in r10]
    recent10_res = [m["res"] for m in r10]

    w = sum(1 for m in matches if m["res"] == "승")
    d = sum(1 for m in matches if m["res"] == "무")
    l = total_n - w - d
    win_pct, draw_pct = round((w / total_n) * 100, 1), round((d / total_n) * 100, 1)
    pts = w * 3 + d
    xpts = round(sum(_poisson_xpts(m["xg"], m["xga"]) for m in matches), 1)
    pts_diff = round(pts - xpts, 1)

    def _split_stats(sub):
        n = len(sub)
        if n == 0:
            return 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        sw = sum(1 for m in sub if m["res"] == "승")
        sd = sum(1 for m in sub if m["res"] == "무")
        sl = n - sw - sd
        pos_vals = [m["poss"] for m in sub if m["poss"] > 0]
        return (
            n, sw, sd, sl, round((sw / n) * 100, 1),
            round(float(np.mean([m["gf"] for m in sub])), 2),
            round(float(np.mean([m["ga"] for m in sub])), 2),
            round(float(np.mean([m["xg"] for m in sub])), 2),
            round(float(np.mean([m["xga"] for m in sub])), 2),
            round(float(np.mean(pos_vals)), 1) if pos_vals else 0.0,
            round((sum(1 for m in sub if (m["gf"] + m["ga"]) > sel_ou_line) / n) * 100, 1),
            round((sw * 3 + sd) / n, 2)
        )

    h_n, hw, hd, hl, h_win_pct, h_gf, h_ga, h_xg, h_xga, h_poss, h_ov_pct, h_ppg = _split_stats([m for m in matches if m["is_home"]])
    a_n, aw, ad, al, a_win_pct, a_gf, a_ga, a_xg, a_xga, a_poss, a_ov_pct, a_ppg = _split_stats([m for m in matches if not m["is_home"]])
    ha_gap_label = ("🏠 홈 강세형" if (h_ppg - a_ppg >= 0.8) else ("🚗 원정 강세형" if (a_ppg - h_ppg >= 0.8) else "⚖️ 홈/원정 균형형")) if (h_n >= 2 and a_n >= 2) else "홈/원정 표본 누적 중"

    recent5_list = [m["res"] for m in matches[-5:]]
    last_res = matches[-1]["res"]
    streak_cnt = 0
    for m in reversed(matches):
        if m["res"] == last_res: streak_cnt += 1
        else: break
    if last_res == "승" and streak_cnt >= 2: streak_text = f"🔥 최근 {streak_cnt}연승 중"
    elif last_res == "패" and streak_cnt >= 2: streak_text = f"❄️ 최근 {streak_cnt}연패 중"
    else:
        unbeaten = 0
        for m in reversed(matches):
            if m["res"] != "패": unbeaten += 1
            else: break
        streak_text = f"🛡️ 최근 {unbeaten}경기 무패" if unbeaten >= 3 else f"최근 경기: {last_res}"

    avg_gf, avg_ga = round(float(np.mean([m["gf"] for m in matches])), 2), round(float(np.mean([m["ga"] for m in matches])), 2)
    avg_xg, avg_xga = round(float(np.mean([m["xg"] for m in matches])), 2), round(float(np.mean([m["xga"] for m in matches])), 2)
    xg_diff, xga_diff, xgd = round(avg_gf - avg_xg, 2), round(avg_ga - avg_xga, 2), round(avg_xg - avg_xga, 2)
    sot_margin = round(float(np.mean([m["sot"] - m["opp_sot"] for m in matches])), 1)

    stability_label, stability_vol = _calc_team_stability_grade(matches)
    rel_gf_pct = round(((avg_gf - lg_avg_gf) / max(0.1, lg_avg_gf)) * 100, 1)
    rel_ga_pct = round(((avg_ga - lg_avg_ga) / max(0.1, lg_avg_ga)) * 100, 1)
    rel_league_note = f"득점 {rel_gf_pct:+.1f}% · 실점 {rel_ga_pct:+.1f}% (리그 평균 {lg_avg_gf:.2f}골 기준)"

    cs_pct = round((sum(1 for m in matches if m["ga"] == 0) / total_n) * 100, 1)
    gf2_pct = round((sum(1 for m in matches if m["gf"] >= 2) / total_n) * 100, 1)
    ga2_pct = round((sum(1 for m in matches if m["ga"] >= 2) / total_n) * 100, 1)

    tot_shots, tot_opp_shots = sum(m["shots"] for m in matches), sum(m["opp_shots"] for m in matches)
    tot_sot, tot_opp_sot = sum(m["sot"] for m in matches), sum(m["opp_sot"] for m in matches)
    tot_gf, tot_ga, tot_xg, tot_xga = sum(m["gf"] for m in matches), sum(m["ga"] for m in matches), sum(m["xg"] for m in matches), sum(m["xga"] for m in matches)

    xg_per_shot = round(tot_xg / tot_shots, 3) if tot_shots > 0 else 0.0
    xga_per_shot = round(tot_xga / tot_opp_shots, 3) if tot_opp_shots > 0 else 0.0
    shot_acc_pct = round((tot_sot / tot_shots) * 100, 1) if tot_shots > 0 else 0.0
    sot_conv_pct = round((tot_gf / tot_sot) * 100, 1) if tot_sot > 0 else 0.0
    gk_save_pct = round(max(0.0, (tot_opp_sot - tot_ga) / tot_opp_sot) * 100, 1) if tot_opp_sot > 0 else 0.0

    fh_score_pct = round((sum(1 for m in matches if m["gf_1h"] > 0) / total_n) * 100, 1)
    fh_cs_pct = round((sum(1 for m in matches if m["ga_1h"] == 0) / total_n) * 100, 1)
    sh_gd_avg = round(float(np.mean([m["gf_2h"] - m["ga_2h"] for m in matches])), 2)
    sh_ga_share = round((sum(m["ga_2h"] for m in matches) / tot_ga) * 100, 1) if tot_ga > 0 else 0.0

    ht_leads = [m for m in matches if m["gf_1h"] > m["ga_1h"]]
    ht_lead_w = sum(1 for m in ht_leads if m["res"] == "승")
    ht_lead_win_pct = round((ht_lead_w / len(ht_leads)) * 100, 1) if ht_leads else 0.0
    ht_lead_str = f"{ht_lead_w}/{len(ht_leads)}경기"

    ht_draws = [m for m in matches if m["gf_1h"] == m["ga_1h"]]
    ht_draw_n = len(ht_draws)
    ht_draw_w = round((sum(1 for m in ht_draws if m["res"] == "승") / ht_draw_n) * 100, 1) if ht_draw_n else 0.0
    ht_draw_d = round((sum(1 for m in ht_draws if m["res"] == "무") / ht_draw_n) * 100, 1) if ht_draw_n else 0.0
    ht_draw_l = round((sum(1 for m in ht_draws if m["res"] == "패") / ht_draw_n) * 100, 1) if ht_draw_n else 0.0

    ht_trails = [m for m in matches if m["gf_1h"] < m["ga_1h"]]
    ht_trail_pts = sum(1 for m in ht_trails if m["res"] in ("승", "무"))
    ht_trail_pts_pct = round((ht_trail_pts / len(ht_trails)) * 100, 1) if ht_trails else 0.0
    ht_trail_str = f"{ht_trail_pts}/{len(ht_trails)}경기"

    top_htft = [(k, round((v / total_n) * 100, 1)) for k, v in Counter(f"전반{m['ht_res']}→최종{m['res']}" for m in matches).most_common(3)]
    after_win = [matches[i] for i in range(1, total_n) if matches[i - 1]["res"] == "승"]
    after_win_pct = f"{round((sum(1 for m in after_win if m['res'] == '승') / len(after_win)) * 100, 1)}% ({len(after_win)}전)" if after_win else "-"
    after_loss = [matches[i] for i in range(1, total_n) if matches[i - 1]["res"] == "패"]
    bounce_win_pct = f"{round((sum(1 for m in after_loss if m['res'] == '승') / len(after_loss)) * 100, 1)}% ({len(after_loss)}전)" if after_loss else "-"
    bounce_unb_pct = f"{round((sum(1 for m in after_loss if m['res'] != '패') / len(after_loss)) * 100, 1)}%" if after_loss else "-"

    sel_ov_pct = round((sum(1 for m in matches if (m["gf"] + m["ga"]) > sel_ou_line) / total_n) * 100, 1)
    sel_un_pct = round(100.0 - sel_ov_pct, 1)
    ov15_pct = round((sum(1 for m in matches if (m["gf"] + m["ga"]) > 1.5) / total_n) * 100, 1)
    ov25_pct = round((sum(1 for m in matches if (m["gf"] + m["ga"]) > 2.5) / total_n) * 100, 1)
    ov35_pct = round((sum(1 for m in matches if (m["gf"] + m["ga"]) > 3.5) / total_n) * 100, 1)
    btts_pct = round((sum(1 for m in matches if m["gf"] > 0 and m["ga"] > 0) / total_n) * 100, 1)
    top_scores = Counter(f"{int(m['gf'])}:{int(m['ga'])}" for m in matches).most_common(3)
    low_draw_cnt = sum(1 for m in matches if (m["gf"] == 0 and m["ga"] == 0) or (m["gf"] == 1 and m["ga"] == 1))

    hc_stats = []
    for hc_v in hc_lines_used:
        hw_c = sum(1 for m in matches if (m["gf"] + hc_v) > m["ga"])
        hd_c = sum(1 for m in matches if (m["gf"] + hc_v) == m["ga"])
        hl_c = total_n - hw_c - hd_c
        hc_stats.append({"label": format_hc_label(hc_v), "w_pct": round((hw_c / total_n) * 100, 1), "d_pct": round((hd_c / total_n) * 100, 1), "l_pct": round((hl_c / total_n) * 100, 1)})

    bm_valid = [m for m in matches if m["team_bm_odd"] >= 1.01]
    roi_pct = round(((sum(m["team_bm_odd"] for m in bm_valid if m["res"] == "승") - len(bm_valid)) / len(bm_valid)) * 100, 1) if bm_valid else 0.0
    draw_roi_pct = round(((sum(m["draw_bm_odd"] for m in bm_valid if m["res"] == "무") - len(bm_valid)) / len(bm_valid)) * 100, 1) if bm_valid else 0.0

    fav_ms = [m for m in bm_valid if m["is_fav"]]
    fav_win_pct = round((sum(1 for m in fav_ms if m["res"] == "승") / len(fav_ms)) * 100, 1) if fav_ms else 0.0
    fav_m1_pct = f"{round((sum(1 for m in fav_ms if (m['gf'] - m['ga']) >= 2) / len(fav_ms)) * 100, 1)}% ({len(fav_ms)}전)" if fav_ms else "-"
    super_fav = [m for m in bm_valid if m["team_bm_odd"] <= 1.50]
    trap_pct = f"{round((sum(1 for m in super_fav if m['res'] != '승') / len(super_fav)) * 100, 1)}% ({len(super_fav)}전)" if super_fav else "-"
    dog_ms = [m for m in bm_valid if m["is_dog"]]
    dog_pts_pct = round((sum(1 for m in dog_ms if m["res"] in ("승", "무")) / len(dog_ms)) * 100, 1) if dog_ms else 0.0

    def _tier_stat(sub_list):
        if not sub_list: return "-", "0전"
        tw = sum(1 for x in sub_list if x["res"] == "승")
        td = sum(1 for x in sub_list if x["res"] == "무")
        tl = len(sub_list) - tw - td
        return f"{round((tw / len(sub_list)) * 100, 1)}%", f"{tw}승{td}무{tl}패"

    vs_weak_pct, vs_weak_rec = _tier_stat([m for m in bm_valid if m["team_bm_odd"] <= 1.7])
    vs_mid_pct, vs_mid_rec = _tier_stat([m for m in bm_valid if 1.7 < m["team_bm_odd"] <= 2.8])
    vs_strong_pct, vs_strong_rec = _tier_stat([m for m in bm_valid if m["team_bm_odd"] > 2.8])

    tight_ms, value_ms = [m for m in matches if m["bm_react"] == "tight"], [m for m in matches if m["bm_react"] == "value"]
    bm_tight_pct = f"{round((sum(1 for m in tight_ms if m['res'] == '승') / len(tight_ms)) * 100, 1)}% ({len(tight_ms)}전)" if tight_ms else "-"
    bm_value_pct = f"{round((sum(1 for m in value_ms if m['res'] == '승') / len(value_ms)) * 100, 1)}% ({len(value_ms)}전)" if value_ms else "-"

    std_ms = [m for m in matches if m["ov_std"] >= 0]
    if len(std_ms) >= 2:
        med_std = float(np.median([m["ov_std"] for m in std_ms]))
        cons_ms, div_ms = [m for m in std_ms if m["ov_std"] <= med_std], [m for m in std_ms if m["ov_std"] > med_std]
        ov_cons_pct = f"{round((sum(1 for m in cons_ms if m['res'] == '승') / len(cons_ms)) * 100, 1)}% ({len(cons_ms)}전)" if cons_ms else "-"
        ov_div_pct = f"{round((sum(1 for m in div_ms if m['res'] == '승') / len(div_ms)) * 100, 1)}% ({len(div_ms)}전)" if div_ms else "-"
    else:
        ov_cons_pct, ov_div_pct = "-", "-"

    tac_groups = {}
    for m in matches:
        if m["my_tac"]:
            tac_groups.setdefault(m["my_tac"], []).append(m["res"])
    tac_total_valid = sum(len(v) for v in tac_groups.values())
    top_tactics = sorted([{"tac": k, "cnt": len(v), "win_pct": round((sum(1 for x in v if x == "승") / len(v)) * 100, 1)} for k, v in tac_groups.items()], key=lambda x: x["cnt"], reverse=True)[:3]
    tac_cnt = len(tac_groups)
    main_tac_pct = round((top_tactics[0]["cnt"] / tac_total_valid) * 100, 1) if (top_tactics and tac_total_valid > 0) else 0.0

    pos_all, pas_all = [m["poss"] for m in matches if m["poss"] > 0], [m["pass_pct"] for m in matches if m["pass_pct"] > 0]
    avg_poss = round(float(np.mean(pos_all)), 1) if pos_all else 0.0
    avg_pass = round(float(np.mean(pas_all)), 1) if pas_all else 0.0
    avg_yc, opp_avg_yc, tot_rc = round(float(np.mean([m["yc"] for m in matches])), 2), round(float(np.mean([m["opp_yc"] for m in matches])), 2), int(sum(m["rc"] for m in matches))

    pos_hi, pos_lo = [m for m in matches if m["poss"] >= 55], [m for m in matches if 0 < m["poss"] <= 45]
    pos_high_str = f"{round((sum(1 for m in pos_hi if m['res'] == '승') / len(pos_hi)) * 100, 1)}% ({len(pos_hi)}전)" if pos_hi else "-"
    pos_low_str = f"{round((sum(1 for m in pos_lo if m['res'] == '승') / len(pos_lo)) * 100, 1)}% ({len(pos_lo)}전)" if pos_lo else "-"

    high_g, low_g = [m for m in matches if (m["gf"] + m["ga"]) >= 3], [m for m in matches if (m["gf"] + m["ga"]) <= 2]
    high_g_win = f"{round((sum(1 for m in high_g if m['res'] == '승') / len(high_g)) * 100, 1)}% ({len(high_g)}전)" if high_g else "-"
    low_g_win = f"{round((sum(1 for m in low_g if m['res'] == '승') / len(low_g)) * 100, 1)}% ({len(low_g)}전)" if low_g else "-"
    tight_g_pct = round((sum(1 for m in matches if abs(m["gf"] - m["ga"]) <= 1) / total_n) * 100, 1)
    wild_g_pct = round((sum(1 for m in matches if (m["gf"] + m["ga"]) >= 4) / total_n) * 100, 1)

    vs_3b, vs_4b = [m for m in matches if m["opp_tac"].startswith("3")], [m for m in matches if m["opp_tac"].startswith("4")]
    vs_3b_str = f"승률 {round((sum(1 for m in vs_3b if m['res'] == '승') / len(vs_3b)) * 100, 1)}% ({len(vs_3b)}전)" if vs_3b else "-"
    vs_4b_str = f"승률 {round((sum(1 for m in vs_4b if m['res'] == '승') / len(vs_4b)) * 100, 1)}% ({len(vs_4b)}전)" if vs_4b else "-"

    r5 = matches[-5:]
    r5_gf, r5_xg = round(float(np.mean([m["gf"] for m in r5])), 2), round(float(np.mean([m["xg"] for m in r5])), 2)

    radar_scores = _compute_radar_scores_for_team(df_filtered, sel_team, bm_lookup)
    compare_radar_scores = _compute_radar_scores_for_team(df_filtered, compare_team, bm_lookup) if compare_team else None
    h2h_summary = _compute_h2h_summary(df_stats, sel_team, compare_team) if compare_team else ""
    radar_avg = round(float(np.mean(radar_scores)), 1)
    grade, grade_color = _calc_grade(radar_avg)

    tags = []
    if win_pct >= 60: tags.append("#상위권강호")
    if h_ppg - a_ppg >= 0.8 and h_n >= 2: tags.append("#홈강세")
    if a_ppg - h_ppg >= 0.8 and a_n >= 2: tags.append("#원정강세")
    if sel_ov_pct >= 60: tags.append(f"#{sel_ou_line}오버형")
    elif sel_ov_pct <= 40: tags.append(f"#{sel_ou_line}언더형")
    if xg_diff >= 0.25: tags.append("#골결정력우수")
    if xga_diff <= -0.25: tags.append("#수비안정")
    if fav_win_pct >= 75 and len(fav_ms) >= 3: tags.append("#정배안정")
    if roi_pct >= 15 and len(bm_valid) >= 3: tags.append("#ROI우수")
    if not tags: tags.append("#밸런스형")

    return {
        "season": sel_season, "league": league_label, "team": sel_team,
        "compare_team": compare_team, "h2h_summary": h2h_summary,
        "ov_total_bms": int(ov_total_bms),
        "radar_scores": radar_scores, "compare_radar_scores": compare_radar_scores,
        "radar_avg": radar_avg, "grade": grade, "grade_color": grade_color,
        "recent10_xgd": recent10_xgd, "recent10_res": recent10_res,
        "logo_src": logo_src, "logo_transparent": use_transparent_logo,
        "total_n": total_n, "w": w, "d": d, "l": l, "win_pct": win_pct, "draw_pct": draw_pct,
        "pts": pts, "xpts": xpts, "pts_diff": pts_diff,
        "h_n": h_n, "hw": hw, "hd": hd, "hl": hl, "h_win_pct": h_win_pct,
        "h_gf": h_gf, "h_ga": h_ga, "h_xg": h_xg, "h_xga": h_xga, "h_poss": h_poss, "h_ov_pct": h_ov_pct, "h_ppg": h_ppg,
        "a_n": a_n, "aw": aw, "ad": ad, "al": al, "a_win_pct": a_win_pct,
        "a_gf": a_gf, "a_ga": a_ga, "a_xg": a_xg, "a_xga": a_xga, "a_poss": a_poss, "a_ov_pct": a_ov_pct, "a_ppg": a_ppg,
        "ha_gap_label": ha_gap_label, "recent5_list": recent5_list, "recent5_detail": list(reversed(r5)),
        "streak_text": streak_text,
        "avg_gf": avg_gf, "avg_ga": avg_ga, "avg_xg": avg_xg, "avg_xga": avg_xga,
        "xg_diff": xg_diff, "xga_diff": xga_diff, "xgd": xgd, "sot_margin": sot_margin,
        "stability_label": stability_label, "stability_vol": stability_vol,
        "rel_gf_pct": rel_gf_pct, "rel_ga_pct": rel_ga_pct, "rel_league_note": rel_league_note,
        "cs_pct": cs_pct, "gf2_pct": gf2_pct, "ga2_pct": ga2_pct,
        "xg_per_shot": xg_per_shot, "xga_per_shot": xga_per_shot, "shot_acc_pct": shot_acc_pct,
        "sot_conv_pct": sot_conv_pct, "gk_save_pct": gk_save_pct,
        "rank_gf": _get_rank_str("gf", False), "rank_ga": _get_rank_str("ga", True), "rank_xg": _get_rank_str("xg", False),
        "fh_score_pct": fh_score_pct, "fh_cs_pct": fh_cs_pct, "sh_gd_avg": sh_gd_avg, "sh_ga_share": sh_ga_share,
        "ht_lead_win_pct": ht_lead_win_pct, "ht_lead_str": ht_lead_str,
        "ht_draw_n": ht_draw_n, "ht_draw_w": ht_draw_w, "ht_draw_d": ht_draw_d, "ht_draw_l": ht_draw_l,
        "ht_trail_pts_pct": ht_trail_pts_pct, "ht_trail_str": ht_trail_str, "top_htft": top_htft,
        "after_win_pct": after_win_pct, "bounce_win_pct": bounce_win_pct, "bounce_unb_pct": bounce_unb_pct,
        "sel_ou": sel_ou_line, "sel_ov_pct": sel_ov_pct, "sel_un_pct": sel_un_pct,
        "ov15_pct": ov15_pct, "ov25_pct": ov25_pct, "ov35_pct": ov35_pct,
        "btts_pct": btts_pct, "top_scores": top_scores, "low_draw_cnt": low_draw_cnt, "hc_stats": hc_stats,
        "bm_matched_n": len(bm_valid), "roi_pct": roi_pct, "draw_roi_pct": draw_roi_pct,
        "fav_win_pct": fav_win_pct, "fav_m1_pct": fav_m1_pct, "trap_pct": trap_pct, "dog_pts_pct": dog_pts_pct,
        "vs_weak_pct": vs_weak_pct, "vs_weak_rec": vs_weak_rec,
        "vs_mid_pct": vs_mid_pct, "vs_mid_rec": vs_mid_rec,
        "vs_strong_pct": vs_strong_pct, "vs_strong_rec": vs_strong_rec,
        "bm_tight_pct": bm_tight_pct, "bm_value_pct": bm_value_pct,
        "ov_cons_pct": ov_cons_pct, "ov_div_pct": ov_div_pct,
        "top_tactics": top_tactics, "tac_cnt": tac_cnt, "main_tac_pct": main_tac_pct,
        "avg_poss": avg_poss, "avg_pass": avg_pass, "avg_yc": avg_yc, "opp_avg_yc": opp_avg_yc, "tot_rc": tot_rc,
        "pos_high_str": pos_high_str, "pos_low_str": pos_low_str,
        "high_g_win": high_g_win, "low_g_win": low_g_win, "tight_g_pct": tight_g_pct, "wild_g_pct": wild_g_pct,
        "vs_3b_str": vs_3b_str, "vs_4b_str": vs_4b_str,
        "r5_gf": r5_gf, "r5_xg": r5_xg, "r5_gf_diff": round(r5_gf - avg_gf, 2), "r5_xg_diff": round(r5_xg - avg_xg, 2),
        "tags": tags
    }


def _build_blog_titles_and_tags(prev):
    """네이버 블로그/카페용 검색 최적화 제목 3안 & 해시태그 자동 생성"""
    hm, aw, lg = prev["home"], prev["away"], prev["league"]
    po = prev["poiss"]
    top_sc = po["top3_scores"][0][0]
    ev_tag = "배당·전력 교차 분석" if prev["ev_badges"] else f"예상 스코어 {top_sc}"

    titles = [
        f"[{lg}] {hm} vs {aw} 데이터 스카우팅 리포트 ({ev_tag})",
        f"{hm}({prev['h_grade']}등급) vs {aw}({prev['a_grade']}등급) 맞대결 프리뷰 — 동일배당(±0.03) & 시뮬레이션 총정리",
        f"{hm} vs {aw} 홈/원정 전력 비교 및 {prev['ou_line']} 언오버·핸디캡 통계 분석",
    ]
    clean_lg = re.sub(r"[^가-힣a-zA-Z0-9]", "", str(lg))
    clean_hm = re.sub(r"[^가-힣a-zA-Z0-9]", "", str(hm))
    clean_aw = re.sub(r"[^가-힣a-zA-Z0-9]", "", str(aw))
    tags = [
        f"#{clean_hm}", f"#{clean_aw}", f"#{clean_hm}vs{clean_aw}",
        f"#{clean_lg}" if clean_lg else "#해외축구",
        "#축구데이터분석", "#스카우팅리포트", "#동일배당분석", "#포아송시뮬레이션", "#스포츠통계"
    ]
    return titles, " ".join(tags)


def _build_matchup_preview_data(
    df_filtered, df_stats, home_team, away_team, bm_lookup, spreadsheet_id, overseas_bookmakers, logo_map,
    ou_line=2.5, hc_line=-1.0, bm_h=0.0, bm_d=0.0, bm_a=0.0, ov_odds_dict=None,
    league_label="전체", date_label="-", use_transparent_logo=True
):
    """1:1 매치 프리뷰 (+ 해외 평균 배당 · 동일배당 컨센서스 시그널 · 객관적 리포트 어조)"""
    if bm_h < 1.01 or bm_a < 1.01:
        bm_auto = _lookup_odds(bm_lookup, _norm_date(date_label), "", home_team, away_team)
        if bm_auto:
            bm_h, bm_d, bm_a = bm_auto[0], bm_auto[1], bm_auto[2]

    h_ms = _extract_team_matches(df_filtered, home_team, bm_lookup)
    a_ms = _extract_team_matches(df_filtered, away_team, bm_lookup)

    df_lg_ref = df_filtered
    if league_label and league_label not in ("전체", "-") and "리그명" in df_filtered.columns:
        sub_lg = df_filtered[df_filtered["리그명"].astype(str).str.strip() == str(league_label).strip()]
        if not sub_lg.empty:
            df_lg_ref = sub_lg
    lg_g_vals = []
    for _, r in df_lg_ref.iterrows():
        lg_g_vals.append(_to_float(r.get("전반득점_홈")) + _to_float(r.get("후반득점_홈")))
        lg_g_vals.append(_to_float(r.get("전반득점_원")) + _to_float(r.get("후반득점_원")))
    lg_avg_g = float(np.mean(lg_g_vals)) if lg_g_vals else 1.35

    def _calc_split(ms, want_home):
        sub = [m for m in ms if m["is_home"] == want_home] or ms
        n = len(sub)
        if n == 0:
            return {"n": 0, "win_pct": 0.0, "ppg": 0.0, "gf": 0.0, "ga": 0.0, "xg": 0.0, "xga": 0.0, "ov_pct": 0.0}
        sw = sum(1 for m in sub if m["res"] == "승")
        sd = sum(1 for m in sub if m["res"] == "무")
        return {
            "n": n, "win_pct": round((sw / n) * 100, 1), "ppg": round((sw * 3 + sd) / n, 2),
            "gf": round(float(np.mean([m["gf"] for m in sub])), 2),
            "ga": round(float(np.mean([m["ga"] for m in sub])), 2),
            "xg": round(float(np.mean([m["xg"] for m in sub])), 2),
            "xga": round(float(np.mean([m["xga"] for m in sub])), 2),
            "ov_pct": round((sum(1 for m in sub if (m["gf"] + m["ga"]) > ou_line) / n) * 100, 1),
        }

    def _calc_roi(ms):
        bm_v = [m for m in ms if m["odd"] >= 1.01]
        if not bm_v: return 0.0
        return round(((sum(m["odd"] for m in bm_v if m["res"] == "승") - len(bm_v)) / len(bm_v)) * 100, 1)

    def _calc_xpts_diff(ms):
        if not ms: return 0.0
        pts = sum(3 if m["res"] == "승" else (1 if m["res"] == "무" else 0) for m in ms)
        xpts = sum(_poisson_xpts(m["xg"], m["xga"]) for m in ms)
        return round(pts - xpts, 1)

    h_split, a_split = _calc_split(h_ms, True), _calc_split(a_ms, False)
    h_radar, a_radar = _calc_6axis_from_list(h_ms), _calc_6axis_from_list(a_ms)
    h_avg, a_avg = round(float(np.mean(h_radar)), 1), round(float(np.mean(a_radar)), 1)
    h_grade, _ = _calc_grade(h_avg)
    a_grade, _ = _calc_grade(a_avg)

    h_stab, _ = _calc_team_stability_grade(h_ms)
    a_stab, _ = _calc_team_stability_grade(a_ms)
    stability_note = f"홈 {h_stab} &nbsp;|&nbsp; 원정 {a_stab}"

    h_rel_gf = round(((h_split["gf"] - lg_avg_g) / max(0.1, lg_avg_g)) * 100, 1)
    h_rel_ga = round(((h_split["ga"] - lg_avg_g) / max(0.1, lg_avg_g)) * 100, 1)
    a_rel_gf = round(((a_split["gf"] - lg_avg_g) / max(0.1, lg_avg_g)) * 100, 1)
    a_rel_ga = round(((a_split["ga"] - lg_avg_g) / max(0.1, lg_avg_g)) * 100, 1)
    league_rel_note = f"홈 득점 {h_rel_gf:+.0f}%·실점 {h_rel_ga:+.0f}% &nbsp;|&nbsp; 원정 득점 {a_rel_gf:+.0f}%·실점 {a_rel_ga:+.0f}% (리그 평균 {lg_avg_g:.2f}골 대비)"

    lam_h = ((h_split["xg"] + a_split["xga"]) / 2.0) * 1.05 if (h_split["xg"] > 0 or a_split["xga"] > 0) else 1.35
    lam_a = ((a_split["xg"] + h_split["xga"]) / 2.0) * 0.96 if (a_split["xg"] > 0 or h_split["xga"] > 0) else 1.10
    poiss = _poisson_match_probs(lam_h, lam_a, ou_line=ou_line, hc_line=hc_line)
    ev_badges, ev_detail = _calc_ev_badges(poiss, bm_h, bm_d, bm_a)

    mm_tags = []
    if bm_h >= 1.01 and bm_h <= 1.55 and hc_line <= -1.0 and poiss["hc_w_pct"] < 46.0:
        mm_tags.append(f"⚠️ 마핸 괴리 관측 (홈 정배 {bm_h:.2f} 대비 {format_hc_label(hc_line)} 적중률 {poiss['hc_w_pct']}%)")
    elif bm_a >= 1.01 and bm_a <= 1.60 and hc_line >= 1.0 and (100.0 - poiss["hc_w_pct"]) < 46.0:
        mm_tags.append(f"⚠️ 원정 마핸 괴리 관측 (원정 정배 {bm_a:.2f} 대비 핸디 우위 약함)")
    if poiss["ov_pct"] >= 64.0 or (poiss["lam_h"] + poiss["lam_a"]) >= (ou_line + 0.65):
        mm_tags.append(f"📈 다득점 강세 구간 ({ou_line} 기준 오버 {poiss['ov_pct']}% · 합산 xG {poiss['lam_h']+poiss['lam_a']:.2f})")
    elif poiss["ov_pct"] <= 36.0 or (poiss["lam_h"] + poiss["lam_a"]) <= (ou_line - 0.65):
        mm_tags.append(f"📉 저득점 강세 구간 ({ou_line} 기준 언더 {round(100-poiss['ov_pct'], 1)}% · 합산 xG {poiss['lam_h']+poiss['lam_a']:.2f})")
    mismatch_note = " &nbsp;|&nbsp; ".join(mm_tags) if mm_tags else "⚖️ 배당·기준점 균형 (뚜렷한 괴리 없음)"

    div_sig = _calc_odds_divergence_signal((bm_h, bm_d, bm_a), ov_odds_dict or {})
    odds_div_summary = div_sig["summary"]

    h_xpts_d, a_xpts_d = _calc_xpts_diff(h_ms), _calc_xpts_diff(a_ms)
    if h_xpts_d >= 3.0 and a_xpts_d <= -3.0:
        xpts_note = f"홈 기대치 상회({h_xpts_d:+.1f}) vs 원정 하회({a_xpts_d:+.1f}) ➔ <b>🔄 평균 회귀 변수 관측</b>"
    elif a_xpts_d >= 3.0 and h_xpts_d <= -3.0:
        xpts_note = f"홈 기대치 하회({h_xpts_d:+.1f}) vs 원정 상회({a_xpts_d:+.1f}) ➔ <b>🔄 평균 회귀 변수 관측</b>"
    else:
        xpts_note = f"홈 승점차({h_xpts_d:+.1f}) · 원정 승점차({a_xpts_d:+.1f}) — 양 팀 순위·경기력 괴리 크지 않음"

    bm_so, ov_so = _query_all_bookmakers_same_odds(
        spreadsheet_id, overseas_bookmakers, (bm_h, bm_d, bm_a), ov_odds_dict or {}, tol=SAME_ODDS_TOL
    )
    so_parts = []
    if bm_so: so_parts.append(f"배트맨({bm_so['n']}건): 홈승 {bm_so['h_pct']}% · 무 {bm_so['d_pct']}% · 원정승 {bm_so['a_pct']}%")
    if ov_so: so_parts.append(f"해외 {ov_so['bms']}개사({ov_so['n']}건): 홈승 {ov_so['h_pct']}% · 무 {ov_so['d_pct']}% · 원정승 {ov_so['a_pct']}%")
    same_odds_summary = " &nbsp;|&nbsp; ".join(so_parts) if so_parts else "배당 미입력 또는 유사배당(±0.03) 표본 부족"

    # 컨센서스 카드용 동일배당 방향성 판별 (최소 표본 5건 이상일 때만 반영)
    so_ref = ov_so if (ov_so and ov_so["n"] >= 5) else (bm_so if (bm_so and bm_so["n"] >= 5) else None)
    if so_ref:
        if so_ref["h_pct"] >= 50.0:
            same_odds_signal, same_odds_short = "H", f"{home_team} 우세 (홈승 {so_ref['h_pct']}%, {so_ref['n']}건)"
        elif so_ref["a_pct"] >= 50.0:
            same_odds_signal, same_odds_short = "A", f"{away_team} 우세 (원정승 {so_ref['a_pct']}%, {so_ref['n']}건)"
        else:
            same_odds_signal, same_odds_short = "D", f"혼조 (승{so_ref['h_pct']}%/무{so_ref['d_pct']}%/패{so_ref['a_pct']}%, {so_ref['n']}건)"
    else:
        same_odds_signal, same_odds_short = "N", "유사배당 표본 부족 (5건 미만)"

    def _main_tac(ms):
        tacs = [m["my_tac"] for m in ms if m.get("my_tac")]
        return Counter(tacs).most_common(1)[0][0] if tacs else "포메이션 미기록"

    h_tac, a_tac = _main_tac(h_ms), _main_tac(a_ms)
    h_pos = round(float(np.mean([m["poss"] for m in h_ms if m["poss"] > 0])), 1) if any(m["poss"] > 0 for m in h_ms) else 50.0
    a_pos = round(float(np.mean([m["poss"] for m in a_ms if m["poss"] > 0])), 1) if any(m["poss"] > 0 for m in a_ms) else 50.0
    if h_pos >= 54 and a_pos <= 47: tempo_txt = "⚡ 홈 지공 주도 vs 원정 역습 양상"
    elif a_pos >= 54 and h_pos <= 47: tempo_txt = "⚡ 원정 지공 주도 vs 홈 역습 양상"
    elif (poiss["lam_h"] + poiss["lam_a"]) >= 2.9: tempo_txt = "🔥 양 팀 다득점 오픈 양상"
    elif (poiss["lam_h"] + poiss["lam_a"]) <= 2.1: tempo_txt = "🧱 수비 중심 저득점 접전 양상"
    else: tempo_txt = "⚖️ 중원 주도권 균형 양상"
    tactics_matchup = f"홈 {h_tac}(점유 {h_pos}%) vs 원정 {a_tac}(점유 {a_pos}%) ➔ <b>{tempo_txt}</b>"

    h_fh_ov05 = round((sum(1 for m in h_ms if (m["gf_1h"] + m["ga_1h"]) >= 1) / len(h_ms)) * 100, 1) if h_ms else 50.0
    a_fh_ov05 = round((sum(1 for m in a_ms if (m["gf_1h"] + m["ga_1h"]) >= 1) / len(a_ms)) * 100, 1) if a_ms else 50.0
    comb_fh_ov05 = round((h_fh_ov05 + a_fh_ov05) / 2.0, 1)
    comb_fh_00 = round(100.0 - comb_fh_ov05, 1)

    h_sh_share = round((sum(m["gf_2h"] + m["ga_2h"] for m in h_ms) / max(1.0, sum(m["gf"] + m["ga"] for m in h_ms))) * 100, 1) if h_ms else 50.0
    a_sh_share = round((sum(m["gf_2h"] + m["ga_2h"] for m in a_ms) / max(1.0, sum(m["gf"] + m["ga"] for m in a_ms))) * 100, 1) if a_ms else 50.0
    if comb_fh_ov05 >= 75.0: ht_tag = "🔥 전반 초반 득점 빈도 높음"
    elif comb_fh_00 >= 38.0: ht_tag = "🧊 전반 0:0 탐색전 빈도 높음"
    elif (h_sh_share + a_sh_share) / 2.0 >= 58.0: ht_tag = "⏱️ 후반 득점 집중 성향"
    else: ht_tag = "⚖️ 전·후반 고른 득점 분포"
    ht_note = f"전반 0.5 오버 <b>{comb_fh_ov05}%</b> (전반 0:0 확률 {comb_fh_00}%) ➔ <b>{ht_tag}</b>"

    h_fh_sc = round((sum(1 for m in h_ms if m["gf_1h"] > 0) / len(h_ms)) * 100, 1) if h_ms else 0.0
    a_fh_ga = round((sum(1 for m in a_ms if m["ga_1h"] > 0) / len(a_ms)) * 100, 1) if a_ms else 0.0
    h_sh_ga_r = round((sum(m["ga_2h"] for m in h_ms) / max(1.0, sum(m["ga"] for m in h_ms))) * 100, 1) if h_ms else 50.0
    a_sh_ga_r = round((sum(m["ga_2h"] for m in a_ms) / max(1.0, sum(m["ga"] for m in a_ms))) * 100, 1) if a_ms else 50.0
    if h_fh_sc >= 60 and a_fh_ga >= 55:
        goal_timing_note = f"홈 전반 득점률 {h_fh_sc}% vs 원정 전반 실점률 {a_fh_ga}% ➔ <b>전반 초반 홈팀 득점 빈도 높음</b>"
    elif h_sh_ga_r >= 60 and a_sh_ga_r >= 60:
        goal_timing_note = f"양 팀 모두 후반 실점 비중 60%↑ (홈 {h_sh_ga_r}% / 원정 {a_sh_ga_r}%) ➔ <b>후반전 실점 발생 빈도 높음</b>"
    else:
        goal_timing_note = f"홈 전반 득점률 {h_fh_sc}% · 후반 실점비중 {h_sh_ga_r}% | 원정 전반 실점률 {a_fh_ga}% · 후반 실점비중 {a_sh_ga_r}%"

    hw_p, dr_p, aw_p = poiss["hw_pct"], poiss["dr_pct"], poiss["aw_pct"]
    if hw_p >= max(dr_p, aw_p):
        main_pick = f"{home_team} 우세 (기본 포아송 {hw_p}% · 결장자 보정 수치는 상단 요약/시뮬 참조)"
    elif aw_p >= max(hw_p, dr_p):
        main_pick = f"{away_team} 우세 (기본 포아송 {aw_p}% · 결장자 보정 수치는 상단 요약/시뮬 참조)"
    else:
        main_pick = f"무승부·접전 분포 (무 {dr_p}% · 최다 스코어 {poiss['top3_scores'][0][0]})"

    if poiss["ov_pct"] >= 58:
        sub_pick = f"{ou_line} 오버 분포 우세 ({poiss['ov_pct']}%) · 최다 스코어 {poiss['top3_scores'][0][0]}"
    elif poiss["ov_pct"] <= 42:
        sub_pick = f"{ou_line} 언더 분포 우세 ({round(100 - poiss['ov_pct'], 1)}%) · 최다 스코어 {poiss['top3_scores'][0][0]}"
    else:
        sub_pick = f"핸디캡({format_hc_label(hc_line)}) 홈 적중률 {poiss['hc_w_pct']}% · 최다 스코어 {poiss['top3_scores'][0][0]}"

    risks = []
    if div_sig["has_conflict"]: risks.append("해외 업체 간 배당 편차 확대(의견 불일치) 구간")
    if bm_h > 0 and bm_h <= 1.50 and hw_p < 62: risks.append(f"홈 초정배({bm_h:.2f}) 대비 기본 모델 승률({hw_p}%) 괴리 관측")
    if dr_p >= 28.0: risks.append(f"무승부 출현 확률({dr_p}%)이 평균 대비 높게 관측되는 구간")
    if bm_so and ov_so and abs(bm_so["h_pct"] - ov_so["h_pct"]) >= 15.0: risks.append("배트맨과 해외 업체 간 과거 동일배당 통계에 괴리 존재")
    if not risks: risks.append("경기 직전 최종 선발 라인업 및 결장자 변동 여부 확인 필요")
    risk_warning = " / ".join(risks[:2])

    raw_h_logo = _get_team_logo_url(logo_map, home_team)
    raw_a_logo = _get_team_logo_url(logo_map, away_team)
    h_logo = _make_transparent_logo_data_uri(raw_h_logo) if (raw_h_logo and use_transparent_logo) else raw_h_logo
    a_logo = _make_transparent_logo_data_uri(raw_a_logo) if (raw_a_logo and use_transparent_logo) else raw_a_logo

    return {
        "home": home_team, "away": away_team, "league": league_label, "date": date_label,
        "h_logo": h_logo, "a_logo": a_logo,
        "h_grade": h_grade, "h_avg": h_avg, "h_r5": "".join(m["res"] for m in h_ms[-5:]) or "-",
        "a_grade": a_grade, "a_avg": a_avg, "a_r5": "".join(m["res"] for m in a_ms[-5:]) or "-",
        "h_radar": h_radar, "a_radar": a_radar, "h_split": h_split, "a_split": a_split,
        "h_roi": _calc_roi(h_ms), "a_roi": _calc_roi(a_ms),
        "stability_note": stability_note, "league_rel_note": league_rel_note, "mismatch_note": mismatch_note,
        "poiss": poiss, "ev_badges": ev_badges, "ev_detail": ev_detail,
        "same_odds_summary": same_odds_summary,
        "same_odds_signal": same_odds_signal,
        "same_odds_short": same_odds_short,
        "odds_div_summary": odds_div_summary,
        "ov_total_bms": len(overseas_bookmakers),
        "ov_cnt": div_sig["ov_cnt"],
        "ov_avg": div_sig["ov_avg"],
        "bm_diff": div_sig["bm_diff"],
        "xpts_note": xpts_note, "tactics_matchup": tactics_matchup,
        "ht_note": ht_note, "goal_timing_note": goal_timing_note,
        "main_pick": main_pick, "sub_pick": sub_pick, "risk_warning": risk_warning,
        "bm_h": bm_h, "bm_d": bm_d, "bm_a": bm_a, "hc_line": hc_line, "ou_line": ou_line,
        "h2h_summary": _compute_h2h_summary(df_stats, home_team, away_team),
    }
# ==================== PART 4 끝 (엔터 1번 후 PART 5 붙여넣기) ====================
# ==================== PART 5-1 시작 ====================

def _render_matchup_odds_band_controls(key_prefix, default_h_odd, default_a_odd, default_hc, default_ou):
    """[서브탭 4 공용] 양 팀 맞춤 배당대 전적 설정 UI (기본 허용 오차 ±0.05)"""
    c1, c2, c3, c4 = st.columns([1.4, 1.1, 1.1, 1.2])
    mode = c1.radio(
        "배당 구간 설정 방식",
        ["🎯 오늘 배당 ± 오차", "📏 최소~최대 직접 지정"],
        index=0,
        horizontal=True,
        key=f"{key_prefix}_ob_mode"
    )
    venue_opt = c2.selectbox(
        "장소 기준",
        ["홈은 홈만 · 원정은 원정만", "전체 (홈+원정 통합)"],
        index=0,
        key=f"{key_prefix}_ob_venue"
    )
    scope_opt = c3.selectbox(
        "표본 기간",
        ["현재 시즌/리그 필터", "역대 전체 누적"],
        index=1,
        key=f"{key_prefix}_ob_scope"
    )
    include_merge = c4.checkbox(
        "📋 통합 복사 카드에 합치기",
        value=True,
        key=f"{key_prefix}_ob_merge"
    )

    c5, c6, c7, c8 = st.columns(4)
    hc_val = c5.number_input("핸디 기준점", value=float(default_hc), step=0.5, format="%.1f", key=f"{key_prefix}_ob_hc")
    ou_val = c6.number_input("언오버 기준점", value=float(default_ou), step=0.5, format="%.1f", key=f"{key_prefix}_ob_ou")

    if mode.startswith("🎯"):
        tol = c7.number_input("허용 오차 (±)", min_value=0.01, max_value=1.00, value=0.05, step=0.01, format="%.2f", key=f"{key_prefix}_ob_tol")
        c8.caption(f"홈: {default_h_odd:.2f}±{tol:.2f}\n원정: {default_a_odd:.2f}±{tol:.2f}" if (default_h_odd >= 1.01 and default_a_odd >= 1.01) else "배당 미입력 시 직접 지정 권장")
        h_lo = max(1.01, default_h_odd - tol) if default_h_odd >= 1.01 else 0.0
        h_hi = (default_h_odd + tol) if default_h_odd >= 1.01 else 0.0
        a_lo = max(1.01, default_a_odd - tol) if default_a_odd >= 1.01 else 0.0
        a_hi = (default_a_odd + tol) if default_a_odd >= 1.01 else 0.0
        h_base = default_h_odd if default_h_odd >= 1.01 else None
        a_base = default_a_odd if default_a_odd >= 1.01 else None
    else:
        h_def_lo = max(1.01, round(default_h_odd - 0.05, 2)) if default_h_odd >= 1.01 else 1.30
        h_def_hi = round(default_h_odd + 0.05, 2) if default_h_odd >= 1.01 else 1.80
        a_def_lo = max(1.01, round(default_a_odd - 0.05, 2)) if default_a_odd >= 1.01 else 2.20
        a_def_hi = round(default_a_odd + 0.05, 2) if default_a_odd >= 1.01 else 3.20

        h_lo = c7.number_input("홈 최소 배당", min_value=1.01, value=float(h_def_lo), step=0.05, format="%.2f", key=f"{key_prefix}_ob_hlo")
        h_hi = c8.number_input("홈 최대 배당", min_value=1.01, value=float(h_def_hi), step=0.05, format="%.2f", key=f"{key_prefix}_ob_hhi")
        c9, c10, _, _ = st.columns(4)
        a_lo = c9.number_input("원정 최소 배당", min_value=1.01, value=float(a_def_lo), step=0.05, format="%.2f", key=f"{key_prefix}_ob_alo")
        a_hi = c10.number_input("원정 최대 배당", min_value=1.01, value=float(a_def_hi), step=0.05, format="%.2f", key=f"{key_prefix}_ob_ahi")
        h_base = None
        a_base = None

    return {
        "h_lo": h_lo, "h_hi": h_hi, "h_base": h_base,
        "a_lo": a_lo, "a_hi": a_hi, "a_base": a_base,
        "h_venue": "홈만" if venue_opt.startswith("홈은") else "전체",
        "a_venue": "원정만" if venue_opt.startswith("홈은") else "전체",
        "use_all_history": scope_opt.startswith("역대"),
        "scope_label": scope_opt,
        "hc_line": float(hc_val),
        "ou_line": float(ou_val),
        "include_merge": include_merge,
    }


def render_tab8_scouting(spreadsheet_id, overseas_bookmakers):
    st.subheader("📋 팀 종합 스카우팅 · 파워 랭킹 · 라운드스캔 · 1:1 매치 프리뷰 · 리그 DNA")

    df_stats = load_sheet_data("경기내용", spreadsheet_id)
    if df_stats.empty or "홈팀" not in df_stats.columns or "원정팀" not in df_stats.columns:
        st.warning("⚠️ '경기내용' 시트에 데이터가 없습니다.")
        return

    seasons = ["전체"] + sorted(df_stats["시즌"].dropna().astype(str).str.strip().unique().tolist(), reverse=True) if "시즌" in df_stats.columns else ["전체"]
    all_leagues = sorted(df_stats["리그명"].dropna().astype(str).str.strip().unique().tolist()) if "리그명" in df_stats.columns else []

    c_top1, c_top2, c_top3, c_top4 = st.columns([1, 1.3, 1.1, 1.1])
    sel_season = c_top1.selectbox("📅 시즌 선택", seasons, index=0, key="scout_season")
    sel_comp_type = c_top2.selectbox(
        "🌍 대회 구분",
        ["전체 (일반+국제)", "일반 리그만 (국제대회 제외)", "국제대회만 (챔스·유로파 등)"],
        index=0,
        key="scout_comp_type"
    )

    if sel_comp_type.startswith("일반"):
        league_opts = ["전체"] + [lg for lg in all_leagues if not _is_international_league(lg)]
    elif sel_comp_type.startswith("국제"):
        league_opts = ["전체"] + [lg for lg in all_leagues if _is_international_league(lg)]
    else:
        league_opts = ["전체"] + all_leagues

    sel_league = c_top3.selectbox("🏆 리그(대회) 선택", league_opts, index=0, key="scout_league")
    theme_choice = c_top4.radio(
        "🎨 리포트 테마",
        ["🌙 프리미엄 다크", "☀️ 클린 라이트"],
        index=0,
        horizontal=True,
        key="scout_theme_mode"
    )
    theme_mode = "dark" if "다크" in theme_choice else "light"

    inc_disc = st.checkbox(
        "⚖️ 복사 카드 하단에 면책 조항 포함 (한 게시글에 여러 카드를 이어 붙일 때는 마지막 1개만 체크하세요)",
        value=True,
        key="t8_include_disclaimer",
    )

    df_filtered = df_stats.copy()
    if sel_season != "전체" and "시즌" in df_filtered.columns:
        df_filtered = df_filtered[df_filtered["시즌"].astype(str).str.strip() == sel_season]
    if "리그명" in df_filtered.columns:
        if sel_comp_type.startswith("일반"):
            df_filtered = df_filtered[~df_filtered["리그명"].astype(str).apply(_is_international_league)]
        elif sel_comp_type.startswith("국제"):
            df_filtered = df_filtered[df_filtered["리그명"].astype(str).apply(_is_international_league)]
        if sel_league != "전체":
            df_filtered = df_filtered[df_filtered["리그명"].astype(str).str.strip() == sel_league]

    teams_set = set()
    teams_set.update(df_filtered["홈팀"].dropna().astype(str).str.strip().unique())
    teams_set.update(df_filtered["원정팀"].dropna().astype(str).str.strip().unique())
    available_teams = sorted([t for t in teams_set if t])

    if not available_teams:
        st.info("💡 선택한 시즌/대회/리그 조건에 해당하는 팀 데이터가 없습니다.")
        return

    SUBTAB_OPTIONS = [
        "🏆 파워 랭킹 & 레이더 알람",
        "🎯 라운드스캔 경기 분석",
        "📋 개별 팀 종합 스카우팅",
        "⚔️ 1:1 매치 프리뷰 & 승부 예측",
        "🌍 리그별 DNA 대시보드",
        "📦 올인원 경기 리포트",
    ]

    if "t8_pending_preview" in st.session_state:
        pv = st.session_state.pop("t8_pending_preview")
        if pv["home"] in available_teams and pv["away"] in available_teams:
            st.session_state["prev_home_team"] = pv["home"]
            st.session_state["prev_away_team"] = pv["away"]
            st.session_state["prev_ou_line"] = float(pv["ou_line"])
            st.session_state["prev_hc_line"] = float(pv["hc_line"])
            st.session_state["prev_bm_h"] = float(pv["bm_h"])
            st.session_state["prev_bm_d"] = float(pv["bm_d"])
            st.session_state["prev_bm_a"] = float(pv["bm_a"])
            st.session_state["prev_ov_odds_dict"] = pv.get("ov_odds_dict", {})
            st.session_state["prev_meta"] = (pv["league"], pv["date"])
            st.session_state["t8_active_subtab"] = SUBTAB_OPTIONS[3]
            st.session_state["t8_jump_notice"] = f"✅ [{pv['home']} vs {pv['away']}]가 배당·기준점과 함께 자동 세팅되었습니다!"

    if st.session_state.get("t8_active_subtab") not in SUBTAB_OPTIONS:
        st.session_state["t8_active_subtab"] = SUBTAB_OPTIONS[0]

    active_subtab = st.radio(
        "메뉴 선택",
        SUBTAB_OPTIONS,
        horizontal=True,
        label_visibility="collapsed",
        key="t8_active_subtab",
    )
    st.markdown("---")

    if "t8_jump_notice" in st.session_state:
        st.success(st.session_state.pop("t8_jump_notice"))

    # ==================== 서브 탭 6: 📦 올인원 경기 리포트 ====================
    if active_subtab == SUBTAB_OPTIONS[5]:
        from tabs.all_in_one_report import render_all_in_one_report
        render_all_in_one_report(
            spreadsheet_id, overseas_bookmakers,
            df_filtered, df_stats, sel_season, sel_league, theme_mode, inc_disc
        )

    # ==================== 서브 탭 1: 전체 팀 파워 랭킹 + 레이더 알람 ====================
    elif active_subtab == SUBTAB_OPTIONS[0]:
        st.caption("같은 팀이라도 리그별로 분리 집계되며, 정배/역배 TOP은 5경기 이상 · 홈/원정 격차는 각 4경기 이상 표본만 엄선합니다.")
        r_c1, r_c2, r_c3 = st.columns([2, 1, 1])
        sort_opt = r_c1.selectbox(
            "📊 정렬 기준",
            ["종합점수순 (6각형 평균)", "최근 5경기 폼순 (승점)", "배당 수익률(ROI)순", "공격력(ATK)순", "수비력(DEF)순"],
            index=0,
            key="scout_rank_sort"
        )
        min_m = r_c2.number_input("최소 경기 수", min_value=1, max_value=30, value=3, step=1, key="scout_rank_minm")
        top_k = r_c3.selectbox("표시 인원", [10, 20, 30, 50], index=1, key="scout_rank_topk")

        if st.button("🚀 전체 팀 파워 랭킹 & 특수 TOP N 산출하기", type="primary", use_container_width=True, key="btn_run_power_rank"):
            with st.spinner("전체 팀을 리그별로 분리해 파워 랭킹과 특수 랭킹을 산출 중입니다..."):
                bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                df_rank = _compute_all_teams_power_ranking(df_filtered, bm_lookup, min_matches=int(min_m))
                st.session_state["t8_power_rank_df"] = df_rank
                st.session_state["t8_power_rank_meta"] = (sel_season, f"{sel_comp_type} · {sel_league}")

        if "t8_power_rank_df" in st.session_state:
            df_rank = st.session_state["t8_power_rank_df"]
            if df_rank.empty:
                st.info("💡 최소 경기 수 조건을 만족하는 팀이 없습니다.")
            else:
                sort_col_map = {
                    "종합점수순 (6각형 평균)": ["종합점수", "xGD"],
                    "최근 5경기 폼순 (승점)": ["최근5승점", "종합점수"],
                    "배당 수익률(ROI)순": ["ROI", "종합점수"],
                    "공격력(ATK)순": ["ATK", "종합점수"],
                    "수비력(DEF)순": ["DEF", "종합점수"],
                }
                df_sorted = df_rank.sort_values(by=sort_col_map[sort_opt], ascending=False).head(int(top_k)).reset_index(drop=True)
                disp_cols = [c for c in ["변동", "팀명", "리그", "대회구분", "등급", "종합점수", "전적", "승률", "최근5경기", "xGD", "ROI", "ATK", "DEF", "VAL"] if c in df_sorted.columns]
                df_disp = df_sorted[disp_cols].copy()
                df_disp.index = range(1, len(df_disp) + 1)
                st.dataframe(df_disp, use_container_width=True)

                with st.expander("💣 [A] 정배 미적중(≤1.7, 5전↑) & 👹 역배 승점획득(≥2.8, 5전↑) TOP 5", expanded=False):
                    ac1, ac2 = st.columns(2)
                    with ac1:
                        st.markdown("**💣 정배(≤1.7) 미적중 빈도 TOP 5 (5경기↑)**")
                        df_mine = df_rank[df_rank["_fav_mine_pct"] >= 0].sort_values(by=["_fav_mine_pct", "_fav_n"], ascending=False).head(5)
                        if df_mine.empty:
                            st.caption("정배(≤1.7) 5경기 이상 표본 없음")
                        else:
                            d_m = df_mine[["팀명", "리그", "_fav_n", "_fav_mine_pct", "ROI"]].copy()
                            d_m.columns = ["팀명", "리그", "정배경기", "미적중률(%)", "승ROI(%)"]
                            d_m.index = range(1, len(d_m) + 1)
                            st.dataframe(d_m, use_container_width=True)
                    with ac2:
                        st.markdown("**👹 역배(≥2.8) 승점 획득률 TOP 5 (5경기↑)**")
                        df_dog = df_rank[df_rank["_dog_pts_pct"] >= 0].sort_values(by=["_dog_pts_pct", "_dog_n"], ascending=False).head(5)
                        if df_dog.empty:
                            st.caption("역배(≥2.8) 5경기 이상 표본 없음")
                        else:
                            d_d = df_dog[["팀명", "리그", "_dog_n", "_dog_pts_pct", "ROI"]].copy()
                            d_d.columns = ["팀명", "리그", "역배경기", "승점획득(%)", "승ROI(%)"]
                            d_d.index = range(1, len(d_d) + 1)
                            st.dataframe(d_d, use_container_width=True)

                with st.expander("📈 [B] 시즌 평균 xGD vs 최근 5경기 폼 급상승 · 📉 급락 TOP 5", expanded=False):
                    bc1, bc2 = st.columns(2)
                    with bc1:
                        st.markdown("**📈 최근 5경기 폼 급상승 TOP 5**")
                        df_up = df_rank.sort_values(by="_form_xgd_delta", ascending=False).head(5)
                        d_u = df_up[["팀명", "리그", "xGD", "_r5_xgd", "_form_xgd_delta", "최근5경기"]].copy()
                        d_u.columns = ["팀명", "리그", "시즌xGD", "최근5xGD", "상승폭", "최근5전"]
                        d_u.index = range(1, len(d_u) + 1)
                        st.dataframe(d_u, use_container_width=True)
                    with bc2:
                        st.markdown("**📉 최근 5경기 폼 급락 TOP 5**")
                        df_dn = df_rank.sort_values(by="_form_xgd_delta", ascending=True).head(5)
                        d_dn = df_dn[["팀명", "리그", "xGD", "_r5_xgd", "_form_xgd_delta", "최근5경기"]].copy()
                        d_dn.columns = ["팀명", "리그", "시즌xGD", "최근5xGD", "하락폭", "최근5전"]
                        d_dn.index = range(1, len(d_dn) + 1)
                        st.dataframe(d_dn, use_container_width=True)

                with st.expander("💪 [E] 마핸(-1.0) 완승 비율 & 🛡️ 플핸(+1.0) 방어율 TOP 5", expanded=False):
                    ec1, ec2 = st.columns(2)
                    with ec1:
                        st.markdown("**💪 2골차 이상 완승(마핸 -1.0) TOP 5**")
                        df_mh = df_rank.sort_values(by=["_mh_win_pct", "경기"], ascending=False).head(5)
                        d_mh = df_mh[["팀명", "리그", "경기", "_mh_wins", "_mh_win_pct", "평균득점"]].copy()
                        d_mh.columns = ["팀명", "리그", "경기", "대승수", "마핸승률(%)", "평균득점"]
                        d_mh.index = range(1, len(d_mh) + 1)
                        st.dataframe(d_mh, use_container_width=True)
                    with ec2:
                        st.markdown("**🛡️ 1골차 이내 방어(플핸 +1.0) TOP 5**")
                        df_ph = df_rank.sort_values(by=["_ph_def_pct", "경기"], ascending=False).head(5)
                        d_ph = df_ph[["팀명", "리그", "경기", "_ph_def", "_ph_def_pct", "평균실점"]].copy()
                        d_ph.columns = ["팀명", "리그", "경기", "방어수", "플핸방어(%)", "평균실점"]
                        d_ph.index = range(1, len(d_ph) + 1)
                        st.dataframe(d_ph, use_container_width=True)

                with st.expander("🏠 [F] 홈 강세 & 🚗 원정 강세 TOP 5 (홈·원정 각 4경기↑ PPG 격차)", expanded=False):
                    df_ha = df_rank[df_rank["_h_ppg"].notna() & df_rank["_a_ppg"].notna()]
                    fc1, fc2 = st.columns(2)
                    with fc1:
                        st.markdown("**🏠 홈 강세 TOP 5 (홈 PPG ≫ 원정 PPG)**")
                        if df_ha.empty:
                            st.caption("홈/원정 각 4경기 이상 표본 없음")
                        else:
                            df_h_king = df_ha.sort_values(by="_ha_ppg_diff", ascending=False).head(5)
                            d_hk = df_h_king[["팀명", "리그", "_h_ppg", "_a_ppg", "_ha_ppg_diff"]].copy()
                            d_hk.columns = ["팀명", "리그", "홈PPG", "원정PPG", "홈-원정격차"]
                            d_hk.index = range(1, len(d_hk) + 1)
                            st.dataframe(d_hk, use_container_width=True)
                    with fc2:
                        st.markdown("**🚗 원정 강세 TOP 5 (원정 PPG ≫ 홈 PPG)**")
                        if df_ha.empty:
                            st.caption("홈/원정 각 4경기 이상 표본 없음")
                        else:
                            df_a_king = df_ha.sort_values(by="_ha_ppg_diff", ascending=True).head(5)
                            d_ak = df_a_king[["팀명", "리그", "_h_ppg", "_a_ppg", "_ha_ppg_diff"]].copy()
                            d_ak.columns = ["팀명", "리그", "홈PPG", "원정PPG", "홈-원정격차"]
                            d_ak.index = range(1, len(d_ak) + 1)
                            st.dataframe(d_ak, use_container_width=True)

                df_alerts = _compute_outlier_alerts(df_rank)
                with st.expander(f"🚨 주간 특이 데이터 레이더 알람 ({len(df_alerts)}팀 감지)", expanded=True):
                    if df_alerts.empty:
                        st.info("현재 극단적 특이 지표에 해당하는 팀이 없습니다.")
                    else:
                        df_a_disp = df_alerts.copy()
                        df_a_disp.index = range(1, len(df_a_disp) + 1)
                        st.dataframe(df_a_disp, use_container_width=True)

                meta_sn, meta_lg = st.session_state.get("t8_power_rank_meta", (sel_season, sel_league))
                st.markdown("---")
                st.markdown("#### 📤 분야별 TOP N 출력 (네이버 블로그용 순수 표 & 카페용 인포그래픽)")
                ex_c1, ex_c2 = st.columns([2.2, 1])
                sel_export_cat = ex_c1.selectbox("📌 출력할 분야 선택 (9개 분야)", CATEGORY_RANK_OPTIONS, index=0, key="t8_export_cat")
                sel_export_n = ex_c2.selectbox("🔢 출력 인원 (TOP N)", [10, 15, 20, 30], index=2, key="t8_export_n")

                df_cat, c_title, c_sub, c_cols, c_guides = _get_category_ranking_bundle(
                    df_rank, sel_export_cat, int(sel_export_n), meta_sn, meta_lg
                )
                if df_cat.empty:
                    st.info("💡 선택한 분야의 최소 표본 조건을 만족하는 팀이 없습니다.")
                else:
                    calc_h = min(1180, 340 + len(df_cat) * 38)
                    with st.expander(f"📝 [네이버 블로그 전용] {c_title} 순수 텍스트 표 복사", expanded=False):
                        blog_tbl_html = generate_naver_blog_pure_table_html(df_cat, c_title, c_sub, c_cols, c_guides, include_disclaimer=inc_disc)
                        render_clipboard_component(
                            blog_tbl_html, f"t8_clip_blog_cat_{sel_export_cat}_{sel_export_n}_{int(inc_disc)}",
                            height=calc_h, include_disclaimer=inc_disc, theme_mode="light"
                        )

                    with st.expander(f"🖼️ [네이버 카페 전용] {c_title} 프리미엄 인포그래픽 복사", expanded=False):
                        cafe_ig_html = generate_naver_cafe_category_infographic(df_cat, c_title, c_sub, c_cols, c_guides, theme_mode=theme_mode, include_disclaimer=inc_disc)
                        render_clipboard_component(
                            cafe_ig_html, f"t8_clip_cafe_cat_{sel_export_cat}_{sel_export_n}_{theme_mode}_{int(inc_disc)}",
                            height=calc_h + 40, include_disclaimer=inc_disc, theme_mode=theme_mode
                        )

    # ==================== 서브 탭 2: 라운드스캔 경기 분석 ====================
    elif active_subtab == SUBTAB_OPTIONS[1]:
        st.caption("구글 시트 '라운드스캔' 탭의 당일 경기·배당·기준점을 읽어 포아송 + 동일배당(±0.03) + 배당 괴리 + 무승부 빈도 + 환급마진을 교차 분석합니다.")
        if st.button("🎯 '라운드스캔' 시트 경기 자동 불러오기 & 동일배당(±0.03) 교차 분석", type="primary", use_container_width=True, key="btn_run_round_rec"):
            with st.spinner("라운드스캔 경기 + 포아송 + 동일배당(±0.03) + 환급마진을 교차 분석 중입니다..."):
                fixtures, rs_cols = _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers)
                if not fixtures:
                    st.warning(f"⚠️ '라운드스캔' 시트에서 경기를 찾지 못했습니다. (감지된 컬럼: {rs_cols if rs_cols else '시트 없음'})")
                    st.session_state.pop("t8_round_rec_df", None)
                else:
                    bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                    df_rank_all = _compute_all_teams_power_ranking(df_filtered, bm_lookup, min_matches=1)
                    df_rec = _analyze_round_matchups(fixtures, df_rank_all, bm_lookup, spreadsheet_id, overseas_bookmakers)
                    st.session_state["t8_round_rec_df"] = df_rec

        if "t8_round_rec_df" in st.session_state:
            df_rec = st.session_state["t8_round_rec_df"]
            if df_rec.empty:
                st.info("💡 분석할 경기 데이터가 없습니다.")
            else:
                f_c1, f_c2 = st.columns([1.4, 1.6])
                only_draw = f_c1.checkbox("⚖️ [C] 무승부 빈도↑ 매치만 보기", value=False, key="t8_rec_only_draw")
                rec_sort_mode = f_c2.radio(
                    "정렬 기준",
                    ["🏆 종합 주목점수순", "🍯 [H] 배트맨 환급률(우위마진)순"],
                    horizontal=True,
                    label_visibility="collapsed",
                    key="t8_rec_sort_mode"
                )

                df_view = df_rec.copy()
                if only_draw and "_is_draw_spec" in df_view.columns:
                    df_view = df_view[df_view["_is_draw_spec"] == True]
                if "환급률" in rec_sort_mode and "_bm_pay" in df_view.columns:
                    df_view = df_view.sort_values(by=["_bm_pay", "_margin_diff"], ascending=False)
                df_view = df_view.reset_index(drop=True)

                score_col = "주목점수" if "주목점수" in df_view.columns else "추천점수"
                tag_col = "주요태그" if "주요태그" in df_view.columns else "추천태그"

                valid_recs = df_view[df_view["홈팀_실제명"] != ""].reset_index(drop=True)
                if not valid_recs.empty:
                    top_n = min(3, len(valid_recs))
                    cols_top = st.columns(top_n)
                    medals = ["🥇 주목 매치 1위", "🥈 주목 매치 2위", "🥉 주목 매치 3위"]
                    for idx_c in range(top_n):
                        row_t = valid_recs.iloc[idx_c]
                        with cols_top[idx_c]:
                            st.info(
                                f"**{medals[idx_c]} ({row_t[score_col]}점)**\n\n"
                                f"**{row_t['경기']}** ({row_t['리그']})\n\n"
                                f"• {row_t['선정이유']}\n\n"
                                f"• 예상: `{row_t['예상스코어']}`\n\n"
                                f"• 시그널: `{row_t.get('배당시그널', '-')}` · `{row_t.get('환급마진', '-')}`"
                            )

                rec_cols = [c for c in ["날짜", "리그", "경기", score_col, tag_col, "선정이유", "예상스코어", "동일배당(±0.03)", "배당시그널", "환급마진", "가치배당(+EV)", "기준점적중"] if c in df_view.columns]
                df_rec_disp = df_view[rec_cols].copy()
                df_rec_disp.index = range(1, len(df_rec_disp) + 1)
                st.dataframe(df_rec_disp, use_container_width=True)

                if not valid_recs.empty:
                    j_c1, j_c2 = st.columns([2.3, 1])
                    jump_labels = [f"{i+1}위 | {r['경기']} ({r[tag_col]} · {r['선정이유']})" for i, r in valid_recs.iterrows()]
                    sel_jump_idx = j_c1.selectbox("⚡ 4번 탭(1:1 매치 프리뷰)으로 바로 이동할 경기 선택", range(len(jump_labels)), format_func=lambda i: jump_labels[i], key="scout_jump_sel")
                    if j_c2.button("⚔️ 1:1 프리뷰로 바로 이동", type="primary", use_container_width=True, key="btn_jump_to_prev"):
                        rj = valid_recs.iloc[sel_jump_idx]
                        st.session_state["t8_pending_preview"] = {
                            "home": rj["홈팀_실제명"], "away": rj["원정팀_실제명"],
                            "ou_line": rj["언오버기준"], "hc_line": rj["핸디기준"],
                            "bm_h": rj["홈배당"], "bm_d": rj["무배당"], "bm_a": rj["원정배당"],
                            "ov_odds_dict": rj.get("ov_odds_dict", {}),
                            "league": rj["리그"], "date": rj["날짜"]
                        }
                        st.rerun()

                st.markdown("---")
                with st.expander("📝 [네이버 블로그 전용] 이번 라운드 데이터 주목 매치 순수 텍스트 표 복사", expanded=False):
                    rec_blog_html = generate_naver_blog_round_rec_table_html(df_view, include_disclaimer=inc_disc)
                    render_clipboard_component(
                        rec_blog_html, f"t8_clip_rec_blog_{len(df_view)}_{int(inc_disc)}",
                        height=min(860, 280 + min(15, len(df_view)) * 46),
                        include_disclaimer=inc_disc, theme_mode="light"
                    )

                with st.expander("🖼️ [네이버 카페 전용] 이번 라운드 데이터 주목 매치 TOP 인포그래픽", expanded=False):
                    rec_html = generate_naver_round_rec_infographic(df_view, theme_mode=theme_mode, include_disclaimer=inc_disc)
                    render_clipboard_component(
                        rec_html, f"t8_clip_rec_{theme_mode}_{int(inc_disc)}",
                        height=min(760, 220 + min(10, len(df_view)) * 52),
                        include_disclaimer=inc_disc, theme_mode=theme_mode
                    )
# ==================== PART 5-1 끝 (엔터 1번 후 PART 5-2 붙여넣기) ====================
# ==================== PART 5-2 시작 ====================
    # ==================== 서브 탭 3: 개별 팀 종합 스카우팅 + 라운드스캔 배당대 맞춤 전적 ====================
    elif active_subtab == SUBTAB_OPTIONS[2]:
        with st.expander("📡 [라운드스캔 연동] 등록된 경기별 팀 종합 스카우팅 한눈에 보기 & 통합 복사", expanded=False):
            st.caption("라운드스캔 경기를 매치업(홈 vs 원정) 단위로 묶어 전체 요약표와 각 경기별 [양 팀 요약 + 홈팀 상세 + 원정팀 상세] 통합 카드를 생성합니다.")
            if st.button("🚀 라운드스캔 경기별 팀 스카우팅 일괄 생성하기", type="primary", use_container_width=True, key="btn_t8_batch_scout"):
                fixtures, _ = _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers)
                if not fixtures:
                    st.warning("⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다.")
                    st.session_state.pop("t8_batch_match_scouts", None)
                else:
                    with st.spinner("라운드스캔 경기별 양 팀 종합 스카우팅 리포트와 차트를 일괄 생성 중입니다..."):
                        bm_lookup, ov_lookup = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                        logo_map = _load_drive_logo_map(LOGO_FOLDER_ID)
                        match_pairs = []
                        for fx in fixtures:
                            lg_f = fx.get("league") or sel_league
                            hm_n, aw_n = fx["home"], fx["away"]
                            rpt_h = _compute_single_team_scouting_report(
                                df_filtered, df_stats, hm_n, sel_season, lg_f,
                                bm_lookup, ov_lookup, logo_map, [-1.0, 1.0], 2.5,
                                compare_team=aw_n, use_transparent_logo=True, ov_total_bms=len(overseas_bookmakers)
                            )
                            if rpt_h:
                                c_uri_h, _ = _generate_charts_image(rpt_h, theme_mode=theme_mode)
                                rpt_h["chart_uri"] = c_uri_h

                            rpt_a = _compute_single_team_scouting_report(
                                df_filtered, df_stats, aw_n, sel_season, lg_f,
                                bm_lookup, ov_lookup, logo_map, [-1.0, 1.0], 2.5,
                                compare_team=hm_n, use_transparent_logo=True, ov_total_bms=len(overseas_bookmakers)
                            )
                            if rpt_a:
                                c_uri_a, _ = _generate_charts_image(rpt_a, theme_mode=theme_mode)
                                rpt_a["chart_uri"] = c_uri_a

                            match_pairs.append({
                                "league": lg_f, "date": fx.get("date") or "-",
                                "home": hm_n, "away": aw_n, "h_rpt": rpt_h, "a_rpt": rpt_a
                            })
                        st.session_state["t8_batch_match_scouts"] = match_pairs
                        st.session_state["t8_batch_scout_season"] = sel_season

            if "t8_batch_match_scouts" in st.session_state:
                b_matches = st.session_state["t8_batch_match_scouts"]
                if not b_matches:
                    st.info("💡 생성된 라운드스캔 스카우팅 데이터가 없습니다.")
                else:
                    disp_rows = []
                    for idx_m, mp in enumerate(b_matches, 1):
                        m_lbl = f"#{idx_m} [{mp['league']}] {mp['home']} vs {mp['away']}"
                        for side_s, r in [("🏠 홈", mp["h_rpt"]), ("🚗 원정", mp["a_rpt"])]:
                            if r:
                                disp_rows.append({
                                    "매치업": m_lbl, "구분": side_s, "팀명": r["team"],
                                    "등급": f"{r['grade']} ({r['radar_avg']}점)",
                                    "전적": f"{r['w']}승{r['d']}무{r['l']}패 ({r['win_pct']}%)",
                                    "최근5전": "".join(r["recent5_list"]),
                                    "xGD": r["xgd"], "승ROI(%)": r["roi_pct"]
                                })
                            else:
                                disp_rows.append({
                                    "매치업": m_lbl, "구분": side_s,
                                    "팀명": mp["home"] if side_s.startswith("🏠") else mp["away"],
                                    "등급": "-", "전적": "기록 없음", "최근5전": "-", "xGD": 0.0, "승ROI(%)": 0.0
                                })
                    st.dataframe(pd.DataFrame(disp_rows), use_container_width=True, hide_index=True)

                    sn_lbl = st.session_state.get("t8_batch_scout_season", sel_season)
                    st.markdown("##### 📋 [전체 일괄 복사] 이번 라운드 경기별 팀 스카우팅 한눈에 보기 요약표")
                    bs_html = _generate_match_grouped_scouting_summary_html(b_matches, sn_lbl, theme_mode=theme_mode, include_disclaimer=inc_disc)
                    render_clipboard_component(
                        bs_html, f"t8_batch_scout_sum_{len(b_matches)}_{theme_mode}_{int(inc_disc)}",
                        height=min(980, 260 + len(b_matches) * 95),
                        include_disclaimer=inc_disc, theme_mode=theme_mode
                    )

                    st.markdown("##### 🔍 경기별 통합 스카우팅 복사 (클릭 시 [양 팀 요약 + 홈팀 상세 + 원정팀 상세] 원클릭 복사)")
                    batch_fmt = st.radio(
                        "복사 포맷 선택 (라운드스캔 일괄)",
                        ["🌐 구글 블로그 · 원본 (로고 + 6각형 차트)", "☕ 네이버 카페 전용 (로고 제외 · 가로 게이지바 + 모멘텀 배지)"],
                        horizontal=True,
                        key="t8_batch_scout_fmt"
                    )
                    is_cafe_b = batch_fmt.startswith("☕")
                    for idx_m, mp in enumerate(b_matches):
                        h_g = f"{mp['h_rpt']['grade']}({mp['h_rpt']['radar_avg']})" if mp["h_rpt"] else "-"
                        a_g = f"{mp['a_rpt']['grade']}({mp['a_rpt']['radar_avg']})" if mp["a_rpt"] else "-"
                        with st.expander(f"⚽ [{mp['league']}] {mp['home']} ({h_g}) vs {mp['away']} ({a_g}) — 양 팀 종합 스카우팅 통합 복사", expanded=False):
                            pair_sum_html = _generate_match_grouped_scouting_summary_html(
                                [mp], sn_lbl, theme_mode=theme_mode,
                                custom_title=f"[{mp['league']}] {mp['home']} vs {mp['away']} 양 팀 핵심 스카우팅 비교",
                                include_disclaimer=False
                            )
                            merged_parts = [_strip_disclaimer_tr_t8(pair_sum_html)]
                            if mp["h_rpt"]:
                                merged_parts.append("<br>" + _strip_disclaimer_tr_t8(generate_naver_scouting_infographic(mp["h_rpt"], theme_mode=theme_mode, cafe_mode=is_cafe_b, include_disclaimer=False)))
                            if mp["a_rpt"]:
                                merged_parts.append("<br>" + _strip_disclaimer_tr_t8(generate_naver_scouting_infographic(mp["a_rpt"], theme_mode=theme_mode, cafe_mode=is_cafe_b, include_disclaimer=False)))
                            if inc_disc:
                                merged_parts.append(_standalone_disclaimer_html_t8(theme_mode=theme_mode))
                            render_clipboard_component(
                                "\n".join(merged_parts),
                                f"t8_match_scout_merged_{idx_m}_{theme_mode}_{'cafe' if is_cafe_b else 'orig'}_{int(inc_disc)}",
                                height=1400, include_disclaimer=inc_disc, theme_mode=theme_mode
                            )

        with st.expander("🎯 [라운드스캔 연동] 경기별 홈승·원정승 배당대 맞춤 전적 원클릭 복사 (허용오차 ±0.05 기본)", expanded=False):
            st.caption("라운드스캔의 홈승·원정승 배당과 핸디·언오버 기준점을 자동 적용해, 각 경기마다 두 팀의 배당대 맞춤 전적만 깔끔하게 원클릭 복사할 수 있습니다.")
            rc1, rc2, rc3 = st.columns(3)
            rs_ob_tol = rc1.number_input("기본 허용 오차 (±)", min_value=0.01, max_value=1.00, value=0.05, step=0.01, format="%.2f", key="t8_rs_ob_tol")
            rs_ob_venue = rc2.selectbox("장소 기준", ["홈은 홈만 · 원정은 원정만", "전체 (홈+원정 통합)"], index=0, key="t8_rs_ob_venue")
            rs_ob_scope = rc3.selectbox("표본 기간", ["역대 전체 누적", "현재 시즌/리그 필터"], index=0, key="t8_rs_ob_scope")

            if st.button("🚀 라운드스캔 경기별 배당대 맞춤 전적 일괄 불러오기", type="primary", use_container_width=True, key="btn_t8_rs_ob_load"):
                fixtures_ob, _ = _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers)
                if not fixtures_ob:
                    st.warning("⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다.")
                    st.session_state.pop("t8_rs_ob_fixtures", None)
                else:
                    st.session_state["t8_rs_ob_fixtures"] = fixtures_ob

            if "t8_rs_ob_fixtures" in st.session_state:
                fx_list = st.session_state["t8_rs_ob_fixtures"]
                bm_lookup_rs, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                df_src_rs = df_stats if rs_ob_scope.startswith("역대") else df_filtered
                h_v = "홈만" if rs_ob_venue.startswith("홈은") else "전체"
                a_v = "원정만" if rs_ob_venue.startswith("홈은") else "전체"

                sum_rows = []
                for idx_f, fx in enumerate(fx_list):
                    lg_f = fx.get("league") or sel_league
                    hm_f, aw_f = fx["home"], fx["away"]
                    bm_h_f, bm_a_f = float(fx.get("bm_h", 0.0)), float(fx.get("bm_a", 0.0))
                    hc_f, ou_f = float(fx.get("hc_line", -1.0)), float(fx.get("ou_line", 2.5))

                    h_lo_f = max(1.01, bm_h_f - rs_ob_tol) if bm_h_f >= 1.01 else 0.0
                    h_hi_f = (bm_h_f + rs_ob_tol) if bm_h_f >= 1.01 else 0.0
                    a_lo_f = max(1.01, bm_a_f - rs_ob_tol) if bm_a_f >= 1.01 else 0.0
                    a_hi_f = (bm_a_f + rs_ob_tol) if bm_a_f >= 1.01 else 0.0

                    h_st = _compute_team_custom_odds_band_stats(
                        df_src_rs, hm_f, bm_lookup_rs, h_lo_f, h_hi_f,
                        venue_mode=h_v, hc_line=hc_f, ou_line=ou_f, base_odd=(bm_h_f if bm_h_f >= 1.01 else None)
                    )
                    a_st = _compute_team_custom_odds_band_stats(
                        df_src_rs, aw_f, bm_lookup_rs, a_lo_f, a_hi_f,
                        venue_mode=a_v, hc_line=-hc_f, ou_line=ou_f, base_odd=(bm_a_f if bm_a_f >= 1.01 else None)
                    )
                    sum_rows.append({
                        "리그": lg_f,
                        "매치업": f"{hm_f} vs {aw_f}",
                        "홈 배당(±오차)": f"{bm_h_f:.2f} (±{rs_ob_tol:.2f})" if bm_h_f >= 1.01 else "미입력",
                        "홈 구간전적": f"{h_st['w']}승{h_st['d']}무{h_st['l']}패 ({h_st['win_pct']}%)" if h_st["n"] > 0 else "0전",
                        "원정 배당(±오차)": f"{bm_a_f:.2f} (±{rs_ob_tol:.2f})" if bm_a_f >= 1.01 else "미입력",
                        "원정 구간전적": f"{a_st['w']}승{a_st['d']}무{a_st['l']}패 ({a_st['win_pct']}%)" if a_st["n"] > 0 else "0전",
                        "핸디/언오버": f"{format_hc_label(hc_f)} / {ou_f}"
                    })

                st.dataframe(pd.DataFrame(sum_rows), use_container_width=True, hide_index=True)

                st.markdown("##### 🔍 경기별 두 팀 배당대 맞춤 전적 원클릭 복사 (클릭 시 펼침)")
                for idx_f, fx in enumerate(fx_list):
                    lg_f = fx.get("league") or sel_league
                    hm_f, aw_f = fx["home"], fx["away"]
                    bm_h_f, bm_a_f = float(fx.get("bm_h", 0.0)), float(fx.get("bm_a", 0.0))
                    hc_f, ou_f = float(fx.get("hc_line", -1.0)), float(fx.get("ou_line", 2.5))
                    odd_lbl = f"홈 {bm_h_f:.2f} / 원정 {bm_a_f:.2f}" if (bm_h_f >= 1.01 and bm_a_f >= 1.01) else "배당 미입력"

                    with st.expander(f"🎯 [{lg_f}] {hm_f} vs {aw_f} ({odd_lbl} · 핸디 {format_hc_label(hc_f)} · 언오버 {ou_f})", expanded=False):
                        mc1, mc2, mc3, mc4, mc5 = st.columns(5)
                        m_bh = mc1.number_input("홈 승배당", min_value=0.0, value=bm_h_f, step=0.05, format="%.2f", key=f"rs_ob_bh_{idx_f}")
                        m_ba = mc2.number_input("원정 승배당", min_value=0.0, value=bm_a_f, step=0.05, format="%.2f", key=f"rs_ob_ba_{idx_f}")
                        m_tol = mc3.number_input("허용 오차(±)", min_value=0.01, max_value=1.00, value=float(rs_ob_tol), step=0.01, format="%.2f", key=f"rs_ob_tol_{idx_f}")
                        m_hc = mc4.number_input("핸디 기준점", value=hc_f, step=0.5, format="%.1f", key=f"rs_ob_hc_{idx_f}")
                        m_ou = mc5.number_input("언오버 기준점", value=ou_f, step=0.5, format="%.1f", key=f"rs_ob_ou_{idx_f}")

                        h_lo_m = max(1.01, m_bh - m_tol) if m_bh >= 1.01 else 0.0
                        h_hi_m = (m_bh + m_tol) if m_bh >= 1.01 else 0.0
                        a_lo_m = max(1.01, m_ba - m_tol) if m_ba >= 1.01 else 0.0
                        a_hi_m = (m_ba + m_tol) if m_ba >= 1.01 else 0.0

                        h_st_m = _compute_team_custom_odds_band_stats(
                            df_src_rs, hm_f, bm_lookup_rs, h_lo_m, h_hi_m,
                            venue_mode=h_v, hc_line=m_hc, ou_line=m_ou, base_odd=(m_bh if m_bh >= 1.01 else None)
                        )
                        a_st_m = _compute_team_custom_odds_band_stats(
                            df_src_rs, aw_f, bm_lookup_rs, a_lo_m, a_hi_m,
                            venue_mode=a_v, hc_line=-m_hc, ou_line=m_ou, base_odd=(m_ba if m_ba >= 1.01 else None)
                        )
                        pair_ob_html = generate_naver_matchup_odds_band_infographic(h_st_m, a_st_m, rs_ob_scope, theme_mode=theme_mode, include_disclaimer=inc_disc)
                        render_clipboard_component(
                            pair_ob_html, f"t8_rs_ob_pair_{idx_f}_{m_tol:.2f}_{theme_mode}_{int(inc_disc)}",
                            height=480, include_disclaimer=inc_disc, theme_mode=theme_mode
                        )

        st.markdown("---")
        c_sel1, c_sel2 = st.columns(2)
        sel_team = c_sel1.selectbox("⚽ 분석할 팀 선택", available_teams, key="scout_team")
        compare_options = ["선택 안 함 (리그 평균 비교)"] + [t for t in available_teams if t != sel_team]
        if st.session_state.get("scout_compare_team") not in compare_options:
            st.session_state["scout_compare_team"] = compare_options[0]
        sel_compare = c_sel2.selectbox("⚔️ 비교 상대팀 (육각형 겹치기 + H2H)", compare_options, key="scout_compare_team")
        compare_team = None if sel_compare.startswith("선택 안 함") else sel_compare

        c_opt1, c_opt2, c_opt3 = st.columns([2, 1, 1])
        sel_hc_lines = c_opt1.multiselect("🎯 핸디캡 기준점 (복수 선택)", HC_OPTIONS, default=[-1.0, 1.0], format_func=format_hc_label, key="scout_hc_lines")
        sel_ou_line = float(c_opt2.selectbox("⚡ 언오버 기준점", OU_OPTIONS, index=OU_OPTIONS.index(2.5), key="scout_ou_line"))
        use_transparent_logo = c_opt3.checkbox("✨ 로고 배경 투명화", value=True, key="scout_logo_transparent")
        hc_lines_used = sort_hc_lines(sel_hc_lines) if sel_hc_lines else [-1.0, 1.0]

        if st.button(f"🔍 [{sel_team}] 종합 스카우팅 리포트 생성하기", type="primary", use_container_width=True, key="btn_run_scouting"):
            with st.spinner(f"[{sel_team}] 6각형 차트·모멘텀 웨이브·로고·배당 데이터를 교차 분석 중입니다..."):
                bm_lookup, ov_lookup = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                logo_map = _load_drive_logo_map(LOGO_FOLDER_ID)
                lg_lbl = f"{sel_comp_type} · {sel_league}" if sel_league == "전체" else sel_league
                rpt_res = _compute_single_team_scouting_report(
                    df_filtered, df_stats, sel_team, sel_season, lg_lbl,
                    bm_lookup, ov_lookup, logo_map, hc_lines_used, sel_ou_line,
                    compare_team=compare_team, use_transparent_logo=use_transparent_logo,
                    ov_total_bms=len(overseas_bookmakers)
                )
                if rpt_res is None:
                    st.info(f"💡 [{sel_team}]의 경기 데이터가 없습니다.")
                else:
                    st.session_state["t8_last_rpt_v15"] = rpt_res

        if "t8_last_rpt_v15" in st.session_state:
            rpt = st.session_state["t8_last_rpt_v15"]
            chart_uri, chart_png = _generate_charts_image(rpt, theme_mode=theme_mode)
            rpt["chart_uri"] = chart_uri

            st.markdown("---")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric(f"종합 등급 ({rpt['grade']})", f"{rpt['w']}승 {rpt['d']}무 {rpt['l']}패", f"승점 {rpt['pts']} vs xPts {rpt['xpts']} ({rpt['pts_diff']:+.1f})")
            m2.metric("평균 득/실 (키퍼 선방률)", f"{rpt['avg_gf']} / {rpt['avg_ga']}", f"xGD {rpt['xgd']:+.2f} · 선방 {rpt['gk_save_pct']}%")
            m3.metric(f"승/무 ROI ({rpt['bm_matched_n']}건)", f"{rpt['roi_pct']:+.1f}% / {rpt['draw_roi_pct']:+.1f}%", f"정배 {rpt['fav_win_pct']}% · 역배승점 {rpt['dog_pts_pct']}%")
            m4.metric(f"{rpt['sel_ou']} 오버 / BTTS", f"{rpt['sel_ov_pct']}% / {rpt['btts_pct']}%", f"6각형 평균 {rpt['radar_avg']}점")

            st.download_button(
                label=f"📥 [{rpt['team']}] 6각형 레이더 & 모멘텀 웨이브 PNG 별도 저장",
                data=chart_png, file_name=f"{rpt['team']}_scouting_chart.png", mime="image/png", use_container_width=True
            )
            with st.expander("📊 / 📋 [구글 블로그 · 네이버 카페] 팀 종합 스카우팅 리포트 복사 (추천 ⭐)", expanded=True):
                scout_fmt = st.radio(
                    "복사 포맷 선택",
                    ["🌐 구글 블로그 · 원본 (로고 + 6각형 차트)", "☕ 네이버 카페 전용 (로고 제외 · 가로 게이지바 + 모멘텀 배지)"],
                    horizontal=True,
                    key="t8_single_scout_fmt"
                )
                is_cafe_s = scout_fmt.startswith("☕")
                ig_html = generate_naver_scouting_infographic(rpt, theme_mode=theme_mode, cafe_mode=is_cafe_s, include_disclaimer=False)
                clean_ig_html = _strip_disclaimer_tr_t8(ig_html) + (("\n" + _standalone_disclaimer_html_t8(theme_mode=theme_mode)) if inc_disc else "")
                render_clipboard_component(
                    clean_ig_html,
                    f"t8_clip_scouting_v17_{theme_mode}_{'cafe' if is_cafe_s else 'orig'}_{int(inc_disc)}",
                    height=2000, include_disclaimer=inc_disc, theme_mode=theme_mode
                )

        st.markdown("---")
        with st.expander(f"🎯 [{sel_team}] 사용자 설정 배당대 맞춤 전적 분석 (배당 구간·핸디·언오버 자유 설정)", expanded=False):
            st.caption("배당 구간(기준 배당 ± 오차 또는 최소~최대 직접 입력)과 핸디캡·언오버 기준점을 매번 다르게 설정해 해당 팀의 실제 전적을 조회·복사할 수 있습니다.")
            ob_c1, ob_c2, ob_c3 = st.columns([1.5, 1.0, 1.2])
            s_mode = ob_c1.radio("배당 설정 방식", ["🎯 기준 배당 ± 오차", "📏 최소~최대 직접 지정"], horizontal=True, key="t8_s_ob_mode")
            s_venue = ob_c2.selectbox("장소 필터", ["전체", "홈만", "원정만"], index=0, key="t8_s_ob_venue")
            s_scope = ob_c3.selectbox("표본 기간", ["역대 전체 누적", "현재 시즌/리그 필터"], index=0, key="t8_s_ob_scope")

            ob_v1, ob_v2, ob_v3, ob_v4 = st.columns(4)
            if s_mode.startswith("🎯"):
                s_base = ob_v1.number_input("기준 배트맨 배당", min_value=1.01, value=1.60, step=0.05, format="%.2f", key="t8_s_ob_base")
                s_tol = ob_v2.number_input("허용 오차 (±)", min_value=0.01, max_value=1.00, value=0.05, step=0.01, format="%.2f", key="t8_s_ob_tol")
                s_lo, s_hi = max(1.01, s_base - s_tol), s_base + s_tol
            else:
                s_lo = ob_v1.number_input("최소 배당", min_value=1.01, value=1.30, step=0.05, format="%.2f", key="t8_s_ob_lo")
                s_hi = ob_v2.number_input("최대 배당", min_value=1.01, value=1.80, step=0.05, format="%.2f", key="t8_s_ob_hi")
                s_base = None
            s_hc = ob_v3.number_input("핸디캡 기준점", value=-1.0, step=0.5, format="%.1f", key="t8_s_ob_hc")
            s_ou = ob_v4.number_input("언오버 기준점", value=2.5, step=0.5, format="%.1f", key="t8_s_ob_ou")

            bm_lookup_s, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
            df_src_s = df_stats if s_scope.startswith("역대") else df_filtered
            s_stat = _compute_team_custom_odds_band_stats(
                df_src_s, sel_team, bm_lookup_s, s_lo, s_hi,
                venue_mode=s_venue, hc_line=s_hc, ou_line=s_ou, base_odd=s_base
            )
            s_card_html = generate_naver_single_team_odds_band_infographic(s_stat, s_scope, theme_mode=theme_mode, include_disclaimer=inc_disc)
            render_clipboard_component(
                s_card_html, f"t8_s_ob_clip_{sel_team}_{s_lo:.2f}_{s_hi:.2f}_{theme_mode}_{int(inc_disc)}",
                height=560, include_disclaimer=inc_disc, theme_mode=theme_mode
            )

    # ==================== 서브 탭 4: 1:1 매치 프리뷰 + 1장 핵심 요약 + 시뮬레이션 ====================
    elif active_subtab == SUBTAB_OPTIONS[3]:
        st.caption("최상단 [1장 핵심 요약 & 4대 지표 컨센서스 카드]로 결론 충돌을 없애고, 모바일용 핵심 요약 단독 복사 또는 전체 심층 리포트 통합 복사를 선택할 수 있습니다.")

        with st.expander("📡 [라운드스캔 연동] 등록된 전체 경기 1:1 프리뷰 · 맞춤 배당대 · 시뮬레이션 통합 복사", expanded=False):
            st.caption("라운드스캔 시트의 모든 경기를 일괄 분석해 전체 요약표와 각 경기별 [1장 핵심 요약 + 프리뷰 + 맞춤 배당대 + 시뮬레이션] 원클릭 복사를 제공합니다.")
            if st.button("🚀 라운드스캔 전체 경기 1:1 프리뷰 & 시뮬레이션 일괄 생성", type="primary", use_container_width=True, key="btn_t8_batch_prev"):
                fixtures, _ = _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers)
                if not fixtures:
                    st.warning("⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다.")
                    st.session_state.pop("t8_batch_prevs", None)
                else:
                    with st.spinner("라운드스캔 전체 경기의 1:1 프리뷰·차트·부상자 반영 시뮬레이션을 일괄 생성 중입니다..."):
                        bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                        logo_map = _load_drive_logo_map(LOGO_FOLDER_ID)
                        df_inj = _load_injury_sheet_cached()
                        batch_prevs = []
                        for fx in fixtures:
                            pv_i = _build_matchup_preview_data(
                                df_filtered, df_stats, fx["home"], fx["away"],
                                bm_lookup, spreadsheet_id, overseas_bookmakers, logo_map,
                                ou_line=float(fx.get("ou_line", 2.5)), hc_line=float(fx.get("hc_line", -1.0)),
                                bm_h=float(fx.get("bm_h", 0.0)), bm_d=float(fx.get("bm_d", 0.0)), bm_a=float(fx.get("bm_a", 0.0)),
                                ov_odds_dict=fx.get("ov_odds_dict", {}),
                                league_label=fx.get("league") or sel_league, date_label=fx.get("date") or "-",
                                use_transparent_logo=True
                            )
                            c_uri, _ = _generate_matchup_chart_image(pv_i, theme_mode=theme_mode)
                            pv_i["chart_uri"] = c_uri
                            h_inj = _get_team_injury_impact(df_inj, fx["home"], sel_season)
                            a_inj = _get_team_injury_impact(df_inj, fx["away"], sel_season)
                            sim_i = _run_monte_carlo_match_sim(
                                pv_i["poiss"]["lam_h"], pv_i["poiss"]["lam_a"], h_inj, a_inj,
                                ou_line=pv_i["ou_line"], hc_line=pv_i["hc_line"]
                            )
                            batch_prevs.append({"prev": pv_i, "sim": sim_i})
                        st.session_state["t8_batch_prevs"] = batch_prevs

            if "t8_batch_prevs" in st.session_state:
                b_prevs = st.session_state["t8_batch_prevs"]
                if not b_prevs:
                    st.info("💡 생성된 라운드스캔 프리뷰가 없습니다.")
                else:
                    df_bp = pd.DataFrame([{
                        "리그": it["prev"]["league"],
                        "경기": f"{it['prev']['home']} vs {it['prev']['away']}",
                        "시뮬 예상스코어": f"{it['sim']['top5_scores'][0][0]} ({it['sim']['top5_scores'][0][1]}%)",
                        "시뮬 승/무/패": f"{it['sim']['hw_pct']}% / {it['sim']['dr_pct']}% / {it['sim']['aw_pct']}%",
                        "결장자": f"홈 {it['sim']['h_inj']['count']}명 / 원 {it['sim']['a_inj']['count']}명",
                        "데이터 우세": it["prev"]["main_pick"]
                    } for it in b_prevs])
                    st.dataframe(df_bp, use_container_width=True, hide_index=True)

                    st.markdown("##### 📋 [전체 일괄 복사] 라운드스캔 1:1 프리뷰 & 시뮬레이션 통합 요약표")
                    bp_html = _generate_batch_preview_summary_html(b_prevs, theme_mode=theme_mode, include_disclaimer=False)
                    clean_bp_html = _strip_disclaimer_tr_t8(bp_html) + (("\n" + _standalone_disclaimer_html_t8(theme_mode=theme_mode)) if inc_disc else "")
                    render_clipboard_component(
                        clean_bp_html, f"t8_batch_prev_sum_{len(b_prevs)}_{theme_mode}_{int(inc_disc)}",
                        height=min(920, 240 + len(b_prevs) * 48),
                        include_disclaimer=inc_disc, theme_mode=theme_mode
                    )

                    bm_lookup_b, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                    st.markdown("##### 🔍 경기별 통합 복사 (모바일 1장 핵심 요약 단독 / 전체 심층 리포트 선택)")
                    bp_c1, bp_c2 = st.columns([1.5, 1.5])
                    bp_fmt = bp_c1.radio(
                        "복사 포맷 선택",
                        ["🌐 구글 블로그 · 원본 (로고 + 차트)", "☕ 네이버 카페 전용 (로고 제외 · 텍스트 게이지)"],
                        horizontal=True,
                        key="t8_batch_prev_fmt"
                    )
                    bp_scope = bp_c2.radio(
                        "분량 선택",
                        ["📦 전체 통합 (1장 요약 + 상세 전체)", "⚡ 1장 핵심 요약만 (모바일 최적화)"],
                        horizontal=True,
                        key="t8_batch_prev_scope"
                    )
                    is_cafe_bp = bp_fmt.startswith("☕")
                    only_exec_bp = bp_scope.startswith("⚡")

                    for idx_p, it in enumerate(b_prevs):
                        pv_i, sim_i = it["prev"], it["sim"]
                        with st.expander(f"⚔️ [{pv_i['league']}] {pv_i['home']} vs {pv_i['away']} — 최종 시뮬 {sim_i['top5_scores'][0][0]} · 결장 {sim_i['h_inj']['count']}/{sim_i['a_inj']['count']}명", expanded=False):
                            exec_html_b = generate_naver_executive_summary_card(pv_i, sim_i, theme_mode=theme_mode, include_disclaimer=False)
                            if only_exec_bp:
                                final_b_html = exec_html_b + (("\n" + _standalone_disclaimer_html_t8(theme_mode=theme_mode)) if inc_disc else "")
                                render_clipboard_component(
                                    final_b_html,
                                    f"t8_bp_exec_{idx_p}_{theme_mode}_{int(inc_disc)}",
                                    height=520, include_disclaimer=inc_disc, theme_mode=theme_mode
                                )
                            else:
                                ob_cfg = _render_matchup_odds_band_controls(
                                    f"t8_bp_ob_{idx_p}", pv_i["bm_h"], pv_i["bm_a"], pv_i["hc_line"], pv_i["ou_line"]
                                )
                                df_src_b = df_stats if ob_cfg["use_all_history"] else df_filtered
                                h_ob_st = _compute_team_custom_odds_band_stats(
                                    df_src_b, pv_i["home"], bm_lookup_b, ob_cfg["h_lo"], ob_cfg["h_hi"],
                                    venue_mode=ob_cfg["h_venue"], hc_line=ob_cfg["hc_line"], ou_line=ob_cfg["ou_line"], base_odd=ob_cfg["h_base"]
                                )
                                a_ob_st = _compute_team_custom_odds_band_stats(
                                    df_src_b, pv_i["away"], bm_lookup_b, ob_cfg["a_lo"], ob_cfg["a_hi"],
                                    venue_mode=ob_cfg["a_venue"], hc_line=-ob_cfg["hc_line"], ou_line=ob_cfg["ou_line"], base_odd=ob_cfg["a_base"]
                                )
                                ob_html_b = generate_naver_matchup_odds_band_infographic(h_ob_st, a_ob_st, ob_cfg["scope_label"], theme_mode=theme_mode, include_disclaimer=False)
                                p_html = generate_naver_matchup_preview_infographic(pv_i, theme_mode=theme_mode, cafe_mode=is_cafe_bp, include_disclaimer=False)
                                s_html = generate_naver_simulation_infographic(pv_i, sim_i, theme_mode=theme_mode, include_disclaimer=False)

                                merged_blocks = [exec_html_b, "<br>" + _strip_disclaimer_tr_t8(p_html)]
                                if ob_cfg["include_merge"]:
                                    merged_blocks.append("<br>" + _strip_disclaimer_tr_t8(ob_html_b))
                                merged_blocks.append("<br>" + _strip_disclaimer_tr_t8(s_html))
                                if inc_disc:
                                    merged_blocks.append(_standalone_disclaimer_html_t8(theme_mode=theme_mode))

                                render_clipboard_component(
                                    "\n".join(merged_blocks),
                                    f"t8_batch_prev_sim_merged_{idx_p}_{theme_mode}_{'cafe' if is_cafe_bp else 'orig'}_{int(inc_disc)}",
                                    height=1750 if ob_cfg["include_merge"] else 1550,
                                    include_disclaimer=inc_disc, theme_mode=theme_mode
                                )

        st.markdown("---")
        if "t8_round_rec_df" in st.session_state:
            df_r_cached = st.session_state["t8_round_rec_df"]
            v_recs = df_r_cached[df_r_cached["홈팀_실제명"] != ""].reset_index(drop=True)
            if not v_recs.empty:
                tag_c = "주요태그" if "주요태그" in v_recs.columns else "추천태그"
                q_c1, q_c2 = st.columns([2.4, 1])
                q_labels = [f"주목 {i+1}위 | {r['경기']} ({r[tag_c]})" for i, r in v_recs.iterrows()]
                q_idx = q_c1.selectbox("⚡ 라운드스캔 주목 순위대로 빠른 불러오기", range(len(q_labels)), format_func=lambda i: q_labels[i], key="prev_quick_rec_sel")
                if q_c2.button("📥 경기·배당·기준점 자동 입력", use_container_width=True, key="btn_prev_quick_load"):
                    rq = v_recs.iloc[q_idx]
                    st.session_state["t8_pending_preview"] = {
                        "home": rq["홈팀_실제명"], "away": rq["원정팀_실제명"],
                        "ou_line": rq["언오버기준"], "hc_line": rq["핸디기준"],
                        "bm_h": rq["홈배당"], "bm_d": rq["무배당"], "bm_a": rq["원정배당"],
                        "ov_odds_dict": rq.get("ov_odds_dict", {}),
                        "league": rq["리그"], "date": rq["날짜"]
                    }
                    st.rerun()

        p_c1, p_c2 = st.columns(2)
        if st.session_state.get("prev_home_team") not in available_teams:
            st.session_state["prev_home_team"] = available_teams[0]
        p_home = p_c1.selectbox("🏠 홈팀 선택", available_teams, key="prev_home_team")

        away_opts = [t for t in available_teams if t != p_home] or available_teams
        if st.session_state.get("prev_away_team") not in away_opts:
            st.session_state["prev_away_team"] = away_opts[0]
        p_away = p_c2.selectbox("🚗 원정팀 선택", away_opts, key="prev_away_team")

        p_o1, p_o2, p_o3, p_o4, p_o5 = st.columns(5)
        p_hc = p_o1.number_input("🎯 핸디캡 기준점", value=float(st.session_state.get("prev_hc_line", -1.0)), step=0.5, format="%.1f", key="prev_hc_line")
        p_ou = p_o2.number_input("⚡ 언오버 기준점", value=float(st.session_state.get("prev_ou_line", 2.5)), step=0.5, format="%.1f", key="prev_ou_line")
        p_bm_h = p_o3.number_input("홈 승배당(0=자동)", min_value=0.0, value=float(st.session_state.get("prev_bm_h", 0.0)), step=0.05, format="%.2f", key="prev_bm_h")
        p_bm_d = p_o4.number_input("무 배당(0=자동)", min_value=0.0, value=float(st.session_state.get("prev_bm_d", 0.0)), step=0.05, format="%.2f", key="prev_bm_d")
        p_bm_a = p_o5.number_input("원정 승배당(0=자동)", min_value=0.0, value=float(st.session_state.get("prev_bm_a", 0.0)), step=0.05, format="%.2f", key="prev_bm_a")

        if st.button(f"⚔️ [{p_home} vs {p_away}] 1:1 매치 프리뷰 & 부상자 반영 가상 시뮬레이션 생성", type="primary", use_container_width=True, key="btn_run_matchup_prev"):
            with st.spinner(f"[{p_home} vs {p_away}] 포아송·동일배당(±0.03)·부상자 명단·10,000회 가상 시뮬레이션을 실행 중입니다..."):
                bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                logo_map = _load_drive_logo_map(LOGO_FOLDER_ID)
                p_lg, p_dt = st.session_state.get("prev_meta", (sel_league, "-"))
                prev_data = _build_matchup_preview_data(
                    df_filtered, df_stats, p_home, p_away, bm_lookup, spreadsheet_id, overseas_bookmakers, logo_map,
                    ou_line=float(p_ou), hc_line=float(p_hc),
                    bm_h=float(p_bm_h), bm_d=float(p_bm_d), bm_a=float(p_bm_a),
                    ov_odds_dict=st.session_state.get("prev_ov_odds_dict", {}),
                    league_label=p_lg, date_label=p_dt, use_transparent_logo=True
                )
                df_inj = _load_injury_sheet_cached()
                h_inj = _get_team_injury_impact(df_inj, p_home, sel_season)
                a_inj = _get_team_injury_impact(df_inj, p_away, sel_season)
                sim_data = _run_monte_carlo_match_sim(
                    prev_data["poiss"]["lam_h"], prev_data["poiss"]["lam_a"], h_inj, a_inj,
                    ou_line=float(p_ou), hc_line=float(p_hc)
                )
                st.session_state["t8_last_prev_v15"] = prev_data
                st.session_state["t8_last_sim_v15"] = sim_data

        if "t8_last_prev_v15" in st.session_state:
            prev = st.session_state["t8_last_prev_v15"]
            sim = st.session_state.get("t8_last_sim_v15")
            p_chart_uri, p_chart_png = _generate_matchup_chart_image(prev, theme_mode=theme_mode)
            prev["chart_uri"] = p_chart_uri

            st.markdown("---")
            po = prev["poiss"]
            pm1, pm2, pm3, pm4 = st.columns(4)
            pm1.metric("🎲 기본 포아송 스코어", po["top3_scores"][0][0], f"확률 {po['top3_scores'][0][1]}% (xG {po['lam_h']}:{po['lam_a']})")
            pm2.metric("📊 기본 포아송 승/무/패", f"{po['hw_pct']}% / {po['dr_pct']}% / {po['aw_pct']}%", f"홈({prev['h_grade']}) vs 원정({prev['a_grade']})")
            pm3.metric(f"⚡ {prev['ou_line']} 오버 / 핸디", f"오버 {po['ov_pct']}%", f"핸디({format_hc_label(prev['hc_line'])}) {po['hc_w_pct']}%")
            pm4.metric("💎 가치 배당(+EV)", prev["ev_badges"][0] if prev["ev_badges"] else "균형 구간", f"배당 {prev['bm_h']:.2f}/{prev['bm_d']:.2f}/{prev['bm_a']:.2f}")

            if sim:
                sm1, sm2, sm3, sm4 = st.columns(4)
                sm1.metric("🎮 최종 시뮬 스코어", sim["top5_scores"][0][0], f"{sim['top5_scores'][0][1]}% (보정 xG {sim['adj_lam_h']}:{sim['adj_lam_a']})")
                sm2.metric("🏠 홈승 / ⚖️ 무 / 🚗 원승", f"{sim['hw_pct']}% / {sim['dr_pct']}% / {sim['aw_pct']}%", f"홈 변화 {sim['hw_pct']-po['hw_pct']:+.1f}%p")
                sm3.metric(f"⚽ {prev['ou_line']} 오버 / BTTS", f"{sim['ov_pct']}% / {sim['btts_pct']}%", f"2골↑ 홈{sim['h_2g_pct']}% · 원{sim['a_2g_pct']}%")
                sm4.metric("🏥 반영 결장자", f"홈 {sim['h_inj']['count']}명 / 원 {sim['a_inj']['count']}명", f"공격손실 홈-{sim['h_inj'].get('atk_drop_pct',0)}% / 원-{sim['a_inj'].get('atk_drop_pct',0)}%")

            st.markdown("##### 🎯 양 팀 맞춤 배당대 전적 기준점 설정 (기본 ±0.05 · 매번 자유 변경 가능)")
            ob_m_cfg = _render_matchup_odds_band_controls(
                "t8_manual_ob", prev["bm_h"], prev["bm_a"], prev["hc_line"], prev["ou_line"]
            )
            bm_lookup_m, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
            df_src_m = df_stats if ob_m_cfg["use_all_history"] else df_filtered
            h_ob_m = _compute_team_custom_odds_band_stats(
                df_src_m, prev["home"], bm_lookup_m, ob_m_cfg["h_lo"], ob_m_cfg["h_hi"],
                venue_mode=ob_m_cfg["h_venue"], hc_line=ob_m_cfg["hc_line"], ou_line=ob_m_cfg["ou_line"], base_odd=ob_m_cfg["h_base"]
            )
            a_ob_m = _compute_team_custom_odds_band_stats(
                df_src_m, prev["away"], bm_lookup_m, ob_m_cfg["a_lo"], ob_m_cfg["a_hi"],
                venue_mode=ob_m_cfg["a_venue"], hc_line=-ob_m_cfg["hc_line"], ou_line=ob_m_cfg["ou_line"], base_odd=ob_m_cfg["a_base"]
            )
            ob_html_m = generate_naver_matchup_odds_band_infographic(h_ob_m, a_ob_m, ob_m_cfg["scope_label"], theme_mode=theme_mode, include_disclaimer=False)

            blog_titles, blog_tags = _build_blog_titles_and_tags(prev)
            with st.expander("📝 [자동 생성] 네이버 블로그 추천 제목 3안 & 해시태그 복사", expanded=True):
                blog_txt = "\n".join([f"[제목 {i+1}] {t}" for i, t in enumerate(blog_titles)]) + f"\n\n[해시태그]\n{blog_tags}"
                st.code(blog_txt, language=None)

            st.download_button(
                label=f"📥 [{prev['home']} vs {prev['away']}] 1:1 비교 차트 PNG 별도 저장",
                data=p_chart_png, file_name=f"{prev['home']}_vs_{prev['away']}_preview.png", mime="image/png", use_container_width=True
            )
            with st.expander("⚔️ / 📋 [구글 블로그 · 네이버 카페] 1장 핵심 요약 + 1:1 프리뷰 + 시뮬레이션 복사 (추천 ⭐)", expanded=True):
                mp_c1, mp_c2 = st.columns([1.5, 1.5])
                mp_fmt = mp_c1.radio(
                    "복사 포맷 선택",
                    ["🌐 구글 블로그 · 원본 (로고 + 차트)", "☕ 네이버 카페 전용 (로고 제외 · 텍스트 게이지)"],
                    horizontal=True,
                    key="t8_manual_prev_fmt"
                )
                mp_scope = mp_c2.radio(
                    "분량 선택",
                    ["📦 전체 통합 (1장 요약 + 상세 전체)", "⚡ 1장 핵심 요약만 (모바일 최적화)"],
                    horizontal=True,
                    key="t8_manual_prev_scope"
                )
                is_cafe_mp = mp_fmt.startswith("☕")
                only_exec_mp = mp_scope.startswith("⚡")

                exec_html_m = generate_naver_executive_summary_card(prev, sim, theme_mode=theme_mode, include_disclaimer=False)
                if only_exec_mp:
                    final_m_html = exec_html_m + (("\n" + _standalone_disclaimer_html_t8(theme_mode=theme_mode)) if inc_disc else "")
                    render_clipboard_component(
                        final_m_html,
                        f"t8_clip_exec_only_{theme_mode}_{int(inc_disc)}",
                        height=540, include_disclaimer=inc_disc, theme_mode=theme_mode
                    )
                else:
                    prev_html = generate_naver_matchup_preview_infographic(prev, theme_mode=theme_mode, cafe_mode=is_cafe_mp, include_disclaimer=False)
                    comb_parts = [exec_html_m, "<br>" + _strip_disclaimer_tr_t8(prev_html)]
                    if ob_m_cfg["include_merge"]:
                        comb_parts.append("<br>" + _strip_disclaimer_tr_t8(ob_html_m))
                    if sim:
                        comb_parts.append("<br>" + _strip_disclaimer_tr_t8(generate_naver_simulation_infographic(prev, sim, theme_mode=theme_mode, include_disclaimer=False)))
                    if inc_disc:
                        comb_parts.append(_standalone_disclaimer_html_t8(theme_mode=theme_mode))
                    render_clipboard_component(
                        "\n".join(comb_parts),
                        f"t8_clip_prev_sim_v18_{theme_mode}_{'cafe' if is_cafe_mp else 'orig'}_{int(inc_disc)}",
                        height=2550 if ob_m_cfg["include_merge"] else 2300,
                        include_disclaimer=inc_disc, theme_mode=theme_mode
                    )

    # ==================== 서브 탭 5: 리그별 DNA 대시보드 + 배당 구간별 ROI & 함정 분석 ====================
    elif active_subtab == SUBTAB_OPTIONS[4]:
        st.caption("시즌·대회 필터 기준으로 리그별 DNA 비교표와 배트맨 배당 구간별(초정배~역배) 실제 적중률·ROI·함정 구간을 분석합니다.")
        d_c1, d_c2 = st.columns([1.2, 2.8])
        dna_min_m = d_c1.number_input("최소 경기 수 (리그별)", min_value=1, max_value=50, value=5, step=1, key="dna_min_matches")
        if d_c2.button("🌍 리그별 DNA & 배당 구간 ROI 산출하기", type="primary", use_container_width=True, key="btn_run_league_dna"):
            with st.spinner("전체 리그별 DNA와 배당 구간별 수익률(ROI)·함정 구간을 집계 중입니다..."):
                bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
                df_dna, df_bands = _compute_league_dna_and_odds_bands(df_filtered, bm_lookup, min_matches=int(dna_min_m))
                st.session_state["t8_league_dna_df"] = df_dna
                st.session_state["t8_league_bands_df"] = df_bands
                st.session_state["t8_league_dna_meta"] = (sel_season, sel_comp_type)

        if "t8_league_dna_df" in st.session_state:
            df_dna = st.session_state["t8_league_dna_df"]
            df_bands = st.session_state.get("t8_league_bands_df", pd.DataFrame())
            dna_sn, dna_ct = st.session_state.get("t8_league_dna_meta", (sel_season, sel_comp_type))

            if df_dna.empty:
                st.info("💡 최소 경기 수 조건을 만족하는 리그가 없습니다.")
            else:
                dna_disp_cols = [c for c in ["리그명", "리그 성향", "경기수", "평균득점", "홈승률", "무승부율", "원정승률", "2.5오버율", "전반0.5오버", "BTTS", "정배(≤1.7)적중"] if c in df_dna.columns]
                df_dna_disp = df_dna[dna_disp_cols].copy()
                df_dna_disp.index = range(1, len(df_dna_disp) + 1)
                st.dataframe(df_dna_disp, use_container_width=True)

                with st.expander("📝 [네이버 블로그 전용] 리그별 DNA 비교 순수 텍스트 표 복사", expanded=False):
                    dna_blog_html = generate_naver_blog_league_dna_table_html(df_dna, dna_sn, dna_ct, include_disclaimer=inc_disc)
                    render_clipboard_component(
                        dna_blog_html, f"t8_clip_dna_blog_{len(df_dna)}_{int(inc_disc)}",
                        height=min(980, 280 + len(df_dna) * 46),
                        include_disclaimer=inc_disc, theme_mode="light"
                    )

                with st.expander("🖼️ [네이버 카페 전용] 리그별 DNA 비교표 인포그래픽", expanded=False):
                    dna_html = generate_naver_league_dna_infographic(df_dna, dna_sn, dna_ct, theme_mode=theme_mode, include_disclaimer=inc_disc)
                    render_clipboard_component(
                        dna_html, f"t8_clip_dna_{theme_mode}_{int(inc_disc)}",
                        height=min(920, 240 + len(df_dna) * 46),
                        include_disclaimer=inc_disc, theme_mode=theme_mode
                    )

                st.markdown("---")
                with st.expander("💰 [4번] 리그별 배트맨 배당 구간별 수익률(ROI) & 함정 배당 분석", expanded=True):
                    if df_bands.empty:
                        st.info("배당 매칭 표본(구간별 5건 이상)이 충분하지 않습니다.")
                    else:
                        b_lgs = ["전체 리그"] + sorted(df_bands["리그명"].unique().tolist())
                        sel_b_lg = st.selectbox("🔍 리그 필터 (배당 구간 ROI)", b_lgs, index=0, key="t8_band_lg_filter")
                        df_b_view = df_bands if sel_b_lg == "전체 리그" else df_bands[df_bands["리그명"] == sel_b_lg]
                        b_cols = [c for c in ["리그명", "배당 구간", "표본수", "적중률", "ROI", "구간 판정"] if c in df_b_view.columns]
                        df_b_disp = df_b_view[b_cols].copy().reset_index(drop=True)
                        df_b_disp.index = range(1, len(df_b_disp) + 1)
                        st.dataframe(df_b_disp, use_container_width=True)

                        st.markdown(f"**📝 [네이버 블로그 전용] 배당 구간별 ROI & 함정 배당 ({sel_b_lg}) 순수 텍스트 표 복사**")
                        bands_blog_html = generate_naver_blog_odds_bands_table_html(df_b_view, sel_b_lg, dna_sn, include_disclaimer=inc_disc)
                        render_clipboard_component(
                            bands_blog_html, f"t8_clip_bands_blog_{sel_b_lg}_{int(inc_disc)}",
                            height=min(920, 260 + len(df_b_view) * 38),
                            include_disclaimer=inc_disc, theme_mode="light"
                        )

                        st.markdown(f"**🖼️ [네이버 카페 전용] 배당 구간별 ROI & 함정 배당 ({sel_b_lg}) 프리미엄 인포그래픽**")
                        bands_cafe_html = generate_naver_cafe_odds_bands_infographic(df_b_view, sel_b_lg, dna_sn, theme_mode=theme_mode, include_disclaimer=inc_disc)
                        render_clipboard_component(
                            bands_cafe_html, f"t8_clip_bands_cafe_{sel_b_lg}_{theme_mode}_{int(inc_disc)}",
                            height=min(960, 300 + len(df_b_view) * 40),
                            include_disclaimer=inc_disc, theme_mode=theme_mode
                        )
# ==================== PART 5-2 끝 ====================
