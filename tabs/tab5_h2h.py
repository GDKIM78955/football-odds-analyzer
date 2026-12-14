import re
import streamlit as st
import pandas as pd
import numpy as np
from database import load_sheet_data
from infographics import generate_naver_match_infographic, render_clipboard_component


def _strip_disclaimer_tr(html_str):
    """통합 복사 시 개별 카드 하단의 중복 면책 조항 행(<tr>) 제거"""
    return re.sub(
        r'<tr\b[^>]*>(?:(?!<tr\b)[\s\S])*?⚖️\s*이용 안내 및 법적 면책 조항[\s\S]*?</tr>',
        '',
        str(html_str),
        flags=re.IGNORECASE
    )


def _standalone_disclaimer_html():
    """통합 복사 맨 하단에 1회만 부착되는 단일 테이블 법적 면책 조항"""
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


def _to_num_val(val):
    try:
        s = str(val).replace("%", "").strip()
        return float(s) if s and s != "-" and s.lower() != "nan" else 0.0
    except Exception:
        return 0.0


def _compute_h2h_pair_bundle(df_stats_h2h, home_team, away_team):
    """두 팀 간 역대 맞대결(H2H) 종합 지표·전술·득점·인포그래픽 데이터 일괄 산출"""
    hm_s = df_stats_h2h["홈팀"].astype(str).str.strip()
    aw_s = df_stats_h2h["원정팀"].astype(str).str.strip()

    cond_exact = (hm_s == home_team) & (aw_s == away_team)
    cond_all = cond_exact | ((hm_s == away_team) & (aw_s == home_team))

    df_h2h_exact = df_stats_h2h[cond_exact].copy()
    df_h2h_all = df_stats_h2h[cond_all].copy()

    total_n = len(df_h2h_all)
    exact_n = len(df_h2h_exact)
    if total_n == 0:
        return None

    h_wins = draws = a_wins = ov25_cnt = 0
    for _, r in df_h2h_all.iterrows():
        h_g = _to_num_val(r.get("전반득점_홈", 0)) + _to_num_val(r.get("후반득점_홈", 0))
        a_g = _to_num_val(r.get("전반득점_원", 0)) + _to_num_val(r.get("후반득점_원", 0))
        if (h_g + a_g) > 2.5:
            ov25_cnt += 1
        if str(r["홈팀"]).strip() == home_team:
            if h_g > a_g:
                h_wins += 1
            elif h_g == a_g:
                draws += 1
            else:
                a_wins += 1
        else:
            if a_g > h_g:
                h_wins += 1
            elif a_g == h_g:
                draws += 1
            else:
                a_wins += 1

    ex_hw = ex_dr = ex_aw = 0
    for _, r in df_h2h_exact.iterrows():
        h_g = _to_num_val(r.get("전반득점_홈", 0)) + _to_num_val(r.get("후반득점_홈", 0))
        a_g = _to_num_val(r.get("전반득점_원", 0)) + _to_num_val(r.get("후반득점_원", 0))
        if h_g > a_g:
            ex_hw += 1
        elif h_g == a_g:
            ex_dr += 1
        else:
            ex_aw += 1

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
                if col_h in r:
                    h_vals.append(_to_num_val(r[col_h]))
                if col_a in r:
                    a_vals.append(_to_num_val(r[col_a]))
            else:
                if col_a in r:
                    h_vals.append(_to_num_val(r[col_a]))
                if col_h in r:
                    a_vals.append(_to_num_val(r[col_h]))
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
            if "전술_홈" in r and str(r["전술_홈"]).strip():
                home_tacs.append(str(r["전술_홈"]).strip())
            if "전술_원" in r and str(r["전술_원"]).strip():
                away_tacs.append(str(r["전술_원"]).strip())
            h_1h_list.append(_to_num_val(r.get("전반득점_홈", 0)))
            h_2h_list.append(_to_num_val(r.get("후반득점_홈", 0)))
            a_1h_list.append(_to_num_val(r.get("전반득점_원", 0)))
            a_2h_list.append(_to_num_val(r.get("후반득점_원", 0)))
        else:
            if "전술_원" in r and str(r["전술_원"]).strip():
                home_tacs.append(str(r["전술_원"]).strip())
            if "전술_홈" in r and str(r["전술_홈"]).strip():
                away_tacs.append(str(r["전술_홈"]).strip())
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
        "total_n": total_n, "exact_n": exact_n,
        "h2h_all_text": h2h_all_text, "h2h_exact_text": h2h_exact_text,
        "df_summary": df_summary, "df_h_tac": df_h_tac, "df_a_tac": df_a_tac,
        "df_goals": df_goals, "gauge_stats": gauge_stats, "df_raw": df_h2h_all,
        "flat": {
            "매치업": f"{home_team} vs {away_team}",
            "전체전적": f"{total_n}전 {h_wins}승{draws}무{a_wins}패 ({h_win_pct}%)",
            "동일홈/원정": exact_short,
            "평균득점": f"{round(avg_h_tot + avg_a_tot, 2)}골 ({avg_h_tot}:{avg_a_tot})",
            "2.5오버율": f"{ov25_pct}%",
            "평균xG": f"{xg_h} vs {xg_a}"
        }
    }


def _generate_batch_h2h_html(batch_rows):
    """라운드스캔 전체 경기 H2H 통합 요약표 (네이버 블로그/카페용 단일 테이블 + 면책조항)"""
    rows_html = ""
    for i, r in enumerate(batch_rows, 1):
        bg = "#ffffff" if i % 2 == 1 else "#f8fafc"
        rows_html += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12px; color: #475569; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['리그']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 8px; font-size: 13px; font-weight: 800; color: #0f172a; text-align: left; border-bottom: 1px solid #e2e8f0;">{r['매치업']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; font-weight: 700; color: #1d4ed8; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['전체전적']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12px; color: #334155; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['동일홈/원정']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; font-weight: 700; color: #0f172a; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['평균득점']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12.5px; font-weight: 800; color: #e11d48; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['2.5오버율']}</td>
            <td bgcolor="{bg}" style="background-color: {bg}; padding: 8px 6px; font-size: 12px; color: #047857; font-weight: 700; text-align: center; border-bottom: 1px solid #e2e8f0;">{r['평균xG']}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 0 auto; border-collapse: collapse; background-color: #ffffff; border: 2px solid #1e293b;">
        <tr>
            <td colspan="7" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 20px; text-align: left;">
                <div style="font-size: 11.5px; color: #fbbf24; font-weight: 800; margin-bottom: 4px;">⚔️ ROUND SCAN HEAD-TO-HEAD SUMMARY</div>
                <div style="font-size: 20px; font-weight: 800; color: #ffffff;">이번 라운드 등록 경기 역대 맞대결(H2H) 총정리 ({len(batch_rows)}경기)</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">리그</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 8px; font-size: 12px; color: #1e293b; text-align: left; border-bottom: 1px solid #cbd5e1;">매치업 (홈 vs 원정)</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">전체 전적 (홈 기준)</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">동일 홈/원정</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">평균득점 (홈:원)</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">2.5 오버</th>
            <th bgcolor="#e2e8f0" style="background-color: #e2e8f0; padding: 8px 6px; font-size: 12px; color: #1e293b; text-align: center; border-bottom: 1px solid #cbd5e1;">평균 xG</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="7" bgcolor="#f8fafc" style="background-color: #f8fafc; padding: 12px 16px; text-align: left; font-size: 11.5px; color: #475569; border-top: 1px solid #cbd5e1; line-height: 1.75;">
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


def render_tab5(spreadsheet_id):
    st.subheader("⚔️ 홈팀 vs 원정팀 역대 맞대결(H2H) 종합 분석 및 세부 지표")
    st.caption("두 팀을 선택하면 역대 맞대결 경기들의 평균 지표, 사용된 전술 횟수, 전/후반 득점 및 비율(%) 통계가 출력됩니다.")

    stats_sheet_name = "경기내용"
    df_stats_h2h = load_sheet_data(stats_sheet_name, spreadsheet_id)

    # =========================================================
    # 📡 라운드스캔 저장 경기 역대 맞대결(H2H) 일괄 보기 & 복사 (기본 접힘)
    # =========================================================
    with st.expander("📡 [라운드스캔 연동] 등록된 경기 역대 맞대결(H2H) 한눈에 보기 & 일괄 복사", expanded=False):
        st.caption("라운드스캔 시트에 저장된 모든 경기의 역대 맞대결(H2H)을 한 번에 계산해 통합 요약표(전체 복사)와 경기별 상세 카드를 제공합니다.")
        if st.button("🚀 라운드스캔 전체 경기 H2H 일괄 불러오기", type="primary", use_container_width=True, key="btn_t5_batch_h2h"):
            df_rs = load_sheet_data("라운드스캔", spreadsheet_id)
            if df_rs is None or df_rs.empty or "홈팀" not in df_rs.columns:
                st.warning("⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다.")
                st.session_state.pop("t5_batch_h2h", None)
            elif df_stats_h2h.empty:
                st.warning("⚠️ '경기내용' 시트에 데이터가 없습니다.")
                st.session_state.pop("t5_batch_h2h", None)
            else:
                with st.spinner("라운드스캔 경기들의 역대 맞대결(H2H)을 일괄 계산 중입니다..."):
                    batch_list = []
                    seen_pairs = set()
                    for _, r in df_rs.iterrows():
                        hm = str(r.get("홈팀", "")).strip()
                        aw = str(r.get("원정팀", "")).strip()
                        lg = str(r.get("리그명", "")).strip() or "-"
                        if not hm or not aw or (hm, aw) in seen_pairs:
                            continue
                        seen_pairs.add((hm, aw))
                        b = _compute_h2h_pair_bundle(df_stats_h2h, hm, aw)
                        if b:
                            b["league"] = lg
                            b["flat"]["리그"] = lg
                            batch_list.append(b)
                        else:
                            batch_list.append({
                                "home": hm, "away": aw, "league": lg, "empty": True,
                                "flat": {
                                    "리그": lg, "매치업": f"{hm} vs {aw}",
                                    "전체전적": "맞대결 기록 없음", "동일홈/원정": "-",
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
                df_b_disp = pd.DataFrame(flat_rows)[["리그", "매치업", "전체전적", "동일홈/원정", "평균득점", "2.5오버율", "평균xG"]]
                st.dataframe(df_b_disp, use_container_width=True, hide_index=True)

                valid_items = [x for x in batch_list if not x.get("empty")]

                st.markdown("##### 📋 [전체 일괄 복사] 라운드스캔 역대 맞대결(H2H) 통합 복사")
                merge_all_t5 = st.checkbox(
                    "📑 요약표 아래에 경기별 상세 인포그래픽까지 통째로 합쳐서 한 번에 복사하기 (면책조항 1회 자동 정리)",
                    value=False,
                    key="chk_t5_merge_all"
                )
                batch_html = _generate_batch_h2h_html(flat_rows)

                if merge_all_t5 and valid_items:
                    parts = [_strip_disclaimer_tr(batch_html)]
                    for b in valid_items:
                        ind_h = generate_naver_match_infographic(
                            b["home"], b["away"], b["gauge_stats"], b["df_goals"],
                            h2h_all_str=b["h2h_all_text"], h2h_exact_str=b["h2h_exact_text"]
                        )
                        parts.append("<br>" + _strip_disclaimer_tr(ind_h))
                    parts.append(_standalone_disclaimer_html())
                    final_t5_html = "\n".join(parts)
                    render_clipboard_component(final_t5_html, f"t5_batch_merged_{len(flat_rows)}", height=min(1200, 320 + len(valid_items) * 140))
                else:
                    render_clipboard_component(batch_html, f"t5_batch_clip_{len(flat_rows)}", height=min(900, 260 + len(flat_rows) * 42))

                if valid_items:
                    st.markdown("##### 🔍 경기별 상세 H2H 인포그래픽 개별 확인 & 복사 (클릭 시 펼침)")
                    for idx_b, b in enumerate(valid_items):
                        with st.expander(f"⚔️ [{b['league']}] {b['home']} vs {b['away']} — {b['flat']['전체전적']} · 2.5오버 {b['flat']['2.5오버율']}", expanded=False):
                            ind_html = generate_naver_match_infographic(
                                b["home"], b["away"], b["gauge_stats"], b["df_goals"],
                                h2h_all_str=b["h2h_all_text"], h2h_exact_str=b["h2h_exact_text"]
                            )
                            render_clipboard_component(ind_html, f"t5_batch_ind_{idx_b}_{b['home']}_{b['away']}", height=560)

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

    c_h2h_1, c_h2h_2 = st.columns(2)
    sel_home_h2h = c_h2h_1.selectbox("🏠 홈팀 선택", available_h2h_teams, index=default_h_idx, key="sel_h2h_home")
    sel_away_h2h = c_h2h_2.selectbox("🚗 원정팀 선택", available_h2h_teams, index=default_a_idx, key="sel_h2h_away")

    st.markdown("---")

    if not df_stats_h2h.empty and "홈팀" in df_stats_h2h.columns and "원정팀" in df_stats_h2h.columns:
        bundle = _compute_h2h_pair_bundle(df_stats_h2h, sel_home_h2h, sel_away_h2h)

        if bundle is not None:
            st.markdown(f"### 📋 [{sel_home_h2h}] vs [{sel_away_h2h}] 역대 맞대결 기록 (총 {bundle['total_n']}경기 / 홈원정 동일 매치업 {bundle['exact_n']}경기)")
            st.info(f"🏆 **역대 전체 상대전적:** {bundle['h2h_all_text']}\n\n🏠 **홈/원정 동일 조건 상대전적:** {bundle['h2h_exact_text']}")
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

            with st.expander("📊 / 📋 네이버 블로그/카페용 맞대결 인포그래픽 도표 복사 (추천 ⭐)", expanded=True):
                st.markdown("##### 🌟 [네이버 블로그/카페 전용] 맞대결 지표 비교 도표")
                st.caption("초록색 버튼을 1번만 클릭하면 네이버 블로그 서식으로 복사됩니다. 블로그 글쓰기에서 Ctrl+V를 누르세요!")

                naver_info_html = generate_naver_match_infographic(
                    sel_home_h2h, sel_away_h2h, bundle["gauge_stats"], bundle["df_goals"],
                    h2h_all_str=bundle["h2h_all_text"], h2h_exact_str=bundle["h2h_exact_text"]
                )
                render_clipboard_component(naver_info_html, "t4_clip", height=560)

            st.markdown("---")
            st.markdown("### 📋 역대 맞대결 전체 경기 세부 내역")
            pref_h2h_cols = ["시즌", "리그명", "경기날짜", "홈팀", "원정팀", "전반득점_홈", "후반득점_홈", "전반득점_원", "후반득점_원", "전술_홈", "전술_원", "점유율_홈", "점유율_원", "슈팅_홈", "슈팅_원", "유효슈팅_홈", "유효슈팅_원", "xG_홈", "xG_원"]
            show_h2h_cols = [c for c in pref_h2h_cols if c in bundle["df_raw"].columns]
            st.dataframe(bundle["df_raw"][show_h2h_cols] if show_h2h_cols else bundle["df_raw"], use_container_width=True, hide_index=True)
        else:
            st.info(f"💡 [{sel_home_h2h}]와 [{sel_away_h2h}] 간의 과거 맞대결 경기 데이터가 아직 10번 시트에 없습니다.")
    else:
        st.info("💡 10번 '경기내용' 탭에 데이터가 없습니다.")
