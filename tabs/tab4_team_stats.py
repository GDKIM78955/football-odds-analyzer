import re
import streamlit as st
import pandas as pd
from database import load_sheet_data
from infographics import generate_naver_team_stats_infographic, render_clipboard_component


def _strip_disclaimer_tr(html_str):
    """통합 복사 시 개별 카드 하단의 중복 면책 조항 행(<tr>) 제거"""
    return re.sub(
        r'<tr\b[^>]*>(?:(?!<tr\b)[\s\S])*?⚖️\s*이용 안내 및 법적 면책 조항[\s\S]*?</tr>',
        '',
        str(html_str),
        flags=re.IGNORECASE
    )


def _standalone_disclaimer_html():
    """통합 복사 맨 하단에 1회만 부착되는 단일 테이블 법적 면책 조항 (AI 오차 안내 포함)"""
    return """
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 14px auto 0 auto; border-collapse: collapse; background-color: #f8fafc; border: 1px solid #cbd5e1;">
        <tr>
            <td bgcolor="#f8fafc" style="background-color: #f8fafc; padding: 12px 16px; text-align: left; font-size: 11.5px; color: #475569; line-height: 1.75;">
                <div style="font-weight: 800; color: #0f172a; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
                • 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>
                • 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>
                • 제공되는 모든 통계 및 AI 시뮬레이션 지표는 과거 데이터와 해외 배당 흐름을 기반으로 한 순수 참고용 통계 자료입니다.<br>
                • 스포츠 경기 특성상 돌발 변수(부상, 판정, 기후, 전술 변화 등)가 존재하므로 특정 결과의 적중을 확정하거나 보장하지 않습니다.<br>
                • 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속되며, 채널 운영자는 일체의 민·형사상 손해배상 책임을 부담하지 않습니다.
            </td>
        </tr>
    </table>
    """


def _compute_single_team_stats(df_target, team_name):
    """단일 팀의 홈/원정/전체 세부 경기내용 평균 및 전술·득점 통계 계산"""
    df_home_matches = df_target[df_target["홈팀"].astype(str).str.strip() == team_name]
    df_away_matches = df_target[df_target["원정팀"].astype(str).str.strip() == team_name]

    def to_num(series):
        return pd.to_numeric(series.astype(str).str.replace("%", "").str.strip(), errors="coerce").fillna(0)

    h_cnt = len(df_home_matches)
    a_cnt = len(df_away_matches)
    total_cnt = h_cnt + a_cnt
    if total_cnt == 0:
        return None

    h_1h_goals = to_num(df_home_matches["전반득점_홈"]).sum() if h_cnt > 0 and "전반득점_홈" in df_home_matches.columns else 0
    h_2h_goals = to_num(df_home_matches["후반득점_홈"]).sum() if h_cnt > 0 and "후반득점_홈" in df_home_matches.columns else 0
    h_tot_goals = h_1h_goals + h_2h_goals

    a_1h_goals = to_num(df_away_matches["전반득점_원"]).sum() if a_cnt > 0 and "전반득점_원" in df_away_matches.columns else 0
    a_2h_goals = to_num(df_away_matches["후반득점_원"]).sum() if a_cnt > 0 and "후반득점_원" in df_away_matches.columns else 0
    a_tot_goals = a_1h_goals + a_2h_goals

    h_1h_avg = round(h_1h_goals / h_cnt, 2) if h_cnt > 0 else 0.0
    h_2h_avg = round(h_2h_goals / h_cnt, 2) if h_cnt > 0 else 0.0
    h_tot_avg = round(h_tot_goals / h_cnt, 2) if h_cnt > 0 else 0.0

    a_1h_avg = round(a_1h_goals / a_cnt, 2) if a_cnt > 0 else 0.0
    a_2h_avg = round(a_2h_goals / a_cnt, 2) if a_cnt > 0 else 0.0
    a_tot_avg = round(a_tot_goals / a_cnt, 2) if a_cnt > 0 else 0.0

    tot_1h_avg = round((h_1h_goals + a_1h_goals) / total_cnt, 2)
    tot_2h_avg = round((h_2h_goals + a_2h_goals) / total_cnt, 2)
    tot_all_avg = round((h_tot_goals + a_tot_goals) / total_cnt, 2)

    def calc_avg(h_col, a_col):
        h_val = to_num(df_home_matches[h_col]).mean() if h_cnt > 0 and h_col in df_home_matches.columns else 0.0
        a_val = to_num(df_away_matches[a_col]).mean() if a_cnt > 0 and a_col in df_away_matches.columns else 0.0
        h_sum = to_num(df_home_matches[h_col]).sum() if h_cnt > 0 and h_col in df_home_matches.columns else 0.0
        a_sum = to_num(df_away_matches[a_col]).sum() if a_cnt > 0 and a_col in df_away_matches.columns else 0.0
        tot_val = (h_sum + a_sum) / total_cnt
        return round(h_val, 2), round(a_val, 2), round(tot_val, 2)

    poss_h, poss_a, poss_tot = calc_avg("점유율_홈", "점유율_원")
    sot_h, sot_a, sot_tot = calc_avg("유효슈팅_홈", "유효슈팅_원")
    pass_h, pass_a, pass_tot = calc_avg("패스성공률_홈", "패스성공률_원")
    yc_h, yc_a, yc_tot = calc_avg("경고_홈", "경고_원")
    rc_h, rc_a, rc_tot = calc_avg("퇴장_홈", "퇴장_원")
    xg_h, xg_a, xg_tot = calc_avg("xG_홈", "xG_원")
    ratio_h, ratio_a, ratio_tot = calc_avg("유효슈팅비율_홈", "유효슈팅비율_원")

    df_summary = pd.DataFrame({
        "구분": ["점유율 (%)", "유효슈팅 (회)", "패스성공률 (%)", "경고 (회)", "퇴장 (회)", "xG (기대득점)", "유효슈팅비율 (%)"],
        "홈 (Home)": [f"{poss_h}%", f"{sot_h}", f"{pass_h}%", f"{yc_h}", f"{rc_h}", f"{xg_h}", f"{ratio_h}%"],
        "원정 (Away)": [f"{poss_a}%", f"{sot_a}", f"{pass_a}%", f"{yc_a}", f"{rc_a}", f"{xg_a}", f"{ratio_a}%"],
        "시즌 전체 평균": [f"{poss_tot}%", f"{sot_tot}", f"{pass_tot}%", f"{yc_tot}", f"{rc_tot}", f"{xg_tot}", f"{ratio_tot}%"]
    })

    home_tacs = df_home_matches["전술_홈"].dropna().astype(str).str.strip().tolist() if "전술_홈" in df_home_matches.columns else []
    away_tacs = df_away_matches["전술_원"].dropna().astype(str).str.strip().tolist() if "전술_원" in df_away_matches.columns else []
    all_tacs = home_tacs + away_tacs
    unique_tacs = sorted(list(set([t for t in all_tacs if t and t != "-"])))

    tac_rows = []
    main_tac = "-"
    if unique_tacs and total_cnt > 0:
        for t in unique_tacs:
            h_c = home_tacs.count(t)
            a_c = away_tacs.count(t)
            tot_c = h_c + a_c
            ratio = round((tot_c / total_cnt) * 100, 1)
            tac_rows.append({
                "전술 (포메이션)": t,
                "전체 사용 횟수": f"{tot_c}회 ({ratio}%)",
                "홈경기 사용": f"{h_c}회",
                "원정경기 사용": f"{a_c}회",
                "_cnt": tot_c
            })
        tac_rows.sort(key=lambda x: x["_cnt"], reverse=True)
        main_tac = tac_rows[0]["전술 (포메이션)"]
        for tr in tac_rows:
            tr.pop("_cnt", None)
    tac_df = pd.DataFrame(tac_rows) if tac_rows else pd.DataFrame()

    df_goals = pd.DataFrame({
        "구분": ["홈 (평균)", "원정 (평균)", "시즌 전체 평균"],
        "전반 총득점": [int(h_1h_goals), int(a_1h_goals), "-"],
        "후반 총득점": [int(h_2h_goals), int(a_2h_goals), "-"],
        "총점": [int(h_tot_goals), int(a_tot_goals), "-"],
        "전반 평균": [h_1h_avg, a_1h_avg, tot_1h_avg],
        "후반 평균": [h_2h_avg, a_2h_avg, tot_2h_avg],
        "합계 평균": [h_tot_avg, a_tot_avg, tot_all_avg]
    })

    return {
        "team": team_name,
        "total_cnt": total_cnt, "h_cnt": h_cnt, "a_cnt": a_cnt,
        "df_summary": df_summary, "tac_df": tac_df, "df_goals": df_goals,
        "flat": {
            "팀명": team_name,
            "경기수": f"{total_cnt}전 (홈{h_cnt}/원{a_cnt})",
            "평균득점": tot_all_avg,
            "전/후반득점": f"{tot_1h_avg} / {tot_2h_avg}",
            "xG": xg_tot,
            "점유율(%)": poss_tot,
            "유효슈팅": sot_tot,
            "패스(%)": pass_tot,
            "경고": yc_tot,
            "주력전술": main_tac
        }
    }


def _generate_match_grouped_team_stats_html(match_pairs, season_label, custom_title=None):
    """경기별(홈 vs 원정)로 묶인 팀 세부 경기내용 평균 요약표 (단일 테이블 + 면책조항)"""
    title_txt = custom_title or f"이번 라운드 경기별 팀 세부 경기내용 평균 총정리 ({len(match_pairs)}경기)"
    rows_html = ""
    for m_idx, mp in enumerate(match_pairs, 1):
        dt_str = f" · {mp['date']}" if mp.get("date") and mp["date"] != "-" else ""
        rows_html += f"""
        <tr>
            <td colspan="8" bgcolor="#f1f5f9" style="background-color: #f1f5f9; padding: 7px 12px; font-size: 12px; font-weight: 800; color: #1e3a8a; text-align: left; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1;">
                ⚽ MATCH {m_idx} &nbsp;|&nbsp; [{mp['league']}{dt_str}] {mp['home']} (홈) vs {mp['away']} (원정)
            </td>
        </tr>
        """
        for side_lbl, side_fg, res_obj in [("🏠 홈", "#1d4ed8", mp.get("h_res")), ("🚗 원정", "#e11d48", mp.get("a_res"))]:
            bg = "#ffffff" if side_lbl.startswith("🏠") else "#f8fafc"
            if not res_obj:
                t_nm = mp["home"] if side_lbl.startswith("🏠") else mp["away"]
                rows_html += f"""
                <tr>
                    <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 11.5px; font-weight: 800; color: {side_fg}; text-align: center; border-bottom: 1px solid #e2e8f0;">{side_lbl}</td>
                    <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 8px; font-size: 13px; font-weight: 800; color: #0f172a; text-align: left; border-bottom: 1px solid #e2e8f0;">{t_nm}</td>
                    <td colspan="6" bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12px; color: #64748b; text-align: center; border-bottom: 1px solid #e2e8f0;">시즌 경기 기록 없음</td>
                </tr>
                """
                continue
            r = res_obj["flat"]
            rows_html += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 11.5px; font-weight: 800; color: {side_fg}; text-align: center; border-bottom: 1px solid #e2e8f0;">{side_lbl}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 8px; font-size: 13px; font-weight: 800; color: #0f172a; text-align: left; border-bottom: 1px solid #e2e8f0;">{r['팀명']}<br><span style="font-size: 11px; font-weight: 500; color: #64748b;">{r['경기수']}</span></td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 13px; font-weight: 800; color: #1d4ed8; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['평균득점']}골<br><span style="font-size: 11px; font-weight: 500; color: #64748b;">({r['전/후반득점']})</span></td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 13px; font-weight: 800; color: #047857; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['xG']}</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; color: #334155; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['점유율(%)']}%</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; color: #334155; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['유효슈팅']}회</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; color: #334155; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['패스(%)']}%</td>
                <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; font-weight: 700; color: #0f172a; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['주력전술']}</td>
            </tr>
            """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: #ffffff; border: 2px solid #1e293b;">
        <tr>
            <td colspan="8" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">📈 MATCHUP TEAM AVERAGE STATS ({season_label})</div>
                <div style="font-size: 20px; font-weight: 800; color: #ffffff;">{title_txt}</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">구분</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 8px; font-size: 12px; color: #1e293b; text-align: left; border-bottom: 1px solid #cbd5e1;">팀명 (표본)</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">평균득점 (전/후)</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">평균 xG</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">점유율</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">유효슈팅</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">패스성공</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">주력전술</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="8" bgcolor="#f8fafc" style="background-color: #f8fafc; padding: 12px 16px; text-align: left; font-size: 11.5px; color: #475569; border-top: 1px solid #cbd5e1; line-height: 1.75;">
                <div style="font-weight: 800; color: #0f172a; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
                • 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>
                • 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>
                • 제공되는 모든 통계 및 AI 시뮬레이션 지표는 과거 데이터와 해외 배당 흐름을 기반으로 한 순수 참고용 통계 자료입니다.<br>
                • 스포츠 경기 특성상 돌발 변수(부상, 판정, 기후, 전술 변화 등)가 존재하므로 특정 결과의 적중을 확정하거나 보장하지 않습니다.<br>
                • 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속되며, 채널 운영자는 일체의 민·형사상 손해배상 책임을 부담하지 않습니다.
            </td>
        </tr>
    </table>
    """


def render_tab4(spreadsheet_id):
    st.subheader("📈 팀별 과거 세부 경기내용 평균계산기 (단일 팀 기준)")

    stats_sheet_name = "경기내용"

    df_stats_all = pd.DataFrame()
    try:
        df_stats_all = load_sheet_data(stats_sheet_name, spreadsheet_id)
    except Exception:
        pass

    c_f1, c_f2, c_f3 = st.columns(3)
    available_seasons = ["전체"] + sorted(df_stats_all["시즌"].dropna().astype(str).str.strip().unique().tolist(), reverse=True) if not df_stats_all.empty and "시즌" in df_stats_all.columns else ["전체", "25-26"]
    available_leagues = ["전체"] + sorted(df_stats_all["리그명"].dropna().astype(str).str.strip().unique().tolist()) if not df_stats_all.empty and "리그명" in df_stats_all.columns else ["전체", "PL"]

    teams_set = set()
    if not df_stats_all.empty:
        if "홈팀" in df_stats_all.columns:
            teams_set.update(df_stats_all["홈팀"].dropna().astype(str).str.strip().unique())
        if "원정팀" in df_stats_all.columns:
            teams_set.update(df_stats_all["원정팀"].dropna().astype(str).str.strip().unique())
    available_teams = sorted([t for t in teams_set if t]) if teams_set else ["맨체스터시티", "리버풀", "본머스", "웨스트햄"]

    sel_season = c_f1.selectbox("시즌", available_seasons, index=1 if len(available_seasons) > 1 else 0, key="sel_stat_season")
    sel_league = c_f2.selectbox("경기구분 (리그)", available_leagues, index=0, key="sel_stat_league")
    sel_team = c_f3.selectbox("경기목록 (팀이름)", available_teams, key="sel_stat_team")

    # =========================================================
    # 📡 라운드스캔 경기별(홈 vs 원정) 세부 지표 묶음 & 통합 복사 (기본 접힘)
    # =========================================================
    with st.expander("📡 [라운드스캔 연동] 등록된 경기별 팀 세부 지표 한눈에 보기 & 통합 복사", expanded=False):
        st.caption("라운드스캔 시트의 경기를 매치업(홈 vs 원정) 단위로 묶어 전체 요약표와 각 경기별 [양 팀 요약 + 홈팀 상세 + 원정팀 상세] 원클릭 복사를 제공합니다.")
        if st.button("🚀 라운드스캔 경기별 팀 세부 지표 일괄 불러오기", type="primary", use_container_width=True, key="btn_t4_batch_scan"):
            df_rs = load_sheet_data("라운드스캔", spreadsheet_id)
            if df_rs is None or df_rs.empty or "홈팀" not in df_rs.columns:
                st.warning("⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다.")
                st.session_state.pop("t4_batch_match_pairs", None)
            elif df_stats_all.empty:
                st.warning("⚠️ '경기내용' 시트에 데이터가 없습니다.")
                st.session_state.pop("t4_batch_match_pairs", None)
            else:
                with st.spinner("라운드스캔 경기별 양 팀 세부 경기내용 평균을 일괄 계산 중입니다..."):
                    df_base = df_stats_all.copy()
                    if sel_season != "전체" and "시즌" in df_base.columns:
                        df_base = df_base[df_base["시즌"].astype(str).str.strip() == sel_season]

                    seen_pairs = set()
                    match_pairs = []
                    for _, r in df_rs.iterrows():
                        lg = str(r.get("리그명", "")).strip() or "전체"
                        dt = str(r.get("경기날짜", r.get("날짜", ""))).strip() or "-"
                        hm = str(r.get("홈팀", "")).strip()
                        aw = str(r.get("원정팀", "")).strip()
                        if not hm or not aw or (hm, aw, lg) in seen_pairs:
                            continue
                        seen_pairs.add((hm, aw, lg))

                        df_lg = df_base[df_base["리그명"].astype(str).str.strip() == lg] if ("리그명" in df_base.columns and lg != "전체") else df_base
                        res_h = _compute_single_team_stats(df_lg, hm) or _compute_single_team_stats(df_base, hm)
                        if res_h:
                            res_h["league"] = lg
                            res_h["season"] = sel_season

                        res_a = _compute_single_team_stats(df_lg, aw) or _compute_single_team_stats(df_base, aw)
                        if res_a:
                            res_a["league"] = lg
                            res_a["season"] = sel_season

                        match_pairs.append({
                            "league": lg,
                            "date": dt,
                            "home": hm,
                            "away": aw,
                            "h_res": res_h,
                            "a_res": res_a
                        })

                    st.session_state["t4_batch_match_pairs"] = match_pairs
                    st.session_state["t4_batch_season"] = sel_season

        if "t4_batch_match_pairs" in st.session_state:
            match_pairs = st.session_state["t4_batch_match_pairs"]
            if not match_pairs:
                st.info("💡 라운드스캔 경기 중 '경기내용' 시트에 매칭되는 기록이 없습니다.")
            else:
                disp_rows = []
                for idx_m, mp in enumerate(match_pairs, 1):
                    m_lbl = f"#{idx_m} [{mp['league']}] {mp['home']} vs {mp['away']}"
                    for side_s, res_o in [("🏠 홈", mp["h_res"]), ("🚗 원정", mp["a_res"])]:
                        if res_o:
                            fl = res_o["flat"]
                            disp_rows.append({
                                "매치업": m_lbl, "구분": side_s, "팀명": fl["팀명"],
                                "경기수": fl["경기수"], "평균득점": fl["평균득점"],
                                "전/후반득점": fl["전/후반득점"], "xG": fl["xG"],
                                "점유율(%)": fl["점유율(%)"], "유효슈팅": fl["유효슈팅"],
                                "패스(%)": fl["패스(%)"], "주력전술": fl["주력전술"]
                            })
                        else:
                            disp_rows.append({
                                "매치업": m_lbl, "구분": side_s,
                                "팀명": mp["home"] if side_s.startswith("🏠") else mp["away"],
                                "경기수": "기록 없음", "평균득점": 0.0, "전/후반득점": "-",
                                "xG": 0.0, "점유율(%)": 0.0, "유효슈팅": 0.0, "패스(%)": 0.0, "주력전술": "-"
                            })
                st.dataframe(pd.DataFrame(disp_rows), use_container_width=True, hide_index=True)

                sn_lbl = st.session_state.get("t4_batch_season", sel_season)
                st.markdown("##### 📋 [전체 일괄 복사] 이번 라운드 경기별 팀 세부 지표 요약표")
                batch_html = _generate_match_grouped_team_stats_html(match_pairs, sn_lbl)
                render_clipboard_component(batch_html, f"t4_batch_clip_{len(match_pairs)}", height=min(960, 260 + len(match_pairs) * 95))

                st.markdown("##### 🔍 경기별 통합 복사 (클릭 시 [양 팀 요약 + 홈팀 상세 + 원정팀 상세] 원클릭 복사)")
                for idx_m, mp in enumerate(match_pairs):
                    h_avg_s = f"{mp['h_res']['flat']['평균득점']}골/xG {mp['h_res']['flat']['xG']}" if mp["h_res"] else "기록없음"
                    a_avg_s = f"{mp['a_res']['flat']['평균득점']}골/xG {mp['a_res']['flat']['xG']}" if mp["a_res"] else "기록없음"
                    with st.expander(f"⚽ [{mp['league']}] {mp['home']} ({h_avg_s}) vs {mp['away']} ({a_avg_s}) — 양 팀 세부 지표 통합 복사", expanded=False):
                        pair_sum_html = _generate_match_grouped_team_stats_html(
                            [mp], sn_lbl,
                            custom_title=f"[{mp['league']}] {mp['home']} vs {mp['away']} 양 팀 세부 경기내용 비교"
                        )
                        parts = [_strip_disclaimer_tr(pair_sum_html)]
                        for res_o in (mp["h_res"], mp["a_res"]):
                            if res_o:
                                m_info = f"총 {res_o['total_cnt']}경기: 홈 {res_o['h_cnt']} / 원정 {res_o['a_cnt']}"
                                ind_h = generate_naver_team_stats_infographic(
                                    res_o["team"], res_o["season"], res_o["league"], m_info,
                                    res_o["df_summary"], res_o["tac_df"], res_o["df_goals"]
                                )
                                parts.append("<br>" + _strip_disclaimer_tr(ind_h))
                        parts.append(_standalone_disclaimer_html())
                        merged_match_html = "\n".join(parts)
                        render_clipboard_component(merged_match_html, f"t4_match_merged_{idx_m}_{mp['home']}_{mp['away']}", height=1100)

    st.markdown("---")

    # =========================================================
    # 🚀 기존 수동 단일 팀 세부 지표 분석 실행
    # =========================================================
    st.markdown("### 🚀 단일 팀 세부 지표 분석 실행")
    st.info("💡 조건을 선택한 후 아래 버튼을 누르면 해당 팀의 세부 지표와 인포그래픽이 생성됩니다.")

    if st.button("🔥 팀 지표 분석 시작하기", type="primary", use_container_width=True):
        if df_stats_all.empty:
            st.warning("💡 '경기내용' 시트에 데이터가 없거나 불러오지 못했습니다.")
            st.session_state["t4_analyzed"] = False
        else:
            with st.spinner(f"[{sel_team}]의 과거 경기 데이터를 분석 중입니다..."):
                df_target = df_stats_all.copy()
                if sel_season != "전체" and "시즌" in df_target.columns:
                    df_target = df_target[df_target["시즌"].astype(str).str.strip() == sel_season]
                if sel_league != "전체" and "리그명" in df_target.columns:
                    df_target = df_target[df_target["리그명"].astype(str).str.strip() == sel_league]

                res = _compute_single_team_stats(df_target, sel_team)
                if res is None:
                    st.warning(f"💡 선택한 조건(시즌: {sel_season}, 리그: {sel_league})에 [{sel_team}]의 경기 기록이 없습니다.")
                    st.session_state["t4_analyzed"] = False
                else:
                    st.session_state["t4_analyzed"] = True
                    st.session_state["t4_res"] = res
                    st.session_state["t4_meta"] = (sel_team, sel_season, sel_league)

    if st.session_state.get("t4_analyzed", False) and "t4_res" in st.session_state:
        res = st.session_state["t4_res"]
        m_team, m_season, m_league = st.session_state.get("t4_meta", (sel_team, sel_season, sel_league))

        st.markdown(f"### 📋 [{m_team}] 시즌 평균 지표 종합 요약 (총 {res['total_cnt']}경기: 홈 {res['h_cnt']}경기 / 원정 {res['a_cnt']}경기)")
        st.dataframe(res["df_summary"], use_container_width=True, hide_index=True)

        st.markdown("---")
        st.markdown("### ♟️ 팀 전술(포메이션) 사용 횟수 및 비율")
        if not res["tac_df"].empty:
            st.dataframe(res["tac_df"], use_container_width=True, hide_index=True)
        else:
            st.info("💡 등록된 전술 데이터가 없습니다.")

        st.markdown("---")
        st.markdown("### ⚽ 전/후반 득점 통계표")
        st.dataframe(res["df_goals"], use_container_width=True, hide_index=True)

        with st.expander("📊 / 📋 네이버 블로그/카페용 팀 지표 인포그래픽 도표 복사 (추천 ⭐)", expanded=True):
            st.markdown(f"##### 🌟 [네이버 블로그/카페 전용] [{m_team}] 시즌 지표 인포그래픽 카드")
            st.caption("초록색 버튼을 1번만 클릭하면 네이버 블로그 서식으로 복사됩니다. 블로그 글쓰기에서 Ctrl+V를 누르세요!")

            match_info_str = f"총 {res['total_cnt']}경기: 홈 {res['h_cnt']} / 원정 {res['a_cnt']}"
            naver_team_html = generate_naver_team_stats_infographic(
                m_team, m_season, m_league, match_info_str,
                res["df_summary"], res["tac_df"], res["df_goals"]
            )

            render_clipboard_component(naver_team_html, "t3_clip", height=620)
