# ==================== PART 1 시작 ====================
import streamlit as st
import pandas as pd
from datetime import datetime
from database import get_gspread_client, load_sheet_data, clear_sheet_cache
from infographics import render_clipboard_component

AUTO_7_BOOKMAKERS = [
    "pinnacle", "1xbet", "william hill", "betway", "bwin", "unibet", "ladbrokes"
]
AI_3_BOOKMAKERS = ["10x10", "stake", "bet365"]
FIXED18_BOOKMAKERS = AUTO_7_BOOKMAKERS + AI_3_BOOKMAKERS

AVG_ALL10_LABEL = "🌐 전체 10개사 평균"
AVG_MAIN7_LABEL = "📊 주요 7개사 평균"
BM_SELECT_OPTIONS = [AVG_ALL10_LABEL, AVG_MAIN7_LABEL] + FIXED18_BOOKMAKERS

# 언오버 기준점 옵션 (1.5 ~ 6.5)
OU_LINE_OPTIONS = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5]

# 배트맨 미적용(경기결과 미입력) 배당 수집 전용 리그 기본값 — 앱 화면에서 언제든 제외/복구 가능
DEFAULT_ARCHIVE_LEAGUES = ["포르투갈1부", "벨기에1부", "튀르키예1부"]

ODD_BUCKETS = [
    (1.30, "1.01 ~ 1.30"),
    (1.50, "1.31 ~ 1.50"),
    (1.70, "1.51 ~ 1.70"),
    (2.00, "1.71 ~ 2.00"),
    (2.50, "2.01 ~ 2.50"),
    (3.20, "2.51 ~ 3.20"),
    (4.50, "3.21 ~ 4.50"),
    (9999.0, "4.51 이상"),
]


def _safe_float(val):
    """문자열/숫자에서 1.0 초과 유효 배당값 추출"""
    try:
        s = str(val).strip().replace(",", "")
        if not s:
            return None
        v = float(s)
        return v if v > 1.0 else None
    except Exception:
        return None


def _safe_goal(val):
    """득점 셀을 정수로 변환"""
    try:
        s = str(val).strip()
        if s == "":
            return None
        return int(float(s))
    except Exception:
        return None


def _parse_date(val):
    """다양한 날짜 포맷을 date 객체로 정규화"""
    s = str(val).strip()
    if not s:
        return None
    for fmt in ("%y.%m.%d", "%Y.%m.%d", "%Y-%m-%d", "%y-%m-%d", "%Y/%m/%d", "%y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            continue
    return None


def _get_bucket_label(odd):
    """배당값에 해당하는 구간 라벨 반환"""
    for upper, label in ODD_BUCKETS:
        if odd <= upper:
            return label
    return "4.51 이상"


def _build_team_map(df_map):
    """팀명매핑 시트에서 영문->한글 룩업 딕셔너리 생성"""
    exact_map, fallback_map = {}, {}
    if df_map is None or df_map.empty:
        return exact_map, fallback_map
    for _, r in df_map.iterrows():
        en = str(r.get("영문팀명", "")).strip().lower()
        kr = str(r.get("시트한글팀명", "")).strip()
        lg = str(r.get("리그명", "")).strip()
        if en and kr:
            if lg:
                exact_map[(en, lg)] = kr
            if en not in fallback_map:
                fallback_map[en] = kr
    return exact_map, fallback_map


def _build_results_index(df_stats):
    """경기내용 시트를 (홈팀, 원정팀) 기준 결과 목록으로 색인"""
    idx_by_pair = {}
    kr_teams_by_league = {}
    all_kr_teams = set()

    if df_stats is None or df_stats.empty:
        return idx_by_pair, kr_teams_by_league, []

    for _, r in df_stats.iterrows():
        lg = str(r.get("리그명", "")).strip()
        hm = str(r.get("홈팀", "")).strip()
        aw = str(r.get("원정팀", "")).strip()
        if not hm or not aw:
            continue

        all_kr_teams.add(hm)
        all_kr_teams.add(aw)
        if lg:
            kr_teams_by_league.setdefault(lg, set()).update([hm, aw])

        h1 = _safe_goal(r.get("전반득점_홈", ""))
        h2 = _safe_goal(r.get("후반득점_홈", ""))
        a1 = _safe_goal(r.get("전반득점_원", ""))
        a2 = _safe_goal(r.get("후반득점_원", ""))
        if None in (h1, h2, a1, a2):
            continue

        hs, as_ = h1 + h2, a1 + a2
        res_code = "홈승" if hs > as_ else ("무승부" if hs == as_ else "원정승")
        dt = _parse_date(r.get("날짜", r.get("경기날짜", "")))

        idx_by_pair.setdefault((hm, aw), []).append({
            "league": lg,
            "date": dt,
            "home_score": hs,
            "away_score": as_,
            "total_goals": hs + as_,
            "score_str": f"{hs}:{as_}",
            "result": res_code,
        })

    return idx_by_pair, kr_teams_by_league, sorted(all_kr_teams)


def _match_result(league, dt_fixed, kr_h, kr_a, idx_by_pair):
    """리그+날짜(±1일 자정 오차 허용) 기준으로 경기내용 결과 매칭"""
    if not kr_h or not kr_a:
        return None
    candidates = idx_by_pair.get((kr_h, kr_a), [])
    if not candidates:
        return None

    for c in candidates:
        if c["league"] == league and dt_fixed and c["date"] == dt_fixed:
            return c
    for c in candidates:
        if c["league"] == league and dt_fixed and c["date"] and abs((c["date"] - dt_fixed).days) <= 1:
            return c
    for c in candidates:
        if dt_fixed and c["date"] and abs((c["date"] - dt_fixed).days) <= 1:
            return c
    return None


def _save_team_mappings_and_sync(spreadsheet_id, new_mappings):
    """팀명매핑 시트에 신규 저장 + 18시고정배당 시트 빈 한글팀명 즉시 동기화"""
    client = get_gspread_client()
    if not client:
        return False, "구글 시트 연동 실패: Secrets 설정을 확인하세요."

    try:
        ss = client.open_by_key(spreadsheet_id)
        ws_map = ss.worksheet("팀명매핑")
        existing_vals = ws_map.get_all_values()
        if not existing_vals:
            ws_map.append_row(["영문팀명", "시트한글팀명", "리그명"], value_input_option="USER_ENTERED")
            existing_vals = [["영문팀명", "시트한글팀명", "리그명"]]

        existing_keys = set()
        for r in existing_vals[1:]:
            if len(r) >= 2 and r[0].strip():
                existing_keys.add((r[0].strip().lower(), r[2].strip() if len(r) >= 3 else ""))

        added = 0
        lookup_exact, lookup_fb = {}, {}
        for item in new_mappings:
            en, kr, lg = item["en"].strip(), item["kr"].strip(), item["lg"].strip()
            if not en or not kr:
                continue
            lookup_exact[(en.lower(), lg)] = kr
            lookup_fb[en.lower()] = kr
            if (en.lower(), lg) not in existing_keys:
                ws_map.append_row([en, kr, lg], value_input_option="USER_ENTERED")
                existing_keys.add((en.lower(), lg))
                added += 1

        ws_fixed = ss.worksheet("18시고정배당")
        f_vals = ws_fixed.get_all_values()
        batch_reqs = []
        synced_rows = 0
        for row_num, r in enumerate(f_vals[1:], start=2):
            if len(r) < 7:
                continue
            lg = r[1].strip()
            en_h = r[5].strip()
            en_a = r[6].strip()
            cur_kh = r[7].strip() if len(r) > 7 else ""
            cur_ka = r[8].strip() if len(r) > 8 else ""

            new_kh = cur_kh or lookup_exact.get((en_h.lower(), lg)) or lookup_fb.get(en_h.lower(), "")
            new_ka = cur_ka or lookup_exact.get((en_a.lower(), lg)) or lookup_fb.get(en_a.lower(), "")
            if new_kh != cur_kh or new_ka != cur_ka:
                batch_reqs.append({"range": f"H{row_num}:I{row_num}", "values": [[new_kh, new_ka]]})
                synced_rows += 1

        if batch_reqs:
            ws_fixed.batch_update(batch_reqs, value_input_option="USER_ENTERED")

        clear_sheet_cache()
        return True, f"팀명매핑 +{added}건 저장, 18시고정배당 {synced_rows}경기 한글팀명 즉시 반영 완료!"
    except Exception as e:
        return False, f"저장 중 오류: {e}"


def _calc_fav_info(oh, od, oa):
    """승/무/패 배당에서 정배(최저), 중배(중간), 역배(최고)와 각각의 마진제거 기대승률 반환"""
    if None in (oh, od, oa):
        return None
    triples = [("홈승", oh), ("무승부", od), ("원정승", oa)]
    sorted_t = sorted(triples, key=lambda x: x[1])
    inv_sum = (1.0 / oh) + (1.0 / od) + (1.0 / oa)
    if inv_sum <= 0:
        return None

    fav_side, fav_odd = sorted_t[0]
    mid_side, mid_odd = sorted_t[1]
    dog_side, dog_odd = sorted_t[2]
    return {
        "fav_side": fav_side, "fav_odd": fav_odd, "fav_fair_prob": ((1.0 / fav_odd) / inv_sum) * 100.0,
        "mid_side": mid_side, "mid_odd": mid_odd, "mid_fair_prob": ((1.0 / mid_odd) / inv_sum) * 100.0,
        "dog_side": dog_side, "dog_odd": dog_odd, "dog_fair_prob": ((1.0 / dog_odd) / inv_sum) * 100.0,
        "inv_sum": inv_sum,
    }


def _get_selected_odds(rec, sel_bm_opt):
    """선택된 기준(전체 10개사 평균 / 주요 7개사 평균 / 단일 업체)에 따른 (홈, 무, 원) 배당 반환"""
    if sel_bm_opt == AVG_ALL10_LABEL:
        target_bms = FIXED18_BOOKMAKERS
    elif sel_bm_opt == AVG_MAIN7_LABEL:
        target_bms = AUTO_7_BOOKMAKERS
    else:
        return rec["bm_odds"].get(sel_bm_opt, (None, None, None))

    hs, ds, as_ = [], [], []
    for bm in target_bms:
        oh, od, oa = rec["bm_odds"].get(bm, (None, None, None))
        if None not in (oh, od, oa):
            hs.append(oh)
            ds.append(od)
            as_.append(oa)
    if not hs:
        return (None, None, None)
    return (round(sum(hs) / len(hs), 3), round(sum(ds) / len(ds), 3), round(sum(as_) / len(as_), 3))


def _generate_fixed18_infographic_html(
    sel_league, sel_bm_opt, sel_ou, matched_cnt,
    fmd_raw, hda_raw, bm_raw_list, avg10_bm_row,
    bucket_raw_list, lg_raw_list, flow_fav_raw_list, theme_mode="dark"
):
    """네이버 카페 · 구글 블로그 100% 공용 18시 고정 배당 적중률 종합 보고서 (순수 HTML 단일 테이블 + 텍스트 게이지)"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "kpi_bg": "#111827" if is_dark else "#f1f5f9",
        "sec_bg": "#1e293b" if is_dark else "#cbd5e1",
        "sec_fg": "#38bdf8" if is_dark else "#1e293b",
        "th_bg": "#0f172a" if is_dark else "#e2e8f0",
        "th_fg": "#cbd5e1" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f8fafc",
        "avg_bg": "#1e293b" if is_dark else "#fef3c7",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_strong": "#475569" if is_dark else "#cbd5e1",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#475569",
        "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "green": "#34d399" if is_dark else "#047857",
        "red": "#fb7185" if is_dark else "#e11d48",
        "gold": "#fbbf24" if is_dark else "#d97706",
        "empty": "#334155" if is_dark else "#cbd5e1",
    }

    def _bar(pct, col, width_blocks=10):
        filled = max(1, min(width_blocks, int(round((pct / 100.0) * width_blocks))))
        empty = width_blocks - filled
        return (
            f"<span style='color:{col}; letter-spacing:1px;'>{'█' * filled}</span>"
            f"<span style='color:{p['empty']}; letter-spacing:1px;'>{'░' * empty}</span>"
        )

    fav_r = fmd_raw.get("fav")
    mid_r = fmd_raw.get("mid")
    dog_r = fmd_raw.get("dog")
    clean_bm_label = sel_bm_opt.replace("🌐 ", "").replace("📊 ", "")

    if fav_r and mid_r and dog_r:
        fmd_ratio_html = (
            f"<span style='color:{p['blue']};'>{fav_r['pct']:.1f}%</span>"
            f"<span style='color:{p['sub']};'> / </span>"
            f"<span style='color:{p['gold']};'>{mid_r['pct']:.1f}%</span>"
            f"<span style='color:{p['sub']};'> / </span>"
            f"<span style='color:{p['red']};'>{dog_r['pct']:.1f}%</span>"
        )
        fav_roi_fg = p["green"] if fav_r["roi"] >= 0 else p["red"]
        dog_roi_fg = p["green"] if dog_r["roi"] >= 0 else p["red"]
        fmd_roi_html = (
            f"<span style='color:{fav_roi_fg};'>{fav_r['roi']:+.1f}%</span>"
            f"<span style='color:{p['sub']};'> / </span>"
            f"<span style='color:{dog_roi_fg};'>{dog_r['roi']:+.1f}%</span>"
        )
        best_side = max(
            [("정배", fav_r["roi"]), ("중배", mid_r["roi"]), ("역배", dog_r["roi"])],
            key=lambda x: x[1]
        )
        line1 = (
            f"① <b style='color:{p['txt']};'>정·중·역배 출현 분포 ({clean_bm_label}):</b> "
            f"정배 <b style='color:{p['blue']};'>{fav_r['pct']:.1f}%</b> · "
            f"중배 <b style='color:{p['gold']};'>{mid_r['pct']:.1f}%</b> · "
            f"역배 <b style='color:{p['red']};'>{dog_r['pct']:.1f}%</b>이며, "
            f"최고 수익 구간은 <b style='color:{p['green']};'>{best_side[0]} (ROI {best_side[1]:+.1f}%)</b>입니다."
        )
    else:
        fmd_ratio_html = "-"
        fmd_roi_html = "-"
        line1 = f"① <b style='color:{p['txt']};'>정·중·역배 분포 ({clean_bm_label}):</b> 표본 누적 중입니다."

    best_bm = max(bm_raw_list, key=lambda x: (x["fav_pct"], x["roi"])) if bm_raw_list else None
    if best_bm:
        line2 = (
            f"② <b style='color:{p['txt']};'>업체별 정배 신뢰도 1위:</b> "
            f"<b style='color:{p['blue']};'>{best_bm['bm']}</b> "
            f"(정배 적중률 <b>{best_bm['fav_pct']:.1f}%</b> · {best_bm['n']}경기 · ROI <b>{best_bm['roi']:+.1f}%</b>)"
        )
    else:
        line2 = f"② <b style='color:{p['txt']};'>업체별 정배 신뢰도:</b> 표본 누적 중입니다."

    drop_flow = next((f for f in flow_fav_raw_list if "하락" in f["label"]), None)
    if drop_flow:
        line3 = (
            f"③ <b style='color:{p['txt']};'>마감 자금 유입(배당 하락) 효과:</b> "
            f"18시 대비 킥오프 직전 배당이 하락(-3%↓)한 정배의 실제 적중률은 "
            f"<b style='color:{p['green']};'>{drop_flow['act_pct']:.1f}%</b> "
            f"(ROI <b>{drop_flow['roi']:+.1f}%</b> · {drop_flow['n']}경기)입니다."
        )
    else:
        line3 = f"③ <b style='color:{p['txt']};'>마감 배당 흐름 검증:</b> 킥오프 직전 피나클 마감 배당 표본이 쌓이면 자금 유입 적중률이 자동 산출됩니다."

    summary_html = "<br>".join([line1, line2, line3])

    # [섹션 1] 정·중·역배 비율 & 적중률 · ROI
    fmd_trs = ""
    if fav_r and mid_r and dog_r:
        for idx_f, (lbl_f, d_f, col_f) in enumerate([
            ("🔵 정배 (최저배당)", fav_r, p["blue"]),
            ("🟡 중배 (중간배당)", mid_r, p["gold"]),
            ("🔴 역배 (최고배당)", dog_r, p["red"]),
        ]):
            bg = p["row1"] if idx_f % 2 == 0 else p["row2"]
            r_fg = p["green"] if d_f["roi"] >= 0 else p["red"]
            d_fg = p["blue"] if d_f["diff"] >= 0 else p["red"]
            fmd_trs += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 8px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{lbl_f}</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{d_f['hit']}/{d_f['n']}경기</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12px; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{_bar(d_f['pct'], col_f, 10)} <b style="color:{col_f};">{d_f['pct']:.1f}%</b></td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{d_f['avg_odd']:.2f}배</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; font-weight:800; color:{d_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{d_f['diff']:+.1f}%p</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{r_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{d_f['roi']:+.1f}%</td>
            </tr>
            """
        if hda_raw:
            fmd_trs += f"""
            <tr>
                <td colspan="6" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:8px 14px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd_strong']};">
                    <b style="color:{p['txt']};">📌 홈승/무/원정승 분포:</b>
                    &nbsp; 🏠 홈승 <b style="color:{p['blue']};">{hda_raw['홈승']['pct']:.1f}%</b> (ROI {hda_raw['홈승']['roi']:+.1f}%)
                    &nbsp;·&nbsp; ⚖️ 무승부 <b style="color:{p['gold']};">{hda_raw['무승부']['pct']:.1f}%</b> (ROI {hda_raw['무승부']['roi']:+.1f}%)
                    &nbsp;·&nbsp; 🚗 원정승 <b style="color:{p['red']};">{hda_raw['원정승']['pct']:.1f}%</b> (ROI {hda_raw['원정승']['roi']:+.1f}%)
                </td>
            </tr>
            """
    else:
        fmd_trs = f"<tr><td colspan='6' bgcolor='{p['row1']}' style='padding:10px; text-align:center; color:{p['sub']}; font-size:12px;'>표본 없음</td></tr>"

    # [섹션 2] 해외 10개사별 정·중·역배 적중률 비교 (자동/AI 표기 완전 제거)
    bm_trs = ""
    for i, b in enumerate(bm_raw_list, 1):
        bg = p["row1"] if i % 2 == 1 else p["row2"]
        r_fg = p["green"] if b["roi"] >= 0 else p["red"]
        b_col = p["blue"] if b["fav_pct"] >= 55 else (p["gold"] if b["fav_pct"] >= 45 else p["red"])
        bm_trs += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 8px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']};">{b['bm']}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{b['n']}전</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12px; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{_bar(b['fav_pct'], b_col, 10)} <b style="color:{b_col};">{b['fav_pct']:.1f}%</b></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; font-weight:700; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd']};">{b['mid_pct']:.1f}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; font-weight:700; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd']};">{b['dog_pct']:.1f}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{r_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{b['roi']:+.1f}%</td>
        </tr>
        """
    if avg10_bm_row:
        ar_fg = p["green"] if avg10_bm_row["roi"] >= 0 else p["red"]
        bm_trs += f"""
        <tr>
            <td bgcolor="{p['avg_bg']}" style="background-color:{p['avg_bg']}; padding:9px 8px; font-size:12.5px; font-weight:900; color:{p['gold']}; text-align:left; border-top:2px solid {p['bd_strong']}; border-bottom:1px solid {p['bd_strong']};">{AVG_ALL10_LABEL}</td>
            <td bgcolor="{p['avg_bg']}" style="background-color:{p['avg_bg']}; padding:9px 4px; font-size:12px; font-weight:800; color:{p['txt']}; text-align:center; border-top:2px solid {p['bd_strong']}; border-bottom:1px solid {p['bd_strong']};">{avg10_bm_row['n']}전</td>
            <td bgcolor="{p['avg_bg']}" style="background-color:{p['avg_bg']}; padding:9px 6px; font-size:12px; text-align:center; border-top:2px solid {p['bd_strong']}; border-bottom:1px solid {p['bd_strong']}; white-space:nowrap;">{_bar(avg10_bm_row['fav_pct'], p['gold'], 10)} <b style="color:{p['gold']};">{avg10_bm_row['fav_pct']:.1f}%</b></td>
            <td bgcolor="{p['avg_bg']}" style="background-color:{p['avg_bg']}; padding:9px 4px; font-size:12px; font-weight:800; color:{p['gold']}; text-align:center; border-top:2px solid {p['bd_strong']}; border-bottom:1px solid {p['bd_strong']};">{avg10_bm_row['mid_pct']:.1f}%</td>
            <td bgcolor="{p['avg_bg']}" style="background-color:{p['avg_bg']}; padding:9px 4px; font-size:12px; font-weight:800; color:{p['red']}; text-align:center; border-top:2px solid {p['bd_strong']}; border-bottom:1px solid {p['bd_strong']};">{avg10_bm_row['dog_pct']:.1f}%</td>
            <td bgcolor="{p['avg_bg']}" style="background-color:{p['avg_bg']}; padding:9px 4px; font-size:12.5px; font-weight:900; color:{ar_fg}; text-align:center; border-top:2px solid {p['bd_strong']}; border-bottom:1px solid {p['bd_strong']};">{avg10_bm_row['roi']:+.1f}%</td>
        </tr>
        """

    # [섹션 3] 배당 구간별 적중률
    bk_trs = ""
    for i, bk in enumerate(bucket_raw_list, 1):
        bg = p["row1"] if i % 2 == 1 else p["row2"]
        r_fg = p["green"] if bk["roi"] >= 0 else p["red"]
        d_fg = p["blue"] if bk["diff"] >= 0 else p["red"]
        bk_trs += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']};">{bk['label']}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{bk['hit']}/{bk['n']}건</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12px; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{_bar(bk['act_pct'], p['blue'], 10)} <b style="color:{p['txt']};">{bk['act_pct']:.1f}%</b></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; color:{p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">{bk['exp_pct']:.1f}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; font-weight:800; color:{d_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{bk['diff']:+.1f}%p</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{r_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{bk['roi']:+.1f}%</td>
        </tr>
        """

    # [섹션 4] 리그별 정·중·역배 & 선택 기준점 언오버율
    lg_trs = ""
    for i, lg in enumerate(lg_raw_list, 1):
        bg = p["row1"] if i % 2 == 1 else p["row2"]
        r_fg = p["green"] if lg["roi"] >= 0 else p["red"]
        ov_fg = p["red"] if lg["ov_pct"] >= 55 else (p["blue"] if lg["ov_pct"] <= 45 else p["txt"])
        lg_trs += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 8px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{lg['league']} <span style="font-size:11px; font-weight:600; color:{p['sub']};">({lg['n']}전)</span></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12.5px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']};">{lg['fav_pct']:.1f}% ({lg['fav_hit']}승)</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; font-weight:700; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd']};">{lg['mid_pct']:.1f}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; font-weight:700; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd']};">{lg['dog_pct']:.1f}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{r_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{lg['roi']:+.1f}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{ov_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{lg['ov_pct']:.1f}%</td>
        </tr>
        """

    # [섹션 5] 마감 배당 흐름 검증
    fl_trs = ""
    if flow_fav_raw_list:
        for i, fl in enumerate(flow_fav_raw_list, 1):
            bg = p["row1"] if i % 2 == 1 else p["row2"]
            r_fg = p["green"] if fl["roi"] >= 0 else p["red"]
            fl_trs += f"""
            <tr>
                <td colspan="3" bgcolor="{bg}" style="background-color:{bg}; padding:8px 10px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']};">{fl['label']}</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{fl['n']}전</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']};">{fl['act_pct']:.1f}%</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{r_fg}; text-align:center; border-bottom:1px solid {p['bd']};">{fl['roi']:+.1f}%</td>
            </tr>
            """
    else:
        fl_trs = f"""
        <tr>
            <td colspan="6" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:10px; font-size:12px; color:{p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">
                킥오프 직전 피나클 마감 배당까지 함께 수집된 종료 경기 표본 누적 중
            </td>
        </tr>
        """

    now_str = datetime.now().strftime("%Y.%m.%d")
    disclaimer_lines = (
        "• 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>"
        "• 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>"
        "• 제공되는 모든 통계 지표는 과거 18시 고정 배당 및 마감 흐름을 기반으로 한 순수 참고용 통계 자료이며, 특정 결과의 적중을 확정·보장하지 않습니다.<br>"
        "• 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속됩니다."
    )

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="6" bgcolor="#0f172a" style="background-color: #0f172a; padding: 18px 20px; text-align: left;">
                <div style="font-size: 12px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🎯 18:00 FIXED ODDS ACCURACY REPORT ({sel_league} · {now_str} 기준)</div>
                <div style="font-size: 22px; font-weight: 800; color: #ffffff;">해외 10개사 18시 고정 배당 적중률 &amp; 정·중·역배 검증 리포트</div>
                <div style="font-size: 12px; color: #cbd5e1; margin-top: 4px;">배트맨 대상 리그 {matched_cnt}경기 누적 검증 · 상세 기준: <b>{clean_bm_label}</b> · 언오버 기준: <b>{sel_ou}</b></div>
            </td>
        </tr>
        <tr>
            <td colspan="2" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 13px 8px; text-align: center; border-right: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                <div style="font-size: 11.5px; color: {p['sub']}; font-weight: 700;">📊 검증 완료 표본</div>
                <div style="font-size: 18px; font-weight: 900; color: {p['txt']}; margin-top: 3px;">{matched_cnt}경기</div>
                <div style="font-size: 11px; color: {p['sub']};">대상: {sel_league}</div>
            </td>
            <td colspan="2" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 13px 8px; text-align: center; border-right: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                <div style="font-size: 11.5px; color: {p['sub']}; font-weight: 700;">⚖️ 정배 / 중배 / 역배 비율</div>
                <div style="font-size: 16px; font-weight: 900; margin-top: 4px; white-space: nowrap;">{fmd_ratio_html}</div>
                <div style="font-size: 11px; color: {p['sub']}; margin-top: 2px;">실제 경기 결과 분포</div>
            </td>
            <td colspan="2" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 13px 8px; text-align: center; border-bottom: 1px solid {p['bd_strong']};">
                <div style="font-size: 11.5px; color: {p['sub']}; font-weight: 700;">💰 정배 / 역배 ROI</div>
                <div style="font-size: 17px; font-weight: 900; margin-top: 3px; white-space: nowrap;">{fmd_roi_html}</div>
                <div style="font-size: 11px; color: {p['sub']};">균등 금액 베팅 기준</div>
            </td>
        </tr>
        <tr>
            <td colspan="6" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 12px 18px; font-size: 13px; color: {p['body']}; line-height: 1.85; border-bottom: 1px solid {p['bd_strong']}; text-align: left;">
                <div style="font-size: 12px; font-weight: 800; color: {p['gold']}; margin-bottom: 4px;">✍️ 18시 고정 배당 검증 3줄 핵심 총평</div>
                {summary_html}
            </td>
        </tr>
        <tr>
            <th colspan="6" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 16px; font-size: 13.5px; color: {p['sec_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">
                1️⃣ [{clean_bm_label}] 정배 · 중배 · 역배 비율 &amp; 적중률 · ROI 분석
            </th>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['th_fg']}; text-align: left;">구분</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">적중/전체</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">실제 출현 비율</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">평균 배당</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">기대대비</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">균등 ROI</th>
        </tr>
        {fmd_trs}
        <tr>
            <th colspan="6" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 16px; font-size: 13.5px; color: {p['sec_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                2️⃣ 해외 10개사별 18시 정·중·역배 적중률 &amp; ROI 비교
            </th>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['th_fg']}; text-align: left;">배당 업체</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">표본</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">정배 적중률</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">중배 비율</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">역배 비율</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">정배 ROI</th>
        </tr>
        {bm_trs}
        <tr>
            <th colspan="6" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 16px; font-size: 13.5px; color: {p['sec_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                3️⃣ [{clean_bm_label}] 18시 배당 구간별 실제 적중률 &amp; ROI
            </th>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">배당 구간</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">적중/표본</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">실제 적중률</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">기대승률</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">기대대비</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">균등 ROI</th>
        </tr>
        {bk_trs}
        <tr>
            <th colspan="6" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 16px; font-size: 13.5px; color: {p['sec_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                4️⃣ 리그별 [{clean_bm_label}] 정·중·역배 비율 &amp; {sel_ou} 오버율
            </th>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['th_fg']}; text-align: left;">리그명 (표본)</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">정배 적중률</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">중배 비율</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">역배 비율</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">정배 ROI</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">{sel_ou} 오버율</th>
        </tr>
        {lg_trs}
        <tr>
            <th colspan="6" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 16px; font-size: 13.5px; color: {p['sec_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                5️⃣ 18시 배당 vs 킥오프 직전 피나클 마감 배당 흐름 검증 (정배 기준)
            </th>
        </tr>
        <tr>
            <th colspan="3" bgcolor="{p['th_bg']}" style="padding: 8px 10px; font-size: 12px; color: {p['th_fg']}; text-align: left;">마감 배당 변동 구간</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">경기수</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">적중률</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 4px; font-size: 12px; color: {p['th_fg']}; text-align: center;">18시 ROI</th>
        </tr>
        {fl_trs}
        <tr>
            <th colspan="6" bgcolor="#0f172a" style="background-color: #0f172a; padding: 9px 16px; font-size: 13px; color: #fbbf24; text-align: left; border-top: 1px solid {p['bd_strong']};">
                📖 처음 보시는 분들을 위한 정·중·역배 및 18시 배당 쉬운 설명서
            </th>
        </tr>
        <tr>
            <td colspan="6" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 12px 18px; font-size: 12.5px; color: {p['body']}; line-height: 1.8; text-align: left;">
                <b style="color: {p['txt']};">① 정배 · 중배 · 역배란?</b> 각 경기의 승·무·패 배당 중 가장 낮은 배당을 <b>정배</b>, 중간 배당을 <b>중배</b>, 가장 높은 배당을 <b>역배</b>로 분류해 실제 출현 비율과 수익률(ROI)을 비교합니다.<br>
                <b style="color: {p['txt']};">② 기대대비(%p) &amp; ROI:</b> 마진을 제거한 이론 기대승률보다 실제 적중률이 높으면(+), 그리고 ROI가 (+)면 해당 구간에 실제 가치가 있다는 신호입니다.<br>
                <b style="color: {p['txt']};">③ 마감 배당 하락(-3%↓):</b> 오후 6시보다 킥오프 직전 피나클 배당이 3% 이상 내려갔다면, 경기 직전 스마트 머니(자금)가 강하게 유입됐다는 뜻입니다.
            </td>
        </tr>
        <tr>
            <td colspan="6" bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 11px 16px; font-size: 11px; color: {p['sub']}; line-height: 1.7; text-align: left; border-top: 1px solid {p['bd']};">
                <div style="font-weight: 800; color: {p['txt']}; margin-bottom: 3px;">⚖️ 이용 안내 및 법적 면책 조항</div>
                {disclaimer_lines}
            </td>
        </tr>
    </table>
    """
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================

def render_tab10(spreadsheet_id):
    st.subheader("🎯 18시 고정 배당 적중률 판독기 (해외 10개사 · 정·중·역배 · 언오버 · 마감흐름 검증)")

    df_fixed = load_sheet_data("18시고정배당", spreadsheet_id)
    df_stats = load_sheet_data("경기내용", spreadsheet_id)
    df_map = load_sheet_data("팀명매핑", spreadsheet_id)

    if df_fixed is None or df_fixed.empty or "event_id" not in df_fixed.columns:
        st.info(
            "📭 아직 `18시고정배당` 시트에 누적된 경기가 없습니다.\n\n"
            "매일 한국시간 **오후 6시(18:00)**에 향후 24시간 경기가 자동으로 수집되며, "
            "경기가 쌓이고 `경기내용` 시트에 결과가 입력되면 이곳에서 10개사 적중률 통계가 자동으로 계산됩니다."
        )
        return

    # 0) 배당 수집 전용 리그 (적중률 제외 / 복구) 실시간 관리 UI
    sheet_leagues = (
        df_fixed["리그명"].dropna().astype(str).str.strip().unique().tolist()
        if "리그명" in df_fixed.columns else []
    )
    all_league_options = sorted({lg for lg in sheet_leagues if lg} | set(DEFAULT_ARCHIVE_LEAGUES))

    if "t10_excluded_leagues" not in st.session_state:
        st.session_state["t10_excluded_leagues"] = [
            lg for lg in DEFAULT_ARCHIVE_LEAGUES if lg in all_league_options
        ]
    else:
        st.session_state["t10_excluded_leagues"] = [
            lg for lg in st.session_state["t10_excluded_leagues"] if lg in all_league_options
        ]

    def _cb_reset_excluded():
        st.session_state["t10_excluded_leagues"] = [
            lg for lg in DEFAULT_ARCHIVE_LEAGUES if lg in all_league_options
        ]

    def _cb_clear_excluded():
        st.session_state["t10_excluded_leagues"] = []

    def _cb_restore_single_league(target_lg):
        st.session_state["t10_excluded_leagues"] = [
            lg for lg in st.session_state.get("t10_excluded_leagues", []) if lg != target_lg
        ]

    excluded_preview = st.session_state["t10_excluded_leagues"]
    excluded_label = ", ".join(excluded_preview) if excluded_preview else "없음 (전체 리그 포함)"
    st.caption(
        "매일 18:00 수집되는 해외 10개사 배당을 `경기내용` 최종 스코어와 연동해 적중률과 수익률(ROI)을 검증합니다. "
        f"*(현재 수집전용 제외 리그: `{excluded_label}`)*"
    )

    with st.expander(f"⚙️ 배당 수집 전용 리그 설정 — 적중률 제외 / 복구 ({len(excluded_preview)}개 리그 제외 중)", expanded=False):
        st.caption("배트맨에 새 리그가 추가되면 아래 목록에서 해당 리그의 `×`를 누르거나 복구 버튼을 눌러 즉시 적중률 통계에 포함할 수 있습니다.")
        st.multiselect(
            "📦 적중률 통계에서 제외할 리그 (배당만 수집)",
            options=all_league_options,
            key="t10_excluded_leagues",
        )
        ec1, ec2 = st.columns(2)
        ec1.button("🔄 기본값 복원 (포르투갈·벨기에·튀르키예 제외)", on_click=_cb_reset_excluded, use_container_width=True, key="btn_t10_reset_ex")
        ec2.button("✅ 전체 리그 적중률에 포함 (제외 모두 해제)", on_click=_cb_clear_excluded, use_container_width=True, key="btn_t10_clear_ex")

    excluded_set = set(st.session_state.get("t10_excluded_leagues", []))

    exact_map, fallback_map = _build_team_map(df_map)
    idx_by_pair, kr_teams_by_league, all_kr_teams = _build_results_index(df_stats)

    # 1) 배트맨 대상 리그(records) vs 배당 수집 전용 리그(archive_records) 자동 분리
    records = []
    archive_records = []
    unmapped_teams = {}

    for _, row in df_fixed.iterrows():
        ev_id = str(row.get("event_id", "")).strip()
        if not ev_id:
            continue
        lg = str(row.get("리그명", "")).strip()
        dt_str = str(row.get("경기날짜", "")).strip()
        dt_obj = _parse_date(dt_str)
        ko_str = str(row.get("시작시간(KST)", "")).strip()
        en_h = str(row.get("홈팀(영문)", "")).strip()
        en_a = str(row.get("원정팀(영문)", "")).strip()

        kr_h = str(row.get("홈팀(한글)", "")).strip()
        kr_a = str(row.get("원정팀(한글)", "")).strip()
        if not kr_h and en_h:
            kr_h = exact_map.get((en_h.lower(), lg)) or fallback_map.get(en_h.lower(), "")
        if not kr_a and en_a:
            kr_a = exact_map.get((en_a.lower(), lg)) or fallback_map.get(en_a.lower(), "")

        bm_odds = {}
        for bm in FIXED18_BOOKMAKERS:
            oh = _safe_float(row.get(f"{bm}_홈", ""))
            od = _safe_float(row.get(f"{bm}_무", ""))
            oa = _safe_float(row.get(f"{bm}_원", ""))
            bm_odds[bm] = (oh, od, oa)

        pin_close = (
            _safe_float(row.get("피나클마감_홈", "")),
            _safe_float(row.get("피나클마감_무", "")),
            _safe_float(row.get("피나클마감_원", "")),
        )

        # 배당 수집 전용 제외 리그면 별도 보관 (미매핑·적중률 통계에서 제외)
        if lg in excluded_set:
            archive_records.append({
                "league": lg, "date_str": dt_str, "kickoff": ko_str,
                "en_h": en_h, "en_a": en_a, "bm_odds": bm_odds, "pin_close": pin_close,
            })
            continue

        if en_h and not kr_h:
            unmapped_teams[(en_h, lg)] = unmapped_teams.get((en_h, lg), 0) + 1
        if en_a and not kr_a:
            unmapped_teams[(en_a, lg)] = unmapped_teams.get((en_a, lg), 0) + 1

        matched = _match_result(lg, dt_obj, kr_h, kr_a, idx_by_pair)
        if not kr_h or not kr_a:
            m_status = "팀명미매핑"
        elif matched:
            m_status = "결과매칭"
        else:
            m_status = "결과대기"

        records.append({
            "event_id": ev_id, "league": lg, "date_str": dt_str, "kickoff": ko_str,
            "en_h": en_h, "en_a": en_a, "kr_h": kr_h, "kr_a": kr_a,
            "status": m_status,
            "score_str": matched["score_str"] if matched else "-",
            "total_goals": matched["total_goals"] if matched else None,
            "result": matched["result"] if matched else None,
            "bm_odds": bm_odds, "pin_close": pin_close,
            "collected_18": str(row.get("18시수집시각(KST)", "")).strip(),
            "collected_close": str(row.get("마감수집시각(KST)", "")).strip(),
        })

    total_cnt = len(records)
    matched_recs = [r for r in records if r["status"] == "결과매칭"]
    matched_cnt = len(matched_recs)
    unmapped_cnt = len(unmapped_teams)

    # 상단 요약 KPI
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("배트맨 대상 누적", f"{total_cnt}경기")
    k2.metric("결과 매칭 완료", f"{matched_cnt}경기")
    k3.metric("미매핑 영문팀", f"{unmapped_cnt}팀")
    k4.metric(f"수집전용({len(excluded_set)}개리그)", f"{len(archive_records)}경기")

    avg_fav_hits, avg_fav_tot = 0, 0
    for r in matched_recs:
        fi = _calc_fav_info(*_get_selected_odds(r, AVG_ALL10_LABEL))
        if fi:
            avg_fav_tot += 1
            if r["result"] == fi["fav_side"]:
                avg_fav_hits += 1
    avg_fav_rate = f"{(avg_fav_hits / avg_fav_tot * 100):.1f}%" if avg_fav_tot > 0 else "-"
    k5.metric("10개사 평균 정배 적중률", avg_fav_rate, f"{avg_fav_hits}/{avg_fav_tot}" if avg_fav_tot else None)

    # 2) 미매핑 영문팀 원클릭 정리 (배트맨 대상 리그만 표시)
    with st.expander(f"🔗 미매핑 영문팀 원클릭 한글 연결 ({unmapped_cnt}팀 대기 · 수집전용 제외)", expanded=(unmapped_cnt > 0)):
        if unmapped_cnt == 0:
            st.success("✅ 현재 배트맨 대상 리그의 모든 팀 한글 매핑이 완료되었습니다.")
        else:
            st.caption("기존 `경기내용` 시트의 한글팀명을 고르거나 직접 입력한 뒤 저장하면 `팀명매핑`과 `18시고정배당`에 즉시 반영됩니다.")
            sorted_unmapped = sorted(unmapped_teams.keys(), key=lambda x: (x[1], x[0]))
            mapping_inputs = []
            for idx_u, (en_nm, lg_nm) in enumerate(sorted_unmapped):
                lg_teams = sorted(kr_teams_by_league.get(lg_nm, set()))
                other_teams = [t for t in all_kr_teams if t not in lg_teams]
                options = ["(선택 안 함)"] + lg_teams + (["--- 타 리그 팀 ---"] + other_teams if other_teams else [])

                c_u1, c_u2, c_u3 = st.columns([2.2, 2.5, 2.0])
                c_u1.markdown(f"**[{lg_nm}]** `{en_nm}`")
                sel_kr = c_u2.selectbox(
                    "시트 기존 팀명 선택", options, index=0,
                    key=f"t10_sel_{idx_u}_{en_nm}_{lg_nm}", label_visibility="collapsed"
                )
                manual_kr = c_u3.text_input(
                    "직접 입력", value="", placeholder="목록에 없으면 직접 입력",
                    key=f"t10_txt_{idx_u}_{en_nm}_{lg_nm}", label_visibility="collapsed"
                )
                final_kr = manual_kr.strip() or ("" if sel_kr in ("(선택 안 함)", "--- 타 리그 팀 ---") else sel_kr)
                if final_kr:
                    mapping_inputs.append({"en": en_nm, "kr": final_kr, "lg": lg_nm})

            if st.button("💾 선택한 팀명매핑 저장 & 18시고정배당 즉시 반영", type="primary", use_container_width=True, key="btn_t10_save_map"):
                if not mapping_inputs:
                    st.warning("⚠️ 연결할 한글 팀명을 1개 이상 선택하거나 입력해 주세요.")
                else:
                    ok, msg = _save_team_mappings_and_sync(spreadsheet_id, mapping_inputs)
                    if ok:
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    st.markdown("---")

    # 3) 분석 필터 (리그 / 기준 업체·평균 / 언오버 기준점 1.5~6.5 / 테마)
    leagues_avail = ["전체 (배트맨 대상)"] + sorted({r["league"] for r in records if r["league"]})
    fc1, fc2, fc3, fc4 = st.columns([1.2, 1.4, 0.9, 1.0])
    sel_league = fc1.selectbox("🏆 분석 대상 리그", leagues_avail, index=0, key="t10_filter_league")
    sel_bm_opt = fc2.selectbox("🏢 상세 분석 기준 (평균 / 개별 업체)", BM_SELECT_OPTIONS, index=0, key="t10_filter_bm")
    sel_ou = float(fc3.selectbox("⚡ 언오버 기준점", OU_LINE_OPTIONS, index=OU_LINE_OPTIONS.index(2.5), key="t10_ou_line"))
    theme_choice = fc4.radio("🎨 리포트 테마", ["🌙 다크", "☀️ 라이트"], index=0, horizontal=True, key="t10_theme_mode")
    theme_mode = "dark" if "다크" in theme_choice else "light"

    filtered_recs = [r for r in records if sel_league.startswith("전체") or r["league"] == sel_league]
    filtered_matched = [r for r in filtered_recs if r["status"] == "결과매칭"]

    if not filtered_matched:
        st.info(
            "💡 선택한 조건에서 `경기내용` 시트와 매칭된 종료 경기가 아직 없습니다. "
            "경기가 끝나고 `경기내용` 시트에 최종 스코어를 입력하면 아래 5가지 적중률 통계와 인포그래픽 보고서가 자동으로 생성됩니다."
        )
    else:
        # [통계 1] 선택 기준 정배 · 중배 · 역배 비율 & 적중률 · ROI 분석
        st.markdown(f"### 1️⃣ [{sel_bm_opt}] 정배 · 중배 · 역배 비율 & 적중률 · ROI 분석")
        fmd_acc = {
            "fav": {"n": 0, "hit": 0, "odd_sum": 0.0, "ret": 0.0, "prob_sum": 0.0},
            "mid": {"n": 0, "hit": 0, "odd_sum": 0.0, "ret": 0.0, "prob_sum": 0.0},
            "dog": {"n": 0, "hit": 0, "odd_sum": 0.0, "ret": 0.0, "prob_sum": 0.0},
        }
        side_acc = {s: {"n": 0, "hit": 0, "ret": 0.0} for s in ("홈승", "무승부", "원정승")}

        for r in filtered_matched:
            oh, od, oa = _get_selected_odds(r, sel_bm_opt)
            fi = _calc_fav_info(oh, od, oa)
            if not fi:
                continue

            for s_name, s_odd in (("홈승", oh), ("무승부", od), ("원정승", oa)):
                side_acc[s_name]["n"] += 1
                if r["result"] == s_name:
                    side_acc[s_name]["hit"] += 1
                    side_acc[s_name]["ret"] += s_odd

            for k_fmd, side_k, odd_k, prob_k in (
                ("fav", fi["fav_side"], fi["fav_odd"], fi["fav_fair_prob"]),
                ("mid", fi["mid_side"], fi["mid_odd"], fi["mid_fair_prob"]),
                ("dog", fi["dog_side"], fi["dog_odd"], fi["dog_fair_prob"]),
            ):
                fmd_acc[k_fmd]["n"] += 1
                fmd_acc[k_fmd]["odd_sum"] += odd_k
                fmd_acc[k_fmd]["prob_sum"] += prob_k
                if r["result"] == side_k:
                    fmd_acc[k_fmd]["hit"] += 1
                    fmd_acc[k_fmd]["ret"] += odd_k

        fmd_raw = {}
        fmd_rows = []
        for k_fmd, lbl_fmd in (("fav", "🔵 정배 (최저배당)"), ("mid", "🟡 중배 (중간배당)"), ("dog", "🔴 역배 (최고배당)")):
            d = fmd_acc[k_fmd]
            if d["n"] > 0:
                pct = (d["hit"] / d["n"]) * 100.0
                exp_p = d["prob_sum"] / d["n"]
                avg_o = d["odd_sum"] / d["n"]
                roi_v = ((d["ret"] - d["n"]) / d["n"]) * 100.0
                fmd_raw[k_fmd] = {
                    "n": d["n"], "hit": d["hit"], "pct": pct, "avg_odd": avg_o,
                    "exp_pct": exp_p, "diff": pct - exp_p, "roi": roi_v,
                }
                fmd_rows.append({
                    "구분": lbl_fmd,
                    "적중 / 전체": f"{d['hit']} / {d['n']}경기",
                    "실제 출현 비율": f"{pct:.1f}%",
                    "평균 배당": f"{avg_o:.2f}배",
                    "기대승률": f"{exp_p:.1f}%",
                    "기대 대비": f"{pct - exp_p:+.1f}%p",
                    "균등베팅 ROI": f"{roi_v:+.1f}%",
                })
        if fmd_rows:
            st.dataframe(pd.DataFrame(fmd_rows), use_container_width=True, hide_index=True)

        hda_raw = {}
        s_rows = []
        for s_name in ("홈승", "무승부", "원정승"):
            ss_i = side_acc[s_name]
            if ss_i["n"] > 0:
                sp = (ss_i["hit"] / ss_i["n"]) * 100.0
                sr = ((ss_i["ret"] - ss_i["n"]) / ss_i["n"]) * 100.0
                hda_raw[s_name] = {"pct": sp, "roi": sr}
                s_rows.append({
                    "결과 구분": s_name, "경기 수": ss_i["n"], "적중 수": ss_i["hit"],
                    "실제 비율": f"{sp:.1f}%", "균등베팅 ROI": f"{sr:+.1f}%",
                })
        if s_rows:
            st.caption(f"[{sel_bm_opt}] 홈승 / 무승부 / 원정승 전체 분포 및 ROI")
            st.dataframe(pd.DataFrame(s_rows), use_container_width=True, hide_index=True)

        st.markdown("---")

        # [통계 2] 해외 10개사별 18시 정·중·역배 적중률 & ROI 비교 (자동/AI 표기 없음)
        st.markdown("### 2️⃣ 해외 10개사별 18시 정·중·역배 적중률 & ROI 비교")
        bm_rows, bm_raw_list = [], []
        for bm in FIXED18_BOOKMAKERS:
            n_tot, fav_hit, mid_hit, dog_hit = 0, 0, 0, 0
            fav_ret, fav_prob_sum = 0.0, 0.0
            for r in filtered_matched:
                fi = _calc_fav_info(*r["bm_odds"][bm])
                if not fi:
                    continue
                n_tot += 1
                fav_prob_sum += fi["fav_fair_prob"]
                if r["result"] == fi["fav_side"]:
                    fav_hit += 1
                    fav_ret += fi["fav_odd"]
                elif r["result"] == fi["mid_side"]:
                    mid_hit += 1
                else:
                    dog_hit += 1
            if n_tot > 0:
                fav_p = (fav_hit / n_tot) * 100.0
                mid_p = (mid_hit / n_tot) * 100.0
                dog_p = (dog_hit / n_tot) * 100.0
                exp_p = fav_prob_sum / n_tot
                roi_p = ((fav_ret - n_tot) / n_tot) * 100.0
                bm_raw_list.append({
                    "bm": bm, "n": n_tot, "hit": fav_hit,
                    "fav_pct": fav_p, "mid_pct": mid_p, "dog_pct": dog_p,
                    "exp_pct": exp_p, "diff": fav_p - exp_p, "roi": roi_p,
                })
                bm_rows.append({
                    "배당 업체": bm,
                    "표본(경기)": n_tot,
                    "정배 적중": f"{fav_hit}승 ({fav_p:.1f}%)",
                    "중배 비율": f"{mid_p:.1f}%",
                    "역배 비율": f"{dog_p:.1f}%",
                    "기대승률(마진제거)": f"{exp_p:.1f}%",
                    "기대 대비": f"{fav_p - exp_p:+.1f}%p",
                    "정배 ROI": f"{roi_p:+.1f}%",
                })

        # 전체 10개사 평균 요약 행 산출
        avg10_bm_row = None
        a10_n = a10_fh = a10_mh = a10_dh = 0
        a10_ret = 0.0
        for r in filtered_matched:
            fi10 = _calc_fav_info(*_get_selected_odds(r, AVG_ALL10_LABEL))
            if not fi10:
                continue
            a10_n += 1
            if r["result"] == fi10["fav_side"]:
                a10_fh += 1
                a10_ret += fi10["fav_odd"]
            elif r["result"] == fi10["mid_side"]:
                a10_mh += 1
            else:
                a10_dh += 1
        if a10_n > 0:
            avg10_bm_row = {
                "n": a10_n,
                "fav_pct": (a10_fh / a10_n) * 100.0,
                "mid_pct": (a10_mh / a10_n) * 100.0,
                "dog_pct": (a10_dh / a10_n) * 100.0,
                "roi": ((a10_ret - a10_n) / a10_n) * 100.0,
            }
            bm_rows.append({
                "배당 업체": AVG_ALL10_LABEL,
                "표본(경기)": a10_n,
                "정배 적중": f"{a10_fh}승 ({avg10_bm_row['fav_pct']:.1f}%)",
                "중배 비율": f"{avg10_bm_row['mid_pct']:.1f}%",
                "역배 비율": f"{avg10_bm_row['dog_pct']:.1f}%",
                "기대승률(마진제거)": "-",
                "기대 대비": "-",
                "정배 ROI": f"{avg10_bm_row['roi']:+.1f}%",
            })

        if bm_rows:
            st.dataframe(pd.DataFrame(bm_rows), use_container_width=True, hide_index=True)

        st.markdown("---")

        # [통계 3] 선택 기준 배당 구간별 적중률 & ROI
        st.markdown(f"### 3️⃣ [{sel_bm_opt}] 18시 배당 구간별 실제 승률 & ROI")
        bucket_mode = st.radio(
            "집계 기준",
            ["승/무/패 전체 선택지 기준 (표본 3배·구간 정밀 검증)", "18시 정배(최저배당)만 기준"],
            horizontal=True,
            key="t10_bucket_mode"
        )
        bucket_stats = {lbl: {"n": 0, "hit": 0, "ret": 0.0, "prob_sum": 0.0} for _, lbl in ODD_BUCKETS}

        for r in filtered_matched:
            oh, od, oa = _get_selected_odds(r, sel_bm_opt)
            fi = _calc_fav_info(oh, od, oa)
            if not fi:
                continue

            items = [("홈승", oh), ("무승부", od), ("원정승", oa)] if bucket_mode.startswith("승/무/패") else [(fi["fav_side"], fi["fav_odd"])]
            for s_name, s_odd in items:
                lbl = _get_bucket_label(s_odd)
                bucket_stats[lbl]["n"] += 1
                bucket_stats[lbl]["prob_sum"] += ((1.0 / s_odd) / fi["inv_sum"]) * 100.0
                if r["result"] == s_name:
                    bucket_stats[lbl]["hit"] += 1
                    bucket_stats[lbl]["ret"] += s_odd

        b_rows, bucket_raw_list = [], []
        for _, lbl in ODD_BUCKETS:
            st_b = bucket_stats[lbl]
            if st_b["n"] == 0:
                continue
            act_p = (st_b["hit"] / st_b["n"]) * 100.0
            exp_p = st_b["prob_sum"] / st_b["n"]
            roi_p = ((st_b["ret"] - st_b["n"]) / st_b["n"]) * 100.0
            bucket_raw_list.append({
                "label": lbl, "n": st_b["n"], "hit": st_b["hit"],
                "act_pct": act_p, "exp_pct": exp_p, "diff": act_p - exp_p, "roi": roi_p,
            })
            b_rows.append({
                "18시 배당 구간": lbl, "표본(건)": st_b["n"], "적중(건)": st_b["hit"],
                "실제 적중률": f"{act_p:.1f}%", "기대승률(마진제거)": f"{exp_p:.1f}%",
                "기대 대비": f"{act_p - exp_p:+.1f}%p", "균등베팅 ROI": f"{roi_p:+.1f}%",
            })
        if b_rows:
            st.dataframe(pd.DataFrame(b_rows), use_container_width=True, hide_index=True)
        else:
            st.caption(f"[{sel_bm_opt}] 배당이 기록된 종료 경기가 아직 없습니다.")

        st.markdown("---")

        # [통계 4] 리그별 정·중·역배 비율 & 선택 기준점 언오버율 (신규 리그 자동 반영)
        st.markdown(f"### 4️⃣ 리그별 [{sel_bm_opt}] 정·중·역배 비율 & {sel_ou} 오버율")
        lg_map = {}
        for r in filtered_matched:
            fi = _calc_fav_info(*_get_selected_odds(r, sel_bm_opt))
            if not fi:
                continue
            d = lg_map.setdefault(r["league"], {"n": 0, "fav_hit": 0, "mid_hit": 0, "dog_hit": 0, "fav_ret": 0.0, "ov_hit": 0})
            d["n"] += 1
            if r["result"] == fi["fav_side"]:
                d["fav_hit"] += 1
                d["fav_ret"] += fi["fav_odd"]
            elif r["result"] == fi["mid_side"]:
                d["mid_hit"] += 1
            else:
                d["dog_hit"] += 1
            if r["total_goals"] is not None and r["total_goals"] > sel_ou:
                d["ov_hit"] += 1

        lg_rows, lg_raw_list = [], []
        for lg_k, d in sorted(lg_map.items(), key=lambda x: x[1]["n"], reverse=True):
            fav_p = (d["fav_hit"] / d["n"]) * 100.0
            mid_p = (d["mid_hit"] / d["n"]) * 100.0
            dog_p = (d["dog_hit"] / d["n"]) * 100.0
            roi_l = ((d["fav_ret"] - d["n"]) / d["n"]) * 100.0
            ov_p = (d["ov_hit"] / d["n"]) * 100.0
            lg_raw_list.append({
                "league": lg_k, "n": d["n"], "fav_hit": d["fav_hit"],
                "fav_pct": fav_p, "mid_pct": mid_p, "dog_pct": dog_p,
                "roi": roi_l, "ov_pct": ov_p,
            })
            lg_rows.append({
                "리그명": lg_k,
                "표본(경기)": d["n"],
                "정배 적중률": f"{fav_p:.1f}% ({d['fav_hit']}승)",
                "중배 비율": f"{mid_p:.1f}%",
                "역배 비율": f"{dog_p:.1f}%",
                "정배 ROI": f"{roi_l:+.1f}%",
                f"{sel_ou} 오버율": f"{ov_p:.1f}% ({d['ov_hit']}/{d['n']})",
            })
        if lg_rows:
            st.dataframe(pd.DataFrame(lg_rows), use_container_width=True, hide_index=True)

        st.markdown("---")

        # [통계 5] 18시 배당 vs 킥오프 직전 피나클 마감 배당 흐름 검증
        st.markdown("### 5️⃣ 18시 배당 vs 킥오프 직전 마감 배당 흐름 검증 (피나클 기준)")
        st.caption("오후 6시 배당 대비 킥오프 35분 전 피나클 마감 배당이 하락(자금 유입)했는지, 상승(자금 이탈)했는지에 따른 실제 적중률 비교입니다.")
        flow_groups = {
            "📉 배당 하락 (-3% 이하 · 마감 자금 유입)": {"n": 0, "hit": 0, "ret18": 0.0},
            "➖ 보합 (-3% ~ +3% · 큰 변동 없음)": {"n": 0, "hit": 0, "ret18": 0.0},
            "📈 배당 상승 (+3% 이상 · 마감 자금 이탈)": {"n": 0, "hit": 0, "ret18": 0.0},
        }
        flow_fav_groups = {k: {"n": 0, "hit": 0, "ret18": 0.0} for k in flow_groups}

        for r in filtered_matched:
            oh18, od18, oa18 = r["bm_odds"]["pinnacle"]
            oh_c, od_c, oa_c = r["pin_close"]
            if None in (oh18, od18, oa18, oh_c, od_c, oa_c):
                continue
            fi18 = _calc_fav_info(oh18, od18, oa18)
            for s_name, o18, oc in (("홈승", oh18, oh_c), ("무승부", od18, od_c), ("원정승", oa18, oa_c)):
                chg_pct = ((oc - o18) / o18) * 100.0
                if chg_pct <= -3.0:
                    g_key = "📉 배당 하락 (-3% 이하 · 마감 자금 유입)"
                elif chg_pct >= 3.0:
                    g_key = "📈 배당 상승 (+3% 이상 · 마감 자금 이탈)"
                else:
                    g_key = "➖ 보합 (-3% ~ +3% · 큰 변동 없음)"

                flow_groups[g_key]["n"] += 1
                if r["result"] == s_name:
                    flow_groups[g_key]["hit"] += 1
                    flow_groups[g_key]["ret18"] += o18

                if fi18 and s_name == fi18["fav_side"]:
                    flow_fav_groups[g_key]["n"] += 1
                    if r["result"] == s_name:
                        flow_fav_groups[g_key]["hit"] += 1
                        flow_fav_groups[g_key]["ret18"] += o18

        c_fl1, c_fl2 = st.columns(2)
        flow_fav_raw_list = []
        with c_fl1:
            st.markdown("**① 18시 정배의 마감 배당 변동별 적중률**")
            ff_rows = []
            for gk, gv in flow_fav_groups.items():
                if gv["n"] > 0:
                    ap = (gv["hit"] / gv["n"]) * 100.0
                    rp = ((gv["ret18"] - gv["n"]) / gv["n"]) * 100.0
                    flow_fav_raw_list.append({"label": gk, "n": gv["n"], "act_pct": ap, "roi": rp})
                    ff_rows.append({
                        "마감 흐름": gk, "경기 수": gv["n"],
                        "적중률": f"{ap:.1f}%", "18시배당 ROI": f"{rp:+.1f}%",
                    })
            if ff_rows:
                st.dataframe(pd.DataFrame(ff_rows), use_container_width=True, hide_index=True)
            else:
                st.caption("아직 마감 배당까지 함께 수집된 종료 경기가 없습니다.")

        with c_fl2:
            st.markdown("**② 승/무/패 전체 선택지 마감 변동별 적중률**")
            fa_rows = []
            for gk, gv in flow_groups.items():
                if gv["n"] > 0:
                    fa_rows.append({
                        "마감 흐름": gk, "선택지 수": gv["n"],
                        "적중률": f"{(gv['hit'] / gv['n'] * 100):.1f}%",
                        "18시배당 ROI": f"{((gv['ret18'] - gv['n']) / gv['n'] * 100):+.1f}%",
                    })
            if fa_rows:
                st.dataframe(pd.DataFrame(fa_rows), use_container_width=True, hide_index=True)
            else:
                st.caption("아직 마감 배당까지 함께 수집된 종료 경기가 없습니다.")

        # [카페·블로그 공용] 적중률 종합 보고서 인포그래픽 원클릭 복사
        st.markdown("---")
        with st.expander("📊 / 📋 [네이버 카페 · 구글 블로그 공용] 18시 고정 배당 적중률 종합 보고서 인포그래픽 복사 (추천 ⭐)", expanded=True):
            st.caption("순수 HTML 단일 테이블 + 텍스트 게이지바(`█░`)로 제작되어 네이버 카페·구글 블로그 어디에 붙여넣어도 깨짐 없이 그대로 출력됩니다.")
            ig_html = _generate_fixed18_infographic_html(
                sel_league, sel_bm_opt, sel_ou, len(filtered_matched),
                fmd_raw, hda_raw, bm_raw_list, avg10_bm_row,
                bucket_raw_list, lg_raw_list, flow_fav_raw_list,
                theme_mode=theme_mode
            )
            calc_h = min(2150, 920 + (len(bm_raw_list) + len(bucket_raw_list) + len(lg_raw_list)) * 34)
            render_clipboard_component(
                ig_html,
                f"t10_fixed18_ig_{sel_league}_{sel_bm_opt}_{sel_ou}_{theme_mode}",
                height=calc_h
            )

    st.markdown("---")

    # 4) 배트맨 대상 경기별 상세 매칭 내역 테이블
    st.markdown("### 📋 18시 고정 배당 누적 & 결과 매칭 내역 (배트맨 대상 리그)")
    st_filter = st.radio(
        "상태 필터", ["전체", "결과매칭", "결과대기", "팀명미매핑"],
        horizontal=True, key="t10_status_filter"
    )
    detail_rows = []
    for r in reversed(filtered_recs):
        if st_filter != "전체" and r["status"] != st_filter:
            continue
        oh, od, oa = _get_selected_odds(r, sel_bm_opt)
        ch, cd, ca = r["pin_close"]
        odds_18_str = f"{oh:.2f} / {od:.2f} / {oa:.2f}" if None not in (oh, od, oa) else "-"
        pin_c_str = f"{ch:.2f} / {cd:.2f} / {ca:.2f}" if None not in (ch, cd, ca) else "-"
        detail_rows.append({
            "상태": r["status"], "리그": r["league"], "시작(KST)": r["kickoff"],
            "홈팀": r["kr_h"] if r["kr_h"] else f"(미매핑) {r['en_h']}",
            "원정팀": r["kr_a"] if r["kr_a"] else f"(미매핑) {r['en_a']}",
            f"18시 {sel_bm_opt}": odds_18_str, "피나클 마감": pin_c_str,
            "스코어": r["score_str"], "결과": r["result"] if r["result"] else "-",
        })
    if detail_rows:
        st.dataframe(pd.DataFrame(detail_rows), use_container_width=True, hide_index=True)
    else:
        st.caption("표시할 경기가 없습니다.")

    # 5) 배당 수집 전용 리그 (제외된 리그) 별도 보관함 + 1클릭 복구 버튼
    if excluded_set or archive_records:
        st.markdown("---")
        arc_title_lgs = ", ".join(sorted(excluded_set)) if excluded_set else "없음"
        with st.expander(f"📦 배당 수집 전용 리그 ({arc_title_lgs} · 총 {len(archive_records)}경기 누적 / 적중률 통계 제외)", expanded=False):
            st.caption("추후 배트맨 대상 리그 편입 대비용으로 배당만 계속 누적 중인 경기들입니다. 아래 버튼으로 해당 리그를 즉시 적중률 통계에 복구할 수 있습니다.")
            if excluded_set:
                sorted_ex = sorted(excluded_set)
                r_cols = st.columns(len(sorted_ex))
                for idx_r, ex_lg in enumerate(sorted_ex):
                    r_cols[idx_r].button(
                        f"♻️ [{ex_lg}] 적중률에 복구",
                        on_click=_cb_restore_single_league,
                        args=(ex_lg,),
                        use_container_width=True,
                        key=f"btn_t10_restore_{ex_lg}",
                    )
            if archive_records:
                arc_rows = []
                for ar in reversed(archive_records):
                    oh, od, oa = _get_selected_odds(ar, sel_bm_opt)
                    ch, cd, ca = ar["pin_close"]
                    arc_rows.append({
                        "리그": ar["league"], "시작(KST)": ar["kickoff"],
                        "홈팀(영문)": ar["en_h"], "원정팀(영문)": ar["en_a"],
                        f"18시 {sel_bm_opt}": f"{oh:.2f} / {od:.2f} / {oa:.2f}" if None not in (oh, od, oa) else "-",
                        "피나클 마감": f"{ch:.2f} / {cd:.2f} / {ca:.2f}" if None not in (ch, cd, ca) else "-",
                    })
                st.dataframe(pd.DataFrame(arc_rows), use_container_width=True, hide_index=True)
            else:
                st.caption("현재 제외된 리그에 누적된 경기가 없습니다.")
# ==================== PART 2 끝 ====================
