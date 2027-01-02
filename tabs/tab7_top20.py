# ==================== PART 1 시작 ====================
import streamlit as st
import pandas as pd
import numpy as np
from database import load_sheet_data
from tabs.tab2_scanner import (
    get_preprocessed_bm_db_v3,
    OU_OPTIONS,
    parse_hc_lines,
    parse_ou_line,
    format_hc_lines
)
from infographics import render_clipboard_component


def _safe_flt(val, default=0.0):
    try:
        res = float(str(val).replace("%", "").strip())
        return res if res > 0 else default
    except Exception:
        return default


def _bayesian_reliability_score(hits, total, cat):
    """표본 수 뻥튀기(예: 1전 1승 100%) 방지용 신뢰도 보정 점수"""
    if total <= 0:
        return 0.0
    prior_p = 0.333 if cat == "승무패" else 0.50
    prior_k = 4.0
    return round(((hits + prior_k * prior_p) / (total + prior_k)) * 100.0, 1)


def compute_round_odds_ranking(
    spreadsheet_id,
    bookmakers,
    overseas_bookmakers,
    tol=0.03,
    min_match_cnt=5,
    default_ou=2.5,
    df_scan_raw=None,
):
    """
    [공용 엔진] 라운드스캔 전경기 대상 과거 동일배당 통계 순위 산출
    - tab7_top20.py 와 all_in_one_report.py 가 100% 동일한 순위·수치를 공유
    """
    if df_scan_raw is None:
        df_scan_raw = load_sheet_data("라운드스캔", spreadsheet_id)
    if df_scan_raw is None or df_scan_raw.empty:
        return [], 0, 0

    cached_dbs = {bm: get_preprocessed_bm_db_v3(bm, spreadsheet_id) for bm in bookmakers}
    ranked_matches = []

    for _, r in df_scan_raw.iterrows():
        season = str(r.get("시즌", "26-27")).strip()
        league = str(r.get("리그명", "PL")).strip()
        m_date = str(r.get("경기날짜", r.get("날짜", "-"))).strip()
        home = str(r.get("홈팀", "")).strip()
        away = str(r.get("원정팀", "")).strip()
        if not home or not away:
            continue

        row_hc_lines = parse_hc_lines(r.get("핸디캡기준", ""), [-1.0])
        row_ou_line = parse_ou_line(r.get("언오버기준", ""), default_ou)

        bh = _safe_flt(r.get("배트맨_홈"), 0.0)
        bd = _safe_flt(r.get("배트맨_무"), 0.0)
        ba = _safe_flt(r.get("배트맨_원"), 0.0)

        all_bms_odds = {"배트맨": (bh, bd, ba)}
        valid_oh, valid_od, valid_oa = [], [], []
        for obm in overseas_bookmakers:
            oh = _safe_flt(r.get(f"{obm}_홈"), 0.0)
            od = _safe_flt(r.get(f"{obm}_무"), 0.0)
            oa = _safe_flt(r.get(f"{obm}_원"), 0.0)
            all_bms_odds[obm] = (oh, od, oa)
            if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                valid_oh.append(oh)
                valid_od.append(od)
                valid_oa.append(oa)

        avg_oh = round(float(np.mean(valid_oh)), 2) if valid_oh else 0.0
        avg_od = round(float(np.mean(valid_od)), 2) if valid_od else 0.0
        avg_oa = round(float(np.mean(valid_oa)), 2) if valid_oa else 0.0

        tot_wdl_cnt, tot_hw, tot_dr, tot_aw = 0, 0, 0, 0
        tot_ou_cnt, tot_ov, tot_un = 0, 0, 0
        active_bm_cnt = 0

        for bm in bookmakers:
            h_v, d_v, a_v = all_bms_odds.get(bm, (0.0, 0.0, 0.0))
            if h_v < 1.01 or d_v < 1.01 or a_v < 1.01:
                continue
            active_bm_cnt += 1
            prep_db = cached_dbs.get(bm)
            if not prep_db:
                continue

            h_arr, d_arr, a_arr = prep_db["h_arr"], prep_db["d_arr"], prep_db["a_arr"]
            cond = (
                (h_arr >= h_v - tol) & (h_arr <= h_v + tol) &
                (d_arr >= d_v - tol) & (d_arr <= d_v + tol) &
                (a_arr >= a_v - tol) & (a_arr <= a_v + tol)
            )
            c_cnt = int(np.sum(cond))
            if c_cnt > 0:
                m_res = prep_db["res_arr"][cond]
                tot_wdl_cnt += c_cnt
                tot_hw += int(np.sum(m_res == "홈승"))
                tot_dr += int(np.sum(m_res == "무승부"))
                tot_aw += int(np.sum(m_res == "원정승"))

                v_goals = prep_db["tot_goals_arr"][cond]
                v_goals = v_goals[v_goals >= 0]
                c_ou = int(len(v_goals))
                if c_ou > 0:
                    c_ov = int(np.sum(v_goals > row_ou_line))
                    tot_ou_cnt += c_ou
                    tot_ov += c_ov
                    tot_un += int(c_ou - c_ov)

        win_prob = round((tot_hw / tot_wdl_cnt) * 100, 1) if tot_wdl_cnt > 0 else 0.0
        draw_prob = round((tot_dr / tot_wdl_cnt) * 100, 1) if tot_wdl_cnt > 0 else 0.0
        lose_prob = round((tot_aw / tot_wdl_cnt) * 100, 1) if tot_wdl_cnt > 0 else 0.0
        over_prob = round((tot_ov / tot_ou_cnt) * 100, 1) if tot_ou_cnt > 0 else 0.0
        under_prob = round((tot_un / tot_ou_cnt) * 100, 1) if tot_ou_cnt > 0 else 0.0

        # 최소 매칭 건수 충족 후보 우선, 없을 경우 1건 이상 매칭 후보로 전경기 순위 포함
        candidates = []
        if tot_wdl_cnt > 0:
            for lbl, prob, hits, key_code in [
                ("🏠 홈승", win_prob, tot_hw, "H"),
                ("⚖️ 무승부", draw_prob, tot_dr, "D"),
                ("🚗 원정승", lose_prob, tot_aw, "A"),
            ]:
                adj = _bayesian_reliability_score(hits, tot_wdl_cnt, "승무패")
                candidates.append((lbl, prob, hits, tot_wdl_cnt, "승무패", adj, key_code, tot_wdl_cnt >= min_match_cnt))

        if tot_ou_cnt > 0:
            for lbl, prob, hits, key_code in [
                (f"📈 {row_ou_line} 오버", over_prob, tot_ov, "OV"),
                (f"📉 {row_ou_line} 언더", under_prob, tot_un, "UN"),
            ]:
                adj = _bayesian_reliability_score(hits, tot_ou_cnt, "언오버")
                candidates.append((lbl, prob, hits, tot_ou_cnt, "언오버", adj, key_code, tot_ou_cnt >= min_match_cnt))

        if candidates:
            # 1순위: 최소 표본 충족 여부 -> 2순위: 신뢰도 보정 점수 -> 3순위: 실제 적중률 -> 4순위: 표본수
            candidates.sort(key=lambda x: (x[7], x[5], x[1], x[3]), reverse=True)
            best_pick = candidates[0]
            second_pick = candidates[1] if len(candidates) > 1 else None
            best_label, best_prob, best_hits, best_total, best_cat, best_adj, best_code, is_qual = best_pick
            second_str = f"{second_pick[0]} ({second_pick[1]}%)" if second_pick else "-"
        else:
            best_label, best_prob, best_hits, best_total, best_cat, best_adj, best_code, is_qual = (
                "⚪ 표본 없음", 0.0, 0, 0, "없음", 0.0, "N", False
            )
            second_str = "-"

        ranked_matches.append({
            "season": season,
            "league": league,
            "date": m_date,
            "home": home,
            "away": away,
            "batman_odds": (bh, bd, ba),
            "overseas_avg": (avg_oh, avg_od, avg_oa),
            "all_odds": all_bms_odds,
            "hc_lines": row_hc_lines,
            "ou_line": row_ou_line,
            "active_bm_cnt": active_bm_cnt,
            "tot_wdl_cnt": tot_wdl_cnt,
            "tot_hw": tot_hw,
            "tot_dr": tot_dr,
            "tot_aw": tot_aw,
            "win_prob": win_prob,
            "draw_prob": draw_prob,
            "lose_prob": lose_prob,
            "tot_ou_cnt": tot_ou_cnt,
            "tot_ov": tot_ov,
            "tot_un": tot_un,
            "over_prob": over_prob,
            "under_prob": under_prob,
            "best_label": best_label,
            "best_prob": best_prob,
            "best_hits": best_hits,
            "best_total": best_total,
            "best_cat": best_cat,
            "best_adj": best_adj,
            "best_code": best_code,
            "qualified": is_qual,
            "second_str": second_str,
        })

    ranked_matches.sort(
        key=lambda x: (x["qualified"], x["best_adj"], x["best_prob"], x["best_total"]),
        reverse=True,
    )

    total_n = len(ranked_matches)
    qual_n = sum(1 for x in ranked_matches if x["qualified"])
    for idx, item in enumerate(ranked_matches, 1):
        item["rank"] = idx
        item["total_ranked"] = total_n

    return ranked_matches, len(df_scan_raw), qual_n


def generate_naver_top20_ranking_infographic(
    ranked_list,
    min_cnt_used=5,
    ou_line=2.5,
    show_odds=False,
    theme_mode="dark",
    include_disclaimer=True,
    bm_count=11,
    total_scanned=None,
):
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "kpi_bg": "#111827" if is_dark else "#f1f5f9",
        "th_bg": "#1e293b" if is_dark else "#cbd5e1",
        "th_fg": "#38bdf8" if is_dark else "#1e293b",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f1f5f9",
        "bd": "#334155" if is_dark else "#cbd5e1",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#475569",
        "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "red": "#fb7185" if is_dark else "#be123c",
        "green": "#34d399" if is_dark else "#047857",
        "gold": "#fbbf24" if is_dark else "#c2410c",
    }

    if not ranked_list:
        return f"""
        <table width="100%" cellpadding="0" cellspacing="0" style="max-width: 780px; margin: 0 auto; border-collapse: collapse; border: 1px solid {p['bd']};">
            <tr>
                <td bgcolor="{p['row1']}" style="background-color: {p['row1']}; padding: 20px; text-align: center; color: {p['sub']}; font-family: 'Malgun Gothic', sans-serif;">
                    산출된 과거 배당 통계 순위 데이터가 없습니다.
                </td>
            </tr>
        </table>
        """

    total_shown = len(ranked_list)
    total_all = total_scanned if total_scanned else total_shown
    valid_probs = [x["best_prob"] for x in ranked_list if x["best_total"] > 0]
    avg_best_prob = round(sum(valid_probs) / len(valid_probs), 1) if valid_probs else 0.0
    wdl_cnt = sum(1 for x in ranked_list if x["best_cat"] == "승무패")
    ou_cnt = sum(1 for x in ranked_list if x["best_cat"] == "언오버")

    rows_html = ""
    for idx, item in enumerate(ranked_list):
        rank_num = item.get("rank", idx + 1)
        bg_row = p["row1"] if idx % 2 == 0 else p["row2"]

        if rank_num == 1:
            rk_bg, rk_fg, rk_txt = "#b45309", "#ffffff", "🥇 1위"
        elif rank_num == 2:
            rk_bg, rk_fg, rk_txt = "#475569", "#ffffff", "🥈 2위"
        elif rank_num == 3:
            rk_bg, rk_fg, rk_txt = "#7c2d12", "#ffffff", "🥉 3위"
        else:
            rk_bg, rk_fg, rk_txt = "#1e293b", "#f8fafc", f"{rank_num}위"

        best_lbl = item["best_label"]
        best_prob = item["best_prob"]
        best_hits = item["best_hits"]
        best_tot = item["best_total"]
        qual_badge = "" if item.get("qualified", True) else f" <span style='font-size:10px; color:{p['sub']};'>[소표본]</span>"

        if "홈승" in best_lbl:
            h_col, a_col = p["blue"], p["sub"]
            pick_bg = "#0c2d48" if is_dark else "#dbeafe"
            pick_fg = p["blue"]
        elif "원정승" in best_lbl:
            h_col, a_col = p["sub"], p["red"]
            pick_bg = "#3b1224" if is_dark else "#ffe4e6"
            pick_fg = p["red"]
        elif "무승부" in best_lbl:
            h_col, a_col = p["txt"], p["txt"]
            pick_bg = "#064e3b" if is_dark else "#d1fae5"
            pick_fg = p["green"]
        elif "오버" in best_lbl:
            h_col, a_col = p["txt"], p["txt"]
            pick_bg = "#431407" if is_dark else "#ffedd5"
            pick_fg = p["gold"]
        elif "언더" in best_lbl:
            h_col, a_col = p["txt"], p["txt"]
            pick_bg = "#1e1b4b" if is_dark else "#e0e7ff"
            pick_fg = "#a5b4fc" if is_dark else "#4338ca"
        else:
            h_col, a_col = p["sub"], p["sub"]
            pick_bg = p["row2"]
            pick_fg = p["sub"]

        bh, bd, ba = item["batman_odds"]
        oh, od, oa = item["overseas_avg"]
        odds_sub_html = (
            f"<div style='font-size: 10.5px; color: {p['sub']}; margin-top: 3px;'>"
            f"배트맨 {bh}/{bd}/{ba} · 해외 {oh}/{od}/{oa}</div>"
            if show_odds and bh > 0 else ""
        )

        item_ou = item.get("ou_line", ou_line)
        wdl_summary = f"승 {item['win_prob']}% · 무 {item['draw_prob']}% · 패 {item['lose_prob']}%"
        ou_summary = f"{item_ou}오버 {item['over_prob']}% · 언더 {item['under_prob']}%"

        rows_html += f"""
        <tr>
            <td bgcolor="{bg_row}" style="background-color: {bg_row}; padding: 10px 5px; text-align: center; vertical-align: middle; width: 10%; border-bottom: 1px solid {p['bd']}; white-space: nowrap;">
                <span style="display: inline-block; background-color: {rk_bg}; color: {rk_fg}; font-weight: 800; font-size: 11.5px; padding: 4px 8px; border-radius: 5px;">{rk_txt}</span>
            </td>
            <td bgcolor="{bg_row}" style="background-color: {bg_row}; padding: 10px 5px; text-align: center; vertical-align: middle; width: 15%; border-bottom: 1px solid {p['bd']}; white-space: nowrap;">
                <div style="font-size: 11.5px; color: {p['txt']}; font-weight: 800;">[{item['league']}]</div>
                <div style="font-size: 10.5px; color: {p['sub']}; margin-top: 2px;">{item['date']}</div>
            </td>
            <td bgcolor="{bg_row}" style="background-color: {bg_row}; padding: 10px 8px; text-align: center; vertical-align: middle; width: 32%; border-bottom: 1px solid {p['bd']}; word-break: keep-all;">
                <div style="line-height: 1.35;">
                    <span style="font-weight: 800; color: {h_col}; font-size: 14px;">{item['home']}</span>
                    <span style="font-size: 11px; color: {p['sub']}; font-weight: 700; margin: 0 4px;">VS</span>
                    <span style="font-weight: 800; color: {a_col}; font-size: 14px;">{item['away']}</span>
                </div>
                {odds_sub_html}
            </td>
            <td bgcolor="{pick_bg}" style="background-color: {pick_bg}; padding: 9px 6px; text-align: center; vertical-align: middle; width: 22%; border-bottom: 1px solid {p['bd']}; border-left: 1px solid {p['bd']}; border-right: 1px solid {p['bd']}; white-space: nowrap;">
                <div style="font-size: 13px; font-weight: 900; color: {pick_fg};">{best_lbl}{qual_badge}</div>
                <div style="font-size: 12px; font-weight: 800; color: {p['txt']}; margin-top: 2px;">
                    출현율 <span style="color: {pick_fg};">{best_prob}%</span>
                    <span style="font-size: 10.5px; color: {p['sub']};">({best_hits}/{best_tot}건)</span>
                </div>
            </td>
            <td bgcolor="{bg_row}" style="background-color: {bg_row}; padding: 9px 6px; text-align: center; vertical-align: middle; width: 21%; border-bottom: 1px solid {p['bd']}; white-space: nowrap;">
                <div style="font-size: 11.5px; font-weight: 800; color: {p['body']}; margin-bottom: 2px;">🥈 {item['second_str']}</div>
                <div style="font-size: 10px; color: {p['sub']};">{wdl_summary}</div>
                <div style="font-size: 10px; color: {p['sub']}; margin-top: 1px;">{ou_summary}</div>
            </td>
        </tr>
        """

    disc_tr = ""
    if include_disclaimer:
        disc_bg = "#0f172a" if is_dark else "#f8fafc"
        disc_tfg = "#fbbf24" if is_dark else "#0f172a"
        disc_tr = f"""
        <tr>
            <td colspan="5" bgcolor="{disc_bg}" style="background-color: {disc_bg}; padding: 12px 16px; text-align: left; font-size: 11px; color: {p['sub']}; border-top: 1px solid {p['bd']}; line-height: 1.75; word-break: keep-all;">
                <div style="font-weight: 800; color: {disc_tfg}; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
• 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>
• 본 순위표는 과거 동일배당 매칭 빈도와 출현율만을 객관적으로 집계한 통계 자료이며, 특정 결과의 적중을 권유·보장하지 않습니다.<br>
• 실제 경기에는 결장자·최근 폼 등 당일 변수가 존재하므로, 개별 경기 올인원 리포트의 AI 전력 시뮬레이션과 함께 교차 검토하시기 바랍니다.<br>
• 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속됩니다.
            </td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 780px; margin: 0 auto; border-collapse: collapse; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']};">
        <tr>
            <td colspan="4" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 18px; vertical-align: middle; text-align: left;">
                <div style="font-size: 11px; color: #fbbf24; font-weight: 800; letter-spacing: 0.5px; margin-bottom: 4px;">
                    📊 HISTORICAL SAME-ODDS RANKING ({bm_count}-BOOKMAKER INTEGRATED)
                </div>
                <div style="font-size: 19px; font-weight: 800; color: #ffffff; line-height: 1.3;">
                    당일 전경기 과거 배당 통계 종합 순위표 (상위 {total_shown} / 전체 {total_all}경기)
                </div>
                <div style="font-size: 11.5px; color: #cbd5e1; margin-top: 4px;">
                    {bm_count}개 배당 업체 과거 동일배당(±0.03) 출현율 · 표본 신뢰도 보정 순위 (권장 표본 {min_cnt_used}건↑ 우선)
                </div>
            </td>
            <td colspan="1" bgcolor="#0f172a" style="background-color: #0f172a; padding: 16px 14px; text-align: right; vertical-align: middle; white-space: nowrap;">
                <span style="display: inline-block; background-color: #1e293b; border: 1px solid #475569; color: #fbbf24; font-size: 13px; font-weight: 800; padding: 7px 12px; border-radius: 6px;">
                    총 {total_shown}경기
                </span>
            </td>
        </tr>
        <tr>
            <td colspan="2" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 10px 8px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11px; color: {p['sub']}; font-weight: 700;">🎯 신뢰도 검증 기준</div>
                <div style="font-size: 13px; font-weight: 800; color: {p['txt']}; margin-top: 2px;">{bm_count}개사 합산 <span style="color: {p['blue']};">{min_cnt_used}건↑</span> 우선</div>
            </td>
            <td colspan="1" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 10px 8px; text-align: center; border-right: 1px solid {p['bd']}; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11px; color: {p['sub']}; font-weight: 700;">📈 최다 패턴 평균 출현율</div>
                <div style="font-size: 13px; font-weight: 800; color: {p['gold']}; margin-top: 2px;">평균 {avg_best_prob}%</div>
            </td>
            <td colspan="2" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 10px 8px; text-align: center; border-bottom: 1px solid {p['bd']};">
                <div style="font-size: 11px; color: {p['sub']}; font-weight: 700;">📊 상위 패턴 분포</div>
                <div style="font-size: 13px; font-weight: 800; color: {p['txt']}; margin-top: 2px;">승무패 {wdl_cnt}건 · 언오버 {ou_cnt}건</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['th_fg']}; text-align: center;">순위</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 5px; font-size: 12px; color: {p['th_fg']}; text-align: center;">리그 / 일자</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 8px; font-size: 12px; color: {p['th_fg']}; text-align: center;">매치업 (홈 vs 원정)</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">📊 1순위 과거 통계 패턴</th>
            <th bgcolor="{p['th_bg']}" style="padding: 8px 6px; font-size: 12px; color: {p['th_fg']}; text-align: center;">🥈 2순위 / 세부비율</th>
        </tr>
        {rows_html}
        <tr>
            <td colspan="5" bgcolor="{p['kpi_bg']}" style="background-color: {p['kpi_bg']}; padding: 10px 15px; text-align: left; font-size: 11px; color: {p['sub']}; border-top: 1px solid {p['bd']}; line-height: 1.6;">
                <b style="color: {p['txt']};">※ 순위 산출 기준:</b> 당일 등록된 전경기를 대상으로 {bm_count}개사의 과거 동일배당 구간을 전수 대조해, <b style="color: {p['txt']};">최소 {min_cnt_used}건 이상 충족 여부 + 표본 신뢰도 보정 점수</b> 순으로 정렬했습니다. (1전 1승 등 극소표본 왜곡 방지)
            </td>
        </tr>
        {disc_tr}
    </table>
    """
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================

def render_tab6_top20(spreadsheet_id, bookmakers, overseas_bookmakers, tol):
    bm_cnt = len(bookmakers)
    st.subheader(f"📊 당일 전경기 과거 배당 통계 종합 순위표 ({bm_cnt}개사 통합)")
    st.caption(
        f"라운드스캔에 등록된 전경기를 대상으로 {bm_cnt}개 배당 업체의 과거 동일배당(±{tol:.2f}) 출현율과 표본 신뢰도를 집계해 순위를 매깁니다. "
        "이 순위와 수치는 8번 탭 [올인원 경기 리포트]의 모델 교차 검증 카드와 100% 자동 연동됩니다."
    )

    scanner_sheet_name = "라운드스캔"
    df_scan_raw = load_sheet_data(scanner_sheet_name, spreadsheet_id)

    with st.container(border=True):
        st.markdown("##### ⚙️ 전경기 배당 통계 순위 산출 기준 설정")
        c_set1, c_set2, c_set3, c_set4 = st.columns([1.2, 1.2, 1.2, 1.4])
        with c_set1:
            min_match_cnt = st.number_input(
                f"🎯 {bm_cnt}개사 합산 권장 최소 표본",
                min_value=1,
                max_value=200,
                value=5,
                step=1,
                key="top20_min_match_cnt",
            )
        with c_set2:
            ou_line_val = float(
                st.selectbox(
                    "⚽ 미등록 경기 기본 언오버",
                    OU_OPTIONS,
                    index=OU_OPTIONS.index(2.5),
                    key="top20_ou_line",
                )
            )
        with c_set3:
            theme_choice = st.radio(
                "🎨 리포트 테마",
                ["🌙 프리미엄 다크", "☀️ 클린 라이트"],
                index=0,
                key="top20_theme_mode",
            )
            theme_mode = "dark" if "다크" in theme_choice else "light"
        with c_set4:
            inc_disc = st.checkbox(
                "⚖️ 하단 면책 조항 포함",
                value=True,
                key="top20_inc_disc",
            )
            st.caption("※ 표본 신뢰도 보정 적용 (극소표본 100% 왜곡 방지)")

        run_top20_btn = st.button(
            f"🚀 [라운드스캔 전경기 대상] 과거 배당 통계 종합 순위 산출하기 (권장 {min_match_cnt}건↑ 우선)",
            type="primary",
            use_container_width=True,
            key="btn_run_top20_ranking",
        )

    if df_scan_raw.empty:
        st.warning(f"⚠️ 현재 `{scanner_sheet_name}` 시트에 등록된 경기가 없습니다. 2번 탭에서 이번 라운드 경기를 먼저 등록해 주세요.")
        return

    if run_top20_btn:
        with st.spinner(f"{bm_cnt}개 북메이커 전체 시트를 통합해 전경기 과거 배당 통계 순위를 산출 중입니다..."):
            ranked_all, total_scanned, qual_cnt = compute_round_odds_ranking(
                spreadsheet_id,
                bookmakers,
                overseas_bookmakers,
                tol=tol,
                min_match_cnt=int(min_match_cnt),
                default_ou=ou_line_val,
                df_scan_raw=df_scan_raw,
            )
            st.session_state["top20_results_all"] = ranked_all
            st.session_state["top20_total_scanned"] = total_scanned
            st.session_state["top20_qualified_cnt"] = qual_cnt
            st.session_state["top20_min_cnt_used"] = int(min_match_cnt)
            st.session_state["top20_ou_line_used"] = ou_line_val

    if "top20_results_all" in st.session_state:
        ranked_all = st.session_state["top20_results_all"]
        total_scanned = st.session_state.get("top20_total_scanned", 0)
        qualified_cnt = st.session_state.get("top20_qualified_cnt", 0)
        min_cnt_used = st.session_state.get("top20_min_cnt_used", 5)
        ou_used = st.session_state.get("top20_ou_line_used", 2.5)

        st.markdown("---")
        st.subheader(
            f"📊 당일 전경기 과거 배당 통계 종합 순위표 "
            f"(전체 {len(ranked_all)}경기 · 권장 {min_cnt_used}건↑ 충족 {qualified_cnt}경기)"
        )

        if not ranked_all:
            st.info("💡 산출할 경기 데이터가 없습니다.")
            return

        only_qual = st.checkbox(
            f"✅ 권장 표본({min_cnt_used}건 이상) 충족 경기만 보기 (해제 시 전경기 순위 전체 표시)",
            value=False,
            key="top20_only_qual",
        )
        disp_list = [x for x in ranked_all if x["qualified"]] if only_qual else ranked_all

        table_rows = []
        for item in disp_list:
            rk = item["rank"]
            bh, bd, ba = item["batman_odds"]
            oh, od, oa = item["overseas_avg"]
            item_ou = item.get("ou_line", ou_used)
            q_tag = "" if item["qualified"] else " [소표본]"
            table_rows.append({
                "순위": f"🏆 {rk}위" if rk <= 3 else f"{rk}위",
                "리그/날짜": f"{item['league']} ({item['date']})",
                "매치업 (홈 vs 원정)": f"{item['home']} vs {item['away']}",
                "📊 1순위 과거 패턴": f"{item['best_label']}{q_tag}",
                "출현율 (적중/표본)": f"{item['best_prob']}% ({item['best_hits']}/{item['best_total']}건)",
                "신뢰도 점수": f"{item['best_adj']}점",
                "🥈 2순위 패턴": item["second_str"],
                f"{bm_cnt}개사 승/무/패": f"승 {item['win_prob']}% / 무 {item['draw_prob']}% / 패 {item['lose_prob']}% ({item['tot_wdl_cnt']}건)",
                f"{bm_cnt}개사 언오버": f"[{item_ou}] 오버 {item['over_prob']}% / 언더 {item['under_prob']}% ({item['tot_ou_cnt']}건)",
                "배트맨 / 해외평균": f"{bh}/{bd}/{ba} | {oh}/{od}/{oa}",
            })

        st.dataframe(
            pd.DataFrame(table_rows),
            use_container_width=True,
            height=min(780, 38 * (len(table_rows) + 1)),
            hide_index=True,
        )

        with st.expander("📊 / 📋 [네이버 블로그/카페 전용] 당일 전경기 과거 배당 통계 순위표 복사 (추천 ⭐)", expanded=True):
            c_ig1, c_ig2 = st.columns(2)
            with c_ig1:
                limit_opt = st.radio(
                    "인포그래픽 표시 범위",
                    ["전경기 전체 표시", "TOP 20 (1~20위)", "TOP 10 (1~10위)", "TOP 5 (1~5위)"],
                    horizontal=True,
                    key="top20_ig_limit_radio",
                )
            with c_ig2:
                odds_opt = st.radio(
                    "배당 표시 여부",
                    ["배당 숨기기 (깔끔 버전 ⭐)", "배트맨·해외평균 함께 표시"],
                    horizontal=True,
                    key="top20_ig_odds_radio",
                )

            if "TOP 5" in limit_opt:
                ig_target_list = disp_list[:5]
            elif "TOP 10" in limit_opt:
                ig_target_list = disp_list[:10]
            elif "TOP 20" in limit_opt:
                ig_target_list = disp_list[:20]
            else:
                ig_target_list = disp_list

            show_odds_flag = "함께 표시" in odds_opt
            top20_ig_html = generate_naver_top20_ranking_infographic(
                ig_target_list,
                min_cnt_used=min_cnt_used,
                ou_line=ou_used,
                show_odds=show_odds_flag,
                theme_mode=theme_mode,
                include_disclaimer=inc_disc,
                bm_count=bm_cnt,
                total_scanned=len(ranked_all),
            )
            ig_height = min(1450, max(460, 330 + 62 * len(ig_target_list)))
            render_clipboard_component(
                top20_ig_html,
                f"top20_clip_ranking_v2_{theme_mode}_{len(ig_target_list)}_{int(show_odds_flag)}_{int(inc_disc)}",
                height=ig_height,
                include_disclaimer=inc_disc,
                theme_mode=theme_mode,
            )

        st.markdown("---")
        st.markdown("#### 📋 경기별 과거 배당 통계 상세 & 3번 탭(도표 생성) 원클릭 연동")

        for item in disp_list:
            rank_idx = item["rank"]
            item_ou = item.get("ou_line", ou_used)
            item_hcs = item.get("hc_lines", [-1.0])
            with st.container(border=True):
                c1, c2, c3 = st.columns([2.2, 3.3, 1.8])
                with c1:
                    rank_badge = "🥇 1위" if rank_idx == 1 else ("🥈 2위" if rank_idx == 2 else ("🥉 3위" if rank_idx == 3 else f"#{rank_idx}위"))
                    st.markdown(f"### {rank_badge} {item['home']} vs {item['away']}")
                    st.caption(f"🏆 {item['league']} | 📅 {item['date']} | 분석 업체: {item['active_bm_cnt']}개사 | 전체 {item['total_ranked']}경기 중 {rank_idx}위")
                    st.caption(f"🎯 기준점: 핸디캡 `{format_hc_lines(item_hcs)}` / 언오버 `{item_ou}`")
                    st.markdown(
                        f"📊 **최다 출현 패턴:** `{item['best_label']}` "
                        f"(**{item['best_prob']}%** · {item['best_hits']}/{item['best_total']}건 · 신뢰도 {item['best_adj']}점)"
                    )
                with c2:
                    bh, bd, ba = item["batman_odds"]
                    oh, od, oa = item["overseas_avg"]
                    st.markdown(
                        f"**🏢 배트맨:** `{bh}` / `{bd}` / `{ba}` &nbsp;|&nbsp; "
                        f"**🌐 해외평균:** `{oh}` / `{od}` / `{oa}`"
                    )
                    st.markdown(
                        f"📊 **{bm_cnt}개사 승무패 ({item['tot_wdl_cnt']}건):** "
                        f"홈승 **{item['win_prob']}%** ({item['tot_hw']}회) / "
                        f"무 **{item['draw_prob']}%** ({item['tot_dr']}회) / "
                        f"원정 **{item['lose_prob']}%** ({item['tot_aw']}회)"
                    )
                    st.markdown(
                        f"⚽ **{bm_cnt}개사 {item_ou} 언오버 ({item['tot_ou_cnt']}건):** "
                        f"오버 **{item['over_prob']}%** ({item['tot_ov']}회) / "
                        f"언더 **{item['under_prob']}%** ({item['tot_un']}회) &nbsp;|&nbsp; "
                        f"🥈 **2순위:** `{item['second_str']}`"
                    )
                with c3:
                    st.markdown("<br>", unsafe_allow_html=True)
                    if st.button(
                        "👉 3번 탭 도표/상세 분석 전송",
                        key=f"btn_top20_send_{rank_idx}",
                        type="primary",
                        use_container_width=True,
                    ):
                        st.session_state.selected_scan_match = item
                        st.session_state.t2_target_league = item["league"]
                        st.session_state.t2_home_team = item["home"]
                        st.session_state.t2_away_team = item["away"]
                        for bm in bookmakers:
                            h_val, d_val, a_val = item["all_odds"].get(bm, (0.0, 0.0, 0.0))
                            st.session_state[f"t2_{bm}_h"] = float(h_val)
                            st.session_state[f"t2_{bm}_d"] = float(d_val)
                            st.session_state[f"t2_{bm}_a"] = float(a_val)
                        st.session_state["t3_sel_hc_lines"] = item_hcs
                        st.session_state["t3_sel_ou_line"] = item_ou
                        st.session_state.sel_h2h_home = item["home"]
                        st.session_state.sel_h2h_away = item["away"]
                        st.success(f"🎯 [{item['home']} vs {item['away']}] 배당 및 기준점이 3번 탭으로 전송되었습니다!")
                        st.rerun()
# ==================== PART 2 끝 ====================
