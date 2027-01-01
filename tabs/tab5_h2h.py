# ==================== PART 1 시작 ====================
import re
import streamlit as st
import pandas as pd
import numpy as np
from database import load_sheet_data
from infographics import (
    generate_naver_match_infographic,
    render_clipboard_component,
    build_disclaimer_table,
)


def _strip_disclaimer_tr(html_str):
    """통합 복사 시 개별 카드 하단의 중복 면책 조항 행(<tr>) 제거"""
    return re.sub(
        r'<tr\b[^>]*>(?:(?!<tr\b)[\s\S])*?⚖️\s*이용 안내 및 법적 면책 조항[\s\S]*?</tr>',
        '',
        str(html_str),
        flags=re.IGNORECASE
    )


def _to_num_val(val):
    try:
        s = str(val).replace("%", "").strip()
        return float(s) if s and s != "-" and s.lower() != "nan" else 0.0
    except Exception:
        return 0.0


def _clean_str(val, default="-"):
    s = str(val).strip() if val is not None else ""
    return s if s and s.lower() != "nan" else default


def _get_row_date(r, default="-"):
    """시트 컬럼명이 '경기날짜' 또는 '날짜' 어느 쪽이든 안전하게 추출"""
    for k in ("경기날짜", "날짜", "Date", "date"):
        v = _clean_str(r.get(k), "")
        if v and v != "-":
            return v
    return default


def _disclaimer_row_t5(colspan, theme_mode="dark"):
    is_dark = (theme_mode == "dark")
    bg = "#0f172a" if is_dark else "#f8fafc"
    bd = "#334155" if is_dark else "#cbd5e1"
    title_fg = "#fbbf24" if is_dark else "#0f172a"
    body_fg = "#94a3b8" if is_dark else "#475569"
    return f"""
        <tr>
            <td colspan="{colspan}" bgcolor="{bg}" style="background-color: {bg}; padding: 12px 16px; text-align: left; font-size: 11.5px; color: {body_fg}; border-top: 1px solid {bd}; line-height: 1.75;">
                <div style="font-weight: 800; color: {title_fg}; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
• 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>
• 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>
• 제공되는 모든 통계 및 AI 시뮬레이션 지표는 과거 데이터와 해외 배당 흐름을 기반으로 한 순수 참고용 통계 자료입니다.<br>
• 스포츠 경기 특성상 돌발 변수(부상, 판정, 기후, 전술 변화 등)가 존재하므로 특정 결과의 적중을 확정하거나 보장하지 않습니다.<br>
• 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속되며, 채널 운영자는 일체의 민·형사상 손해배상 책임을 부담하지 않습니다.
            </td>
        </tr>
    """


def _extract_season_first_leg_matches(df_stats_h2h, home_team, away_team, target_season, target_league=""):
    """지정 시즌에서 두 팀의 이전 맞대결(우선: 홈/원정 반대 전반기 1차전) 기록 추출"""
    if df_stats_h2h.empty or not target_season or target_season == "전체" or "시즌" not in df_stats_h2h.columns:
        return {"matches": [], "summary": "기록 없음", "season": target_season or "-"}

    sn_s = df_stats_h2h["시즌"].astype(str).str.strip()
    df_sn = df_stats_h2h[sn_s == str(target_season).strip()].copy()
    if df_sn.empty:
        return {"matches": [], "summary": "기록 없음", "season": target_season}

    hm_sn = df_sn["홈팀"].astype(str).str.strip()
    aw_sn = df_sn["원정팀"].astype(str).str.strip()

    cond_rev = (hm_sn == away_team) & (aw_sn == home_team)
    cond_same = (hm_sn == home_team) & (aw_sn == away_team)

    df_pair = df_sn[cond_rev | cond_same].copy()
    if df_pair.empty:
        return {"matches": [], "summary": "기록 없음", "season": target_season}

    if target_league and target_league not in ("-", "전체") and "리그명" in df_pair.columns:
        df_lg_only = df_pair[df_pair["리그명"].astype(str).str.strip() == str(target_league).strip()]
        if not df_lg_only.empty:
            df_pair = df_lg_only

    df_pair["_is_rev"] = (df_pair["홈팀"].astype(str).str.strip() == away_team).astype(int)
    sort_cols = ["_is_rev"]
    sort_asc = [False]
    dt_col = "경기날짜" if "경기날짜" in df_pair.columns else ("날짜" if "날짜" in df_pair.columns else None)
    if dt_col:
        sort_cols.append(dt_col)
        sort_asc.append(True)
    df_pair = df_pair.sort_values(by=sort_cols, ascending=sort_asc)

    matches = []
    for _, r in df_pair.iterrows():
        leg_home = _clean_str(r.get("홈팀"), "")
        leg_away = _clean_str(r.get("원정팀"), "")
        is_rev = (leg_home == away_team and leg_away == home_team)

        h1 = int(_to_num_val(r.get("전반득점_홈", 0)))
        h2 = int(_to_num_val(r.get("후반득점_홈", 0)))
        a1 = int(_to_num_val(r.get("전반득점_원", 0)))
        a2 = int(_to_num_val(r.get("후반득점_원", 0)))
        htot = h1 + h2
        atot = a1 + a2

        if leg_home == home_team:
            my_g, opp_g = htot, atot
            venue_tag = "홈"
        else:
            my_g, opp_g = atot, htot
            venue_tag = "원정"

        my_res = "승" if my_g > opp_g else ("무" if my_g == opp_g else "패")

        matches.append({
            "season": _clean_str(r.get("시즌"), target_season),
            "league": _clean_str(r.get("리그명"), "-"),
            "date": _get_row_date(r, "-"),
            "leg_home": leg_home,
            "leg_away": leg_away,
            "is_reversed": is_rev,
            "leg_label": "홈/원정 반대 (1차전)" if is_rev else "동일 홈/원정",
            "h_1h": h1, "h_2h": h2, "h_tot": htot,
            "a_1h": a1, "a_2h": a2, "a_tot": atot,
            "my_team": home_team,
            "my_venue": venue_tag,
            "my_score_str": f"{my_g}:{opp_g} {my_res}",
            "my_res": my_res,
            "tac_h": _clean_str(r.get("전술_홈")),
            "tac_a": _clean_str(r.get("전술_원")),
            "poss_h": round(_to_num_val(r.get("점유율_홈")), 1),
            "poss_a": round(_to_num_val(r.get("점유율_원")), 1),
            "shots_h": int(_to_num_val(r.get("슈팅_홈"))),
            "shots_a": int(_to_num_val(r.get("슈팅_원"))),
            "sot_h": int(_to_num_val(r.get("유효슈팅_홈"))),
            "sot_a": int(_to_num_val(r.get("유효슈팅_원"))),
            "ratio_h": round(_to_num_val(r.get("유효슈팅비율_홈")), 1),
            "ratio_a": round(_to_num_val(r.get("유효슈팅비율_원")), 1),
            "xg_h": round(_to_num_val(r.get("xG_홈")), 2),
            "xg_a": round(_to_num_val(r.get("xG_원")), 2),
            "pass_h": round(_to_num_val(r.get("패스성공률_홈")), 1),
            "pass_a": round(_to_num_val(r.get("패스성공률_원")), 1),
            "yc_h": int(_to_num_val(r.get("경고_홈"))),
            "yc_a": int(_to_num_val(r.get("경고_원"))),
            "rc_h": int(_to_num_val(r.get("퇴장_홈"))),
            "rc_a": int(_to_num_val(r.get("퇴장_원"))),
        })

    first_m = matches[0]
    summary = f"{first_m['my_venue']} {first_m['my_score_str']} ({first_m['date']})"
    if len(matches) > 1:
        summary += f" 외 {len(matches) - 1}전"
    return {"matches": matches, "summary": summary, "season": target_season}


def _generate_first_leg_card_html(home_team, away_team, first_leg_info, theme_mode="dark", include_disclaimer=True):
    """올 시즌 1차전(홈/원정 반대) 상세 리포트 HTML (다크/라이트 테마 통일)"""
    matches = first_leg_info.get("matches", [])
    if not matches:
        return ""

    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "sub_bg": "#1e293b" if is_dark else "#f1f5f9",
        "sub_fg": "#38bdf8" if is_dark else "#1e3a8a",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_strong": "#475569" if is_dark else "#cbd5e1",
        "lbl_fg": "#94a3b8" if is_dark else "#475569",
        "body": "#cbd5e1" if is_dark else "#334155",
        "h_col": "#38bdf8" if is_dark else "#1d4ed8",
        "a_col": "#fb7185" if is_dark else "#e11d48",
    }

    blocks_html = ""
    for idx_m, m in enumerate(matches, 1):
        res_bg = "#1d4ed8" if m["my_res"] == "승" else ("#047857" if m["my_res"] == "무" else "#e11d48")
        sub_hdr = f"MATCH {idx_m} · {m['leg_label']}" if len(matches) > 1 else m["leg_label"]

        stat_rows = [
            ("기대득점 (xG)", f"{m['xg_h']:.2f}", f"{m['xg_a']:.2f}", m["xg_h"], m["xg_a"], False),
            ("점유율 (%)", f"{m['poss_h']}%", f"{m['poss_a']}%", m["poss_h"], m["poss_a"], False),
            ("슈팅 (유효슈팅)", f"{m['shots_h']}회 ({m['sot_h']}회)", f"{m['shots_a']}회 ({m['sot_a']}회)", m["sot_h"], m["sot_a"], False),
            ("유효슈팅비율 (%)", f"{m['ratio_h']}%", f"{m['ratio_a']}%", m["ratio_h"], m["ratio_a"], False),
            ("패스성공률 (%)", f"{m['pass_h']}%", f"{m['pass_a']}%", m["pass_h"], m["pass_a"], False),
            ("경고 / 퇴장", f"경고 {m['yc_h']} · 퇴장 {m['rc_h']}", f"경고 {m['yc_a']} · 퇴장 {m['rc_a']}", m["yc_h"] + m["rc_h"] * 3, m["yc_a"] + m["rc_a"] * 3, True),
        ]

        stats_tr = ""
        for s_i, (lbl, l_txt, r_txt, l_num, r_num, lower_better) in enumerate(stat_rows):
            bg = p["row1"] if s_i % 2 == 0 else p["row2"]
            l_win = (l_num < r_num) if lower_better else (l_num > r_num)
            r_win = (r_num < l_num) if lower_better else (r_num > l_num)
            l_fg = p["h_col"] if l_win else p["body"]
            r_fg = p["a_col"] if r_win else p["body"]
            stats_tr += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 10px; font-size: 13px; font-weight: 800; color: {l_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{l_txt}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12px; font-weight: 700; color: {p['lbl_fg']}; text-align: center; border-bottom: 1px solid {p['bd']};">{lbl}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 10px; font-size: 13px; font-weight: 800; color: {r_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{r_txt}</td>
            </tr>
            """

        blocks_html += f"""
        <tr>
            <td colspan="3" bgcolor="{p['sub_bg']}" style="background-color: {p['sub_bg']}; padding: 8px 16px; font-size: 12px; font-weight: 800; color: {p['sub_fg']}; text-align: left; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']};">
                📅 {m['date']} &nbsp;|&nbsp; [{m['season']} {m['league']}] &nbsp;{sub_hdr}
            </td>
        </tr>
        <tr>
            <td width="35%" bgcolor="#0f172a" style="background-color: #0f172a; padding: 14px 8px; text-align: center; vertical-align: middle;">
                <div style="font-size: 11px; color: #94a3b8; font-weight: 700;">🏠 당시 홈팀</div>
                <div style="font-size: 17px; font-weight: 900; color: #38bdf8; margin-top: 3px; white-space: nowrap;">{m['leg_home']}</div>
                <div style="font-size: 11.5px; color: #cbd5e1; margin-top: 4px;">전술: <b>{m['tac_h']}</b></div>
            </td>
            <td width="30%" bgcolor="#0f172a" style="background-color: #0f172a; padding: 14px 6px; text-align: center; vertical-align: middle;">
                <div style="font-size: 26px; font-weight: 900; color: #ffffff; letter-spacing: 2px;">{m['h_tot']} : {m['a_tot']}</div>
                <div style="font-size: 11.5px; color: #cbd5e1; margin-top: 2px;">전반 {m['h_1h']}:{m['a_1h']} · 후반 {m['h_2h']}:{m['a_2h']}</div>
                <div style="margin-top: 6px;">
                    <span style="display: inline-block; background-color: {res_bg}; color: #ffffff; font-size: 11px; font-weight: 800; padding: 2px 8px; border-radius: 5px; white-space: nowrap;">{home_team}({m['my_venue']}) {m['my_score_str']}</span>
                </div>
            </td>
            <td width="35%" bgcolor="#0f172a" style="background-color: #0f172a; padding: 14px 8px; text-align: center; vertical-align: middle;">
                <div style="font-size: 11px; color: #94a3b8; font-weight: 700;">🚗 당시 원정팀</div>
                <div style="font-size: 17px; font-weight: 900; color: #fb7185; margin-top: 3px; white-space: nowrap;">{m['leg_away']}</div>
                <div style="font-size: 11.5px; color: #cbd5e1; margin-top: 4px;">전술: <b>{m['tac_a']}</b></div>
            </td>
        </tr>
        {stats_tr}
        """

    sn_txt = first_leg_info.get("season", "-")
    disc_html = _disclaimer_row_t5(3, theme_mode) if include_disclaimer else ""
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; table-layout: fixed; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <colgroup>
            <col style="width: 35%;" />
            <col style="width: 30%;" />
            <col style="width: 35%;" />
        </colgroup>
        <tr>
            <td colspan="3" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">🔄 SAME-SEASON 1ST LEG RECAP ({sn_txt} 시즌)</div>
                <div style="font-size: 19px; font-weight: 800; color: #ffffff;">{home_team} vs {away_team} — 올 시즌 1차전(홈/원정 반대) 상세 기록</div>
            </td>
        </tr>
        {blocks_html}
        {disc_html}
    </table>
    """


def _compute_h2h_pair_bundle(df_stats_h2h, home_team, away_team, target_season="", target_league=""):
    """두 팀 간 역대 맞대결(H2H) 종합 지표 + 올 시즌 1차전 기록 일괄 산출"""
    hm_s = df_stats_h2h["홈팀"].astype(str).str.strip()
    aw_s = df_stats_h2h["원정팀"].astype(str).str.strip()

    cond_exact = (hm_s == home_team) & (aw_s == away_team)
    cond_all = cond_exact | ((hm_s == away_team) & (aw_s == home_team))

    df_h2h_exact = df_stats_h2h[cond_exact].copy()
    df_h2h_all = df_stats_h2h[cond_all].copy()

    first_leg = _extract_season_first_leg_matches(df_stats_h2h, home_team, away_team, target_season, target_league)

    total_n = len(df_h2h_all)
    exact_n = len(df_h2h_exact)
    if total_n == 0:
        return None

    if target_season and target_season != "전체" and "시즌" in df_h2h_all.columns:
        past_season_n = int((df_h2h_all["시즌"].astype(str).str.strip() != str(target_season).strip()).sum())
    else:
        past_season_n = total_n

    h_wins = draws = a_wins = ov25_cnt = 0
    for _, r in df_h2h_all.iterrows():
        h_g = _to_num_val(r.get("전반득점_홈", 0)) + _to_num_val(r.get("후반득점_홈", 0))
        a_g = _to_num_val(r.get("전반득점_원", 0)) + _to_num_val(r.get("후반득점_원", 0))
        if (h_g + a_g) > 2.5:
            ov25_cnt += 1
        if str(r["홈팀"]).strip() == home_team:
            if h_g > a_g: h_wins += 1
            elif h_g == a_g: draws += 1
            else: a_wins += 1
        else:
            if a_g > h_g: h_wins += 1
            elif a_g == h_g: draws += 1
            else: a_wins += 1

    ex_hw = ex_dr = ex_aw = 0
    for _, r in df_h2h_exact.iterrows():
        h_g = _to_num_val(r.get("전반득점_홈", 0)) + _to_num_val(r.get("후반득점_홈", 0))
        a_g = _to_num_val(r.get("전반득점_원", 0)) + _to_num_val(r.get("후반득점_원", 0))
        if h_g > a_g: ex_hw += 1
        elif h_g == a_g: ex_dr += 1
        else: ex_aw += 1

    h_win_pct = round((h_wins / total_n) * 100, 1)
    ov25_pct = round((ov25_cnt / total_n) * 100, 1)
    h2h_all_text = f"{home_team} 기준 {total_n}전 {h_wins}승 {draws}무 {a_wins}패 (승률: {h_win_pct}%)"
    if exact_n > 0:
        h2h_exact_text = f"{home_team}(홈) 기준 {exact_n}전 {ex_hw}승 {ex_dr}무 {ex_aw}패 (승률: {round((ex_hw / exact_n) * 100, 1)}%)"
        exact_short = f"{exact_n}전 {ex_hw}승{ex_dr}무{ex_aw}패"
    else:
        h2h_exact_text = "동일 매치업 과거 경기 기록 없음 (0전 0승 0무 0패)"
        exact_short = "기록 없음"

    def get_stat_avg(col_h, col_a):
        h_vals, a_vals = [], []
        for _, r in df_h2h_all.iterrows():
            if str(r["홈팀"]).strip() == home_team:
                if col_h in r: h_vals.append(_to_num_val(r[col_h]))
                if col_a in r: a_vals.append(_to_num_val(r[col_a]))
            else:
                if col_a in r: h_vals.append(_to_num_val(r[col_a]))
                if col_h in r: a_vals.append(_to_num_val(r[col_h]))
        return (round(float(np.mean(h_vals)), 2) if h_vals else 0.0), (round(float(np.mean(a_vals)), 2) if a_vals else 0.0)

    poss_h, poss_a = get_stat_avg("점유율_홈", "점유율_원")
    sot_h, sot_a = get_stat_avg("유효슈팅_홈", "유효슈팅_원")
    pass_h, pass_a = get_stat_avg("패스성공률_홈", "패스성공률_원")
    yc_h, yc_a = get_stat_avg("경고_홈", "경고_원")
    rc_h, rc_a = get_stat_avg("퇴장_홈", "퇴장_원")
    xg_h, xg_a = get_stat_avg("xG_홈", "xG_원")
    ratio_h, ratio_a = get_stat_avg("유효슈팅비율_홈", "유효슈팅비율_원")

    df_summary = pd.DataFrame({
        "구분": ["점유율 (%)", "유효슈팅 (회)", "패스성공률 (%)", "경고 (회)", "퇴장 (회)", "xG (기대득점)", "유효슈팅비율 (%)"],
        f"{home_team} (맞대결 평균)": [f"{poss_h}%", f"{sot_h}", f"{pass_h}%", f"{yc_h}", f"{rc_h}", f"{xg_h}", f"{ratio_h}%"],
        f"{away_team} (맞대결 평균)": [f"{poss_a}%", f"{sot_a}", f"{pass_a}%", f"{yc_a}", f"{rc_a}", f"{xg_a}", f"{ratio_a}%"]
    })

    home_tacs, away_tacs = [], []
    h_1h_list, h_2h_list, a_1h_list, a_2h_list = [], [], [], []
    for _, r in df_h2h_all.iterrows():
        if str(r["홈팀"]).strip() == home_team:
            if "전술_홈" in r and str(r["전술_홈"]).strip(): home_tacs.append(str(r["전술_홈"]).strip())
            if "전술_원" in r and str(r["전술_원"]).strip(): away_tacs.append(str(r["전술_원"]).strip())
            h_1h_list.append(_to_num_val(r.get("전반득점_홈", 0)))
            h_2h_list.append(_to_num_val(r.get("후반득점_홈", 0)))
            a_1h_list.append(_to_num_val(r.get("전반득점_원", 0)))
            a_2h_list.append(_to_num_val(r.get("후반득점_원", 0)))
        else:
            if "전술_원" in r and str(r["전술_원"]).strip(): home_tacs.append(str(r["전술_원"]).strip())
            if "전술_홈" in r and str(r["전술_홈"]).strip(): away_tacs.append(str(r["전술_홈"]).strip())
            h_1h_list.append(_to_num_val(r.get("전반득점_원", 0)))
            h_2h_list.append(_to_num_val(r.get("후반득점_원", 0)))
            a_1h_list.append(_to_num_val(r.get("전반득점_홈", 0)))
            a_2h_list.append(_to_num_val(r.get("후반득점_홈", 0)))

    h_tac_vc = pd.Series(home_tacs).value_counts() if home_tacs else pd.Series(dtype=int)
    a_tac_vc = pd.Series(away_tacs).value_counts() if away_tacs else pd.Series(dtype=int)
    df_h_tac = pd.DataFrame({"전술": h_tac_vc.index, "사용 횟수": [f"{c}회 ({round((c / total_n) * 100, 1)}%)" for c in h_tac_vc.values]}) if not h_tac_vc.empty else pd.DataFrame()
    df_a_tac = pd.DataFrame({"전술": a_tac_vc.index, "사용 횟수": [f"{c}회 ({round((c / total_n) * 100, 1)}%)" for c in a_tac_vc.values]}) if not a_tac_vc.empty else pd.DataFrame()

    sum_h_1h, sum_h_2h = sum(h_1h_list), sum(h_2h_list)
    sum_a_1h, sum_a_2h = sum(a_1h_list), sum(a_2h_list)
    tot_h_score, tot_a_score = sum_h_1h + sum_h_2h, sum_a_1h + sum_a_2h
    avg_h_1h, avg_h_2h, avg_h_tot = round(sum_h_1h / total_n, 2), round(sum_h_2h / total_n, 2), round(tot_h_score / total_n, 2)
    avg_a_1h, avg_a_2h, avg_a_tot = round(sum_a_1h / total_n, 2), round(sum_a_2h / total_n, 2), round(tot_a_score / total_n, 2)

    ratio_h_2h = f"{round((sum_h_2h / tot_h_score) * 100, 1)}%" if tot_h_score > 0 else "0.0%"
    ratio_a_2h = f"{round((sum_a_2h / tot_a_score) * 100, 1)}%" if tot_a_score > 0 else "0.0%"
    tot_all_2h, tot_all_score = sum_h_2h + sum_a_2h, tot_h_score + tot_a_score
    ratio_all_2h = f"{round((tot_all_2h / tot_all_score) * 100, 1)}%" if tot_all_score > 0 else "0.0%"

    df_goals = pd.DataFrame({
        "구분": [home_team, away_team, "맞대결 전체 합계"],
        "전반 총득점": [int(sum_h_1h), int(sum_a_1h), int(sum_h_1h + sum_a_1h)],
        "후반 총득점": [int(sum_h_2h), int(sum_a_2h), int(tot_all_2h)],
        "총점": [int(tot_h_score), int(tot_a_score), int(tot_all_score)],
        "후반 득점비율": [ratio_h_2h, ratio_a_2h, ratio_all_2h],
        "전반 평균": [avg_h_1h, avg_a_1h, round(avg_h_1h + avg_a_1h, 2)],
        "후반 평균": [avg_h_2h, avg_a_2h, round(avg_h_2h + avg_a_2h, 2)],
        "경기당 평균득점": [avg_h_tot, avg_a_tot, round(avg_h_tot + avg_a_tot, 2)]
    })

    gauge_stats = {
        "점유율 (%)": (poss_h, poss_a),
        "기대득점 (xG)": (xg_h, xg_a),
        "유효슈팅 (회)": (sot_h, sot_a),
        "패스성공률 (%)": (pass_h, pass_a),
        "경기당 평균득점": (avg_h_tot, avg_a_tot)
    }

    return {
        "home": home_team, "away": away_team,
        "total_n": total_n, "exact_n": exact_n, "past_season_n": past_season_n,
        "first_leg": first_leg,
        "h2h_all_text": h2h_all_text, "h2h_exact_text": h2h_exact_text,
        "df_summary": df_summary, "df_h_tac": df_h_tac, "df_a_tac": df_a_tac,
        "df_goals": df_goals, "gauge_stats": gauge_stats, "df_raw": df_h2h_all,
        "flat": {
            "매치업": f"{home_team} vs {away_team}",
            "전체전적": f"{total_n}전 {h_wins}승{draws}무{a_wins}패 ({h_win_pct}%)",
            "동일홈/원정": exact_short,
            "올시즌1차전": first_leg["summary"],
            "평균득점": f"{round(avg_h_tot + avg_a_tot, 2)}골 ({avg_h_tot}:{avg_a_tot})",
            "2.5오버율": f"{ov25_pct}%",
            "평균xG": f"{xg_h} vs {xg_a}"
        }
    }
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================

def _generate_batch_h2h_html(batch_rows, custom_title=None, theme_mode="dark", include_disclaimer=True):
    """라운드스캔 전체 경기(또는 단일 경기) H2H 요약표 (다크/라이트 테마 통일)"""
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "th_bg": "#1e293b" if is_dark else "#e2e8f0",
        "th_fg": "#38bdf8" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_strong": "#475569" if is_dark else "#cbd5e1",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#475569",
        "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "red": "#fb7185" if is_dark else "#e11d48",
        "green": "#34d399" if is_dark else "#047857",
        "gold": "#fbbf24" if is_dark else "#b45309",
    }

    title_txt = custom_title or f"이번 라운드 등록 경기 역대 맞대결(H2H) & 올 시즌 1차전 총정리 ({len(batch_rows)}경기)"
    rows_html = ""
    for i, r in enumerate(batch_rows, 1):
        bg = p["row1"] if i % 2 == 1 else p["row2"]
        fl_txt = r.get("올시즌1차전", "기록 없음")
        fl_fg = p["gold"] if fl_txt != "기록 없음" else p["sub"]
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 11.5px; color: {p['sub']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['리그']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 7px; font-size: 12.5px; font-weight: 800; color: {p['txt']}; text-align: left; border-bottom: 1px solid {p['bd']};">{r['매치업']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12px; font-weight: 700; color: {p['blue']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['전체전적']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 11.5px; color: {p['body']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['동일홈/원정']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 11.5px; font-weight: 700; color: {fl_fg}; text-align: center; border-bottom: 1px solid {p['bd']};">{fl_txt}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12px; font-weight: 700; color: {p['txt']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['평균득점']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 12px; font-weight: 800; color: {p['red']}; text-align: center; border-bottom: 1px solid {p['bd']};">{r['2.5오버율']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 5px; font-size: 11.5px; color: {p['green']}; font-weight: 700; text-align: center; border-bottom: 1px solid {p['bd']};">{r['평균xG']}</td>
        </tr>
        """

    disc_html = _disclaimer_row_t5(8, theme_mode) if include_disclaimer else ""
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="8" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">⚔️ HEAD-TO-HEAD &amp; 1ST LEG SUMMARY</div>
                <div style="font-size: 19px; font-weight: 800; color: #ffffff;">{title_txt}</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">리그</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 7px; font-size: 11.5px; color: {p['th_fg']}; text-align: left; border-bottom: 1px solid {p['bd_strong']};">매치업 (홈 vs 원정)</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">전체 전적</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">동일 홈/원정</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">올 시즌 1차전</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">평균득점</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">2.5 오버</th>
            <th bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px 5px; font-size: 11.5px; color: {p['th_fg']}; text-align: center; border-bottom: 1px solid {p['bd_strong']};">평균 xG</th>
        </tr>
        {rows_html}
        {disc_html}
    </table>
    """


def _render_flexible_h2h_copy_block(bundle, key_prefix, league_label="-", theme_mode="dark", include_disclaimer=True):
    """
    경기별 / 수동 공용:
    1) 전체 통합 복사 (역대 H2H + 올 시즌 1차전)
    2) 역대 맞대결(H2H)만 단독 복사
    3) 올 시즌 1차전(홈/원정 반대)만 단독 복사
    """
    has_fl = bool(bundle["first_leg"]["matches"])
    only_this_season = has_fl and (bundle["past_season_n"] == 0)

    if has_fl:
        mode_opts = [
            "📦 전체 통합 복사 (역대 H2H + 올 시즌 1차전)",
            "⚔️ 역대 맞대결(H2H)만 복사",
            "🔄 올 시즌 1차전(홈/원정 반대)만 단독 복사",
        ]
        default_idx = 2 if only_this_season else 0
        if only_this_season:
            st.caption("💡 과거 시즌 맞대결 기록이 없고 올 시즌 1차전 기록만 존재하여 **1차전 단독 복사**가 기본 선택되었습니다. 필요 시 위 버튼으로 전체 통합도 선택할 수 있습니다.")
        sel_mode = st.radio(
            "복사할 구성 선택",
            mode_opts,
            index=default_idx,
            horizontal=True,
            key=f"{key_prefix}_mode"
        )
    else:
        st.caption("💡 해당 시즌 1차전(홈/원정 반대) 기록이 아직 없어 **역대 맞대결(H2H) 전용**으로 출력됩니다.")
        sel_mode = "⚔️ 역대 맞대결(H2H)만 복사"

    pair_sum_html = _generate_batch_h2h_html(
        [bundle["flat"]],
        custom_title=f"[{league_label}] {bundle['home']} vs {bundle['away']} 역대 맞대결(H2H) 핵심 요약",
        theme_mode=theme_mode,
        include_disclaimer=False,
    )
    ind_html = generate_naver_match_infographic(
        bundle["home"], bundle["away"], bundle["gauge_stats"], bundle["df_goals"],
        h2h_all_str=bundle["h2h_all_text"], h2h_exact_str=bundle["h2h_exact_text"],
        theme_mode=theme_mode,
        include_disclaimer=False,
    )
    fl_html = _generate_first_leg_card_html(
        bundle["home"], bundle["away"], bundle["first_leg"],
        theme_mode=theme_mode,
        include_disclaimer=False,
    ) if has_fl else ""

    disc_tail = ("\n" + build_disclaimer_table(theme_mode)) if include_disclaimer else ""

    if sel_mode.startswith("📦"):
        final_html = (
            _strip_disclaimer_tr(pair_sum_html)
            + "\n<br>\n"
            + _strip_disclaimer_tr(ind_html)
            + ("\n<br>\n" + _strip_disclaimer_tr(fl_html) if fl_html else "")
            + disc_tail
        )
        render_clipboard_component(
            final_html,
            f"{key_prefix}_all_{theme_mode}_{int(include_disclaimer)}",
            height=1180 if fl_html else 860,
            include_disclaimer=include_disclaimer,
            theme_mode=theme_mode,
        )
    elif sel_mode.startswith("🔄"):
        final_fl_html = fl_html + disc_tail
        render_clipboard_component(
            final_fl_html,
            f"{key_prefix}_fl_{theme_mode}_{int(include_disclaimer)}",
            height=540 + max(0, len(bundle["first_leg"]["matches"]) - 1) * 320,
            include_disclaimer=include_disclaimer,
            theme_mode=theme_mode,
        )
    else:
        h2h_only_html = (
            _strip_disclaimer_tr(pair_sum_html)
            + "\n<br>\n"
            + _strip_disclaimer_tr(ind_html)
            + disc_tail
        )
        render_clipboard_component(
            h2h_only_html,
            f"{key_prefix}_h2h_{theme_mode}_{int(include_disclaimer)}",
            height=860,
            include_disclaimer=include_disclaimer,
            theme_mode=theme_mode,
        )


def render_tab5(spreadsheet_id):
    st.subheader("⚔️ 홈팀 vs 원정팀 역대 맞대결(H2H) & 올 시즌 1차전 종합 분석")
    st.caption("역대 맞대결 평균 지표와 함께, 올 시즌 전반기 1차전(홈/원정 반대) 상세 기록을 다크/라이트 테마로 통일해 복사할 수 있습니다.")

    c_opt1, c_opt2 = st.columns([1.4, 1.6])
    t5_theme_choice = c_opt1.radio(
        "🎨 카드 테마",
        ["🌙 프리미엄 다크", "☀️ 클린 라이트"],
        index=0,
        horizontal=True,
        key="t5_theme_mode",
    )
    t5_theme = "dark" if "다크" in t5_theme_choice else "light"
    t5_inc_disc = c_opt2.checkbox(
        "⚖️ 하단 면책 조항 포함 (다른 카드와 함께 붙여넣을 때는 해제 추천)",
        value=False,
        key="t5_include_disclaimer",
    )

    stats_sheet_name = "경기내용"
    df_stats_h2h = load_sheet_data(stats_sheet_name, spreadsheet_id)

    available_seasons = (
        sorted(df_stats_h2h["시즌"].dropna().astype(str).str.strip().unique().tolist(), reverse=True)
        if not df_stats_h2h.empty and "시즌" in df_stats_h2h.columns else ["25-26"]
    )
    latest_season = available_seasons[0] if available_seasons else "25-26"

    # =========================================================
    # 📡 라운드스캔 경기별 역대 맞대결(H2H) & 1차전 한눈에 보기 (기본 접힘)
    # =========================================================
    with st.expander("📡 [라운드스캔 연동] 등록된 경기별 역대 맞대결(H2H) & 올 시즌 1차전 통합 복사", expanded=False):
        st.caption("라운드스캔에 입력된 시즌(미입력 시 최신 시즌 자동 적용)을 기준으로 올 시즌 1차전(홈/원정 반대)까지 함께 추출합니다.")
        if st.button("🚀 라운드스캔 전체 경기 H2H & 올 시즌 1차전 일괄 불러오기", type="primary", use_container_width=True, key="btn_t5_batch_h2h"):
            df_rs = load_sheet_data("라운드스캔", spreadsheet_id)
            if df_rs is None or df_rs.empty or "홈팀" not in df_rs.columns:
                st.warning("⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다.")
                st.session_state.pop("t5_batch_h2h", None)
            elif df_stats_h2h.empty:
                st.warning("⚠️ '경기내용' 시트에 데이터가 없습니다.")
                st.session_state.pop("t5_batch_h2h", None)
            else:
                with st.spinner("라운드스캔 경기들의 역대 맞대결(H2H)과 올 시즌 1차전 기록을 일괄 계산 중입니다..."):
                    batch_list = []
                    seen_pairs = set()
                    for _, r in df_rs.iterrows():
                        hm = _clean_str(r.get("홈팀"), "")
                        aw = _clean_str(r.get("원정팀"), "")
                        lg = _clean_str(r.get("리그명"), "-")
                        sn_row = _clean_str(r.get("시즌"), "") or latest_season
                        if not hm or not aw or (hm, aw) in seen_pairs:
                            continue
                        seen_pairs.add((hm, aw))
                        b = _compute_h2h_pair_bundle(df_stats_h2h, hm, aw, target_season=sn_row, target_league=lg)
                        if b:
                            b["league"] = lg
                            b["season"] = sn_row
                            b["flat"]["리그"] = lg
                            batch_list.append(b)
                        else:
                            batch_list.append({
                                "home": hm, "away": aw, "league": lg, "season": sn_row, "empty": True,
                                "flat": {
                                    "리그": lg, "매치업": f"{hm} vs {aw}",
                                    "전체전적": "맞대결 기록 없음", "동일홈/원정": "-",
                                    "올시즌1차전": "기록 없음",
                                    "평균득점": "-", "2.5오버율": "-", "평균xG": "-"
                                }
                            })
                    st.session_state["t5_batch_h2h"] = batch_list

        if "t5_batch_h2h" in st.session_state:
            batch_list = st.session_state["t5_batch_h2h"]
            if not batch_list:
                st.info("💡 분석할 라운드스캔 경기가 없습니다.")
            else:
                flat_rows = [x["flat"] for x in batch_list]
                df_b_disp = pd.DataFrame(flat_rows)[["리그", "매치업", "전체전적", "동일홈/원정", "올시즌1차전", "평균득점", "2.5오버율", "평균xG"]]
                st.dataframe(df_b_disp, use_container_width=True, hide_index=True)

                st.markdown("##### 📋 [전체 일괄 복사] 이번 라운드 역대 맞대결(H2H) & 1차전 요약표")
                batch_html = _generate_batch_h2h_html(flat_rows, theme_mode=t5_theme, include_disclaimer=t5_inc_disc)
                render_clipboard_component(
                    batch_html,
                    f"t5_batch_clip_{len(flat_rows)}_{t5_theme}_{int(t5_inc_disc)}",
                    height=min(900, 260 + len(flat_rows) * 44),
                    include_disclaimer=t5_inc_disc,
                    theme_mode=t5_theme,
                )

                valid_items = [x for x in batch_list if not x.get("empty")]
                if valid_items:
                    st.markdown("##### 🔍 경기별 상세 복사 (클릭 시 통합 / 역대 H2H만 / 올 시즌 1차전만 선택 복사)")
                    for idx_b, b in enumerate(valid_items):
                        fl_tag = f"1차전 {b['flat']['올시즌1차전']}" if b["first_leg"]["matches"] else "1차전 없음"
                        with st.expander(f"⚔️ [{b['league']}] {b['home']} vs {b['away']} — {b['flat']['전체전적']} · {fl_tag}", expanded=False):
                            _render_flexible_h2h_copy_block(
                                b, f"t5_b_{idx_b}_{b['home']}_{b['away']}",
                                league_label=b["league"], theme_mode=t5_theme, include_disclaimer=t5_inc_disc
                            )

    st.markdown("---")

    teams_set_h2h = set()
    if not df_stats_h2h.empty:
        if "홈팀" in df_stats_h2h.columns:
            teams_set_h2h.update(df_stats_h2h["홈팀"].dropna().astype(str).str.strip().unique())
        if "원정팀" in df_stats_h2h.columns:
            teams_set_h2h.update(df_stats_h2h["원정팀"].dropna().astype(str).str.strip().unique())
    available_h2h_teams = sorted([t for t in teams_set_h2h if t]) if teams_set_h2h else ["리버풀", "본머스", "웨스트햄", "맨체스터시티"]

    default_h_idx = 0
    default_a_idx = 1 if len(available_h2h_teams) > 1 else 0

    if "selected_scan_match" in st.session_state and st.session_state.selected_scan_match:
        sm = st.session_state.selected_scan_match
        if sm["home"] in available_h2h_teams:
            default_h_idx = available_h2h_teams.index(sm["home"])
        if sm["away"] in available_h2h_teams:
            default_a_idx = available_h2h_teams.index(sm["away"])

    c_h2h_0, c_h2h_1, c_h2h_2 = st.columns([1, 1.5, 1.5])
    sel_season_h2h = c_h2h_0.selectbox("📅 1차전 기준 시즌", available_seasons, index=0, key="sel_h2h_season")
    sel_home_h2h = c_h2h_1.selectbox("🏠 홈팀 선택", available_h2h_teams, index=default_h_idx, key="sel_h2h_home")
    sel_away_h2h = c_h2h_2.selectbox("🚗 원정팀 선택", available_h2h_teams, index=default_a_idx, key="sel_h2h_away")

    st.markdown("---")

    if not df_stats_h2h.empty and "홈팀" in df_stats_h2h.columns and "원정팀" in df_stats_h2h.columns:
        bundle = _compute_h2h_pair_bundle(df_stats_h2h, sel_home_h2h, sel_away_h2h, target_season=sel_season_h2h)

        if bundle is not None:
            st.markdown(f"### 📋 [{sel_home_h2h}] vs [{sel_away_h2h}] 역대 맞대결 기록 (총 {bundle['total_n']}경기 / 홈원정 동일 매치업 {bundle['exact_n']}경기)")
            st.info(
                f"🏆 **역대 전체 상대전적:** {bundle['h2h_all_text']}\n\n"
                f"🏠 **홈/원정 동일 조건 상대전적:** {bundle['h2h_exact_text']}\n\n"
                f"🔄 **{sel_season_h2h} 시즌 1차전(홈/원정 반대):** {bundle['first_leg']['summary']}"
            )

            if bundle["first_leg"]["matches"]:
                st.markdown(f"#### 🔄 {sel_season_h2h} 시즌 1차전 (홈/원정 반대) 상세 기록")
                fl_rows = []
                for m in bundle["first_leg"]["matches"]:
                    fl_rows.append({
                        "구분": m["leg_label"],
                        "경기날짜": m["date"],
                        "리그": m["league"],
                        "당시 대진 (홈 vs 원정)": f"{m['leg_home']} vs {m['leg_away']}",
                        "스코어 (전/후반)": f"{m['h_tot']}:{m['a_tot']} ({m['h_1h']}:{m['a_1h']} / {m['h_2h']}:{m['a_2h']})",
                        "전술": f"{m['tac_h']} vs {m['tac_a']}",
                        "xG": f"{m['xg_h']:.2f} vs {m['xg_a']:.2f}",
                        "점유율": f"{m['poss_h']}% vs {m['poss_a']}%",
                        "유효슈팅": f"{m['sot_h']}회 vs {m['sot_a']}회",
                        "패스성공률": f"{m['pass_h']}% vs {m['pass_a']}%",
                    })
                st.dataframe(pd.DataFrame(fl_rows), use_container_width=True, hide_index=True)

            st.markdown("---")
            st.dataframe(bundle["df_summary"], use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown("### ♟️ 맞대결 시 양 팀의 전술(포메이션) 사용 횟수")
            c_tc1, c_tc2 = st.columns(2)
            with c_tc1:
                st.markdown(f"**🔵 [{sel_home_h2h}] 맞대결 전술 빈도**")
                if not bundle["df_h_tac"].empty:
                    st.dataframe(bundle["df_h_tac"], use_container_width=True, hide_index=True)
            with c_tc2:
                st.markdown(f"**🔴 [{sel_away_h2h}] 맞대결 전술 빈도**")
                if not bundle["df_a_tac"].empty:
                    st.dataframe(bundle["df_a_tac"], use_container_width=True, hide_index=True)

            st.markdown("---")
            st.markdown("### ⚽ 맞대결 전/후반 득점 및 비율(%) 통계표")
            st.dataframe(bundle["df_goals"], use_container_width=True, hide_index=True)

            with st.expander("📊 / 📋 네이버 블로그/카페용 맞대결 & 올 시즌 1차전 인포그래픽 복사 (추천 ⭐)", expanded=True):
                st.caption("원하는 구성(전체 통합 / 역대 H2H만 / 올 시즌 1차전만)을 선택한 뒤 초록색 복사 버튼을 누르세요!")
                _render_flexible_h2h_copy_block(
                    bundle, f"t5_manual_{sel_home_h2h}_{sel_away_h2h}",
                    league_label=sel_season_h2h, theme_mode=t5_theme, include_disclaimer=t5_inc_disc
                )

            st.markdown("---")
            st.markdown("### 📋 역대 맞대결 전체 경기 세부 내역")
            pref_h2h_cols = ["시즌", "리그명", "경기날짜", "날짜", "홈팀", "원정팀", "전반득점_홈", "후반득점_홈", "전반득점_원", "후반득점_원", "전술_홈", "전술_원", "점유율_홈", "점유율_원", "슈팅_홈", "슈팅_원", "유효슈팅_홈", "유효슈팅_원", "xG_홈", "xG_원"]
            show_h2h_cols = [c for c in pref_h2h_cols if c in bundle["df_raw"].columns]
            st.dataframe(bundle["df_raw"][show_h2h_cols] if show_h2h_cols else bundle["df_raw"], use_container_width=True, hide_index=True)
        else:
            st.info(f"💡 [{sel_home_h2h}]와 [{sel_away_h2h}] 간의 과거 맞대결 경기 데이터가 아직 10번 시트에 없습니다.")
    else:
        st.info("💡 10번 '경기내용' 탭에 데이터가 없습니다.")
# ==================== PART 2 끝 ====================
