# ==================== PART 1 시작 ====================
import re
from collections import Counter
import streamlit as st
import pandas as pd

from infographics import (
    generate_naver_match_infographic,
    render_clipboard_component,
)
from tabs.tab2_scanner import format_hc_label
from tabs.tab5_h2h import (
    _compute_h2h_pair_bundle,
    _generate_batch_h2h_html,
    _generate_first_leg_card_html,
)


def _get_palette(theme_mode="dark", naver_blog=False):
    """다크 / 라이트 / 네이버 블로그 전용(저품질 방지 클린 화이트) 팔레트"""
    if naver_blog:
        return {
            "is_dark": False,
            "hdr_bg": "#f3f4f6", "hdr_fg": "#111827", "hdr_sub": "#4b5563", "hdr_tag": "#b45309",
            "wrap_bg": "#ffffff", "wrap_bd": "#d1d5db", "exec_bd": "#1d4ed8",
            "sec_bg": "#f3f4f6", "sec_fg": "#111827",
            "th_bg": "#f3f4f6", "th_fg": "#111827",
            "row1": "#ffffff", "row2": "#f9fafb",
            "bd": "#e5e7eb", "bd_str": "#d1d5db",
            "txt": "#111827", "body": "#374151", "sub": "#6b7280",
            "blue": "#1d4ed8", "red": "#dc2626", "green": "#047857", "gold": "#b45309",
        }
    is_dark = (theme_mode == "dark")
    return {
        "is_dark": is_dark,
        "hdr_bg": "#0f172a", "hdr_fg": "#ffffff", "hdr_sub": "#cbd5e1", "hdr_tag": "#fbbf24",
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "exec_bd": "#38bdf8" if is_dark else "#1e293b",
        "sec_bg": "#1e293b" if is_dark else "#e2e8f0",
        "sec_fg": "#38bdf8" if is_dark else "#1e293b",
        "th_bg": "#0f172a" if is_dark else "#f1f5f9",
        "th_fg": "#cbd5e1" if is_dark else "#334155",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_str": "#475569" if is_dark else "#cbd5e1",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#475569",
        "blue": "#38bdf8" if is_dark else "#1d4ed8",
        "red": "#fb7185" if is_dark else "#e11d48",
        "green": "#34d399" if is_dark else "#047857",
        "gold": "#fbbf24" if is_dark else "#d97706",
    }


def _tbl_style(p, max_w="820px", accent=False, naver_blog=False):
    bd_w = "1px" if naver_blog else "2px"
    bd_c = p["exec_bd"] if accent else p["wrap_bd"]
    return (
        f"font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif; "
        f"width:100%; max-width:{max_w}; margin:0 auto 12px auto; "
        f"border-collapse:collapse; background-color:{p['wrap_bg']}; border:{bd_w} solid {bd_c};"
    )


def _strip_all_disclaimers(html_str):
    """개별 카드 하단에 붙은 면책 조항 행(<tr>) 제거"""
    return re.sub(
        r'<tr\b[^>]*>(?:(?!<tr\b)[\s\S])*?⚖️\s*이용 안내 및 법적 면책 조항[\s\S]*?</tr>',
        '',
        str(html_str),
        flags=re.IGNORECASE,
    )


def _build_disclaimer_block(theme_mode="dark", max_w="820px", naver_blog=False):
    """올인원 리포트 맨 하단에 1회만 부착되는 면책 조항"""
    if naver_blog:
        bg, bd, tfg, bfg = "#f3f4f6", "#d1d5db", "#111827", "#4b5563"
    elif theme_mode == "dark":
        bg, bd, tfg, bfg = "#0f172a", "#334155", "#fbbf24", "#94a3b8"
    else:
        bg, bd, tfg, bfg = "#f8fafc", "#cbd5e1", "#0f172a", "#475569"
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif; width:100%; max-width:{max_w}; margin:4px auto 0 auto; border-collapse:collapse; background-color:{bg}; border:1px solid {bd};">
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:11px 14px; font-size:11px; color:{bfg}; line-height:1.7; text-align:left;">
                <div style="font-weight:800; color:{tfg}; margin-bottom:4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
• 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>
• 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>
• 제공되는 모든 통계 및 AI 시뮬레이션 지표는 과거 데이터와 해외 배당 흐름을 기반으로 한 순수 참고용 통계 자료이며, 특정 결과의 적중을 확정하거나 보장하지 않습니다.<br>
• 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속되며, 채널 운영자는 일체의 민·형사상 손해배상 책임을 부담하지 않습니다.
            </td>
        </tr>
    </table>
    """


# =========================================================
# ② 동일배당(±0.03) 업체별 역대 결과표
# =========================================================
def _build_same_odds_rows(spreadsheet_id, overseas_bookmakers, bm_odds, ov_odds_dict, tol=0.03):
    from tabs.tab8_scouting import _query_t3_single_bookmaker

    rows = []
    bm_h, bm_d, bm_a = bm_odds
    bm_st = _query_t3_single_bookmaker("배트맨", spreadsheet_id, bm_h, bm_d, bm_a, tol=tol)
    rows.append({
        "bm": "🏢 배트맨",
        "n": bm_st["n"] if bm_st else 0,
        "h_pct": bm_st["h_pct"] if bm_st else 0.0,
        "d_pct": bm_st["d_pct"] if bm_st else 0.0,
        "a_pct": bm_st["a_pct"] if bm_st else 0.0,
        "is_bold": True, "is_accent": False,
    })

    ov_details = []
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
            ov_details.append({
                "bm": obm, "n": st_o["n"],
                "h_pct": st_o["h_pct"], "d_pct": st_o["d_pct"], "a_pct": st_o["a_pct"],
                "is_bold": False, "is_accent": False,
            })

    if ov_n > 0:
        rows.append({
            "bm": f"🌐 해외 {matched_bms}개사 합산", "n": ov_n,
            "h_pct": round((ov_h / ov_n) * 100, 1),
            "d_pct": round((ov_d / ov_n) * 100, 1),
            "a_pct": round((ov_a / ov_n) * 100, 1),
            "is_bold": True, "is_accent": True,
        })
        ov_details.sort(key=lambda x: x["n"], reverse=True)
        rows.extend(ov_details)
    else:
        rows.append({
            "bm": f"🌐 해외 {len(overseas_bookmakers)}개사 합산", "n": 0,
            "h_pct": 0.0, "d_pct": 0.0, "a_pct": 0.0,
            "is_bold": True, "is_accent": True,
        })
    return rows


def _generate_same_odds_table_html(so_rows, tol=0.03, theme_mode="dark", max_w="820px", naver_blog=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    trs = ""
    for i, r in enumerate(so_rows):
        bg = p["sec_bg"] if r["is_accent"] else (p["row1"] if i % 2 == 0 else p["row2"])
        fw = "800" if r["is_bold"] else "600"
        name_c = p["gold"] if r["is_accent"] else p["txt"]
        if r["n"] > 0:
            h_txt, d_txt, a_txt = f"{r['h_pct']:.1f}%", f"{r['d_pct']:.1f}%", f"{r['a_pct']:.1f}%"
        else:
            h_txt = d_txt = a_txt = "-"
        trs += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 8px; font-size:12px; font-weight:{fw}; color:{name_c}; text-align:left; border-bottom:1px solid {p['bd']};">{r['bm']} <span style="font-size:10.5px; color:{p['sub']};">({r['n']}건)</span></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']};">{h_txt}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:700; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd']};">{d_txt}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:700; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd']};">{a_txt}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="4" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">🎯 SAME ODDS HISTORY (±{tol:.2f})</div>
                <div style="font-size:16px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">배트맨 &amp; 해외 북메이커 동일배당 역대 결과</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 8px; font-size:11.5px; color:{p['th_fg']}; text-align:left; border-bottom:1px solid {p['bd_str']};">업체 (표본)</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 4px; font-size:11.5px; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd_str']};">홈승</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 4px; font-size:11.5px; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd_str']};">무승부</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 4px; font-size:11.5px; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd_str']};">원정승</th>
        </tr>
        {trs}
    </table>
    """


# =========================================================
# ① 모바일 / 네이버 블로그 전용 1장 핵심 요약 카드
# =========================================================
def _generate_compact_exec_html(prev, sim, theme_mode="dark", max_w="480px", naver_blog=False):
    from tabs.tab8_scouting import GRADE_FORMULA_DESC
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    hm, aw = prev["home"], prev["away"]
    po = prev["poiss"]

    fin_hw, fin_dr, fin_aw = sim["hw_pct"], sim["dr_pct"], sim["aw_pct"]
    dh = round(sim["hw_pct"] - po["hw_pct"], 1)
    da = round(sim["aw_pct"] - po["aw_pct"], 1)
    top_sc = sim["top5_scores"][0]

    bm_h, bm_d, bm_a = prev["bm_h"], prev["bm_d"], prev["bm_a"]
    s_mkt = "H" if (bm_h >= 1.01 and bm_a >= 1.01 and bm_h + 0.15 < bm_a) else ("A" if (bm_h >= 1.01 and bm_a >= 1.01 and bm_a + 0.15 < bm_h) else ("D" if bm_h >= 1.01 else "N"))
    gap_pw = prev["h_avg"] - prev["a_avg"]
    s_pw = "H" if gap_pw >= 5.0 else ("A" if gap_pw <= -5.0 else "D")
    s_sim = "H" if (fin_hw >= 48.0 and fin_hw - fin_aw >= 10.0) else ("A" if (fin_aw >= 48.0 and fin_aw - fin_hw >= 10.0) else "D")
    s_so = prev.get("same_odds_signal", "N")

    sigs = [s for s in (s_mkt, s_pw, s_sim, s_so) if s != "N"]
    if sigs:
        top_dir, top_cnt = Counter(sigs).most_common(1)[0]
        d_nm = f"{hm} 우세" if top_dir == "H" else (f"{aw} 우세" if top_dir == "A" else "접전/무승부")
        if top_cnt >= 3:
            cons_txt, cons_c = f"🟢 지표 일치도 높음 ({len(sigs)}개 중 {top_cnt}개 → {d_nm})", p["green"]
        elif top_cnt == 2 and len(set(sigs)) <= 2:
            cons_txt, cons_c = f"🟡 부분 일치 · 혼조 ({len(sigs)}개 중 {top_cnt}개 → {d_nm})", p["gold"]
        else:
            cons_txt, cons_c = "🔴 지표 충돌 구간 (변동성 높음)", p["red"]
    else:
        cons_txt, cons_c = "⚪ 지표 표본 누적 중", p["sub"]

    bm_str = f"{bm_h:.2f} · {bm_d:.2f} · {bm_a:.2f}" if (bm_h >= 1.01 and bm_a >= 1.01) else "미입력"
    ov_cnt = int(prev.get("ov_cnt", 0))
    ov_avg = prev.get("ov_avg", (0.0, 0.0, 0.0))
    bm_diff = prev.get("bm_diff", (0.0, 0.0, 0.0))
    ov_str = (
        f"<b style='color:{p['blue']};'>{ov_avg[0]:.2f} · {ov_avg[1]:.2f} · {ov_avg[2]:.2f}</b> "
        f"<span style='font-size:11px; color:{p['sub']};'>(편차 {bm_diff[0]:+.2f}/{bm_diff[1]:+.2f}/{bm_diff[2]:+.2f})</span>"
    ) if (ov_cnt > 0 and ov_avg[0] >= 1.01) else "미입력"

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, accent=True, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:14px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800; margin-bottom:3px;">⚡ 1-MINUTE BRIEFING · {prev['league']} · {prev['date']}</div>
                <div style="font-size:18px; font-weight:900; color:{p['hdr_fg']}; line-height:1.3;">
                    <span style="color:{p['blue']};">{hm}</span> <span style="font-size:12.5px; color:{p['sub']};">({prev['h_grade']}·{prev['h_avg']})</span>
                    <span style="font-size:13px; color:{p['gold']};"> VS </span>
                    <span style="color:{p['red']};">{aw}</span> <span style="font-size:12.5px; color:{p['sub']};">({prev['a_grade']}·{prev['a_avg']})</span>
                </div>
                <div style="font-size:12px; font-weight:800; color:{cons_c}; margin-top:6px;">{cons_txt}</div>
            </td>
        </tr>
        <tr>
            <td width="33%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 4px; text-align:center; border-right:1px solid {p['bd']}; border-bottom:1px solid {p['bd']};">
                <div style="font-size:11px; color:{p['sub']}; font-weight:700;">🏠 {hm} 승</div>
                <div style="font-size:20px; font-weight:900; color:{p['blue']}; margin-top:2px;">{fin_hw}%</div>
                <div style="font-size:10px; color:{p['sub']};">부상 {dh:+.1f}%p</div>
            </td>
            <td width="34%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 4px; text-align:center; border-right:1px solid {p['bd']}; border-bottom:1px solid {p['bd']};">
                <div style="font-size:11px; color:{p['sub']}; font-weight:700;">⚖️ 무승부</div>
                <div style="font-size:20px; font-weight:900; color:{p['gold']}; margin-top:2px;">{fin_dr}%</div>
                <div style="font-size:10px; color:{p['sub']};">최다 {top_sc[0]} ({top_sc[1]}%)</div>
            </td>
            <td width="33%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 4px; text-align:center; border-bottom:1px solid {p['bd']};">
                <div style="font-size:11px; color:{p['sub']}; font-weight:700;">🚗 {aw} 승</div>
                <div style="font-size:20px; font-weight:900; color:{p['red']}; margin-top:2px;">{fin_aw}%</div>
                <div style="font-size:10px; color:{p['sub']};">부상 {da:+.1f}%p</div>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.8; text-align:left; border-bottom:1px solid {p['bd']};">
                <b style="color:{p['txt']};">🏢 배트맨 배당:</b> <b>{bm_str}</b><br>
                <b style="color:{p['txt']};">🌐 해외 {ov_cnt if ov_cnt else prev.get('ov_total_bms', 10)}사 평균:</b> {ov_str}<br>
                <b style="color:{p['txt']};">⚽ 득점·핸디(시뮬):</b> {prev['ou_line']} 오버 <b>{sim['ov_pct']}%</b> · 핸디({format_hc_label(prev['hc_line'])}) 홈 <b>{sim['hc_w_pct']}%</b><br>
                <b style="color:{p['txt']};">🏥 결장 영향:</b> 홈 {sim['h_inj']['count']}명(-{sim['h_inj']['atk_drop_pct']}%) · 원정 {sim['a_inj']['count']}명(-{sim['a_inj']['atk_drop_pct']}%)
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:8px 14px; font-size:11px; color:{p['sub']}; text-align:left;">
                📐 <b>등급 기준:</b> {GRADE_FORMULA_DESC}
            </td>
        </tr>
    </table>
    """


# =========================================================
# ③~⑦ 모바일 / 네이버 블로그 전용 컴팩트 카드들
# =========================================================
def _generate_compact_preview_html(prev, theme_mode="dark", max_w="480px", naver_blog=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    hs, as_ = prev["h_split"], prev["a_split"]
    stats = [
        ("홈 승률 vs 원정 승률", f"{hs['win_pct']}%", f"{as_['win_pct']}%", hs["win_pct"] > as_["win_pct"], as_["win_pct"] > hs["win_pct"]),
        ("경기당 승점 (PPG)", f"{hs['ppg']}점", f"{as_['ppg']}점", hs["ppg"] > as_["ppg"], as_["ppg"] > hs["ppg"]),
        ("평균 득점", f"{hs['gf']}골", f"{as_['gf']}골", hs["gf"] > as_["gf"], as_["gf"] > hs["gf"]),
        ("평균 실점 (낮을수록↑)", f"{hs['ga']}실", f"{as_['ga']}실", hs["ga"] < as_["ga"], as_["ga"] < hs["ga"]),
        ("기대득점 (xG)", f"{hs['xg']}", f"{as_['xg']}", hs["xg"] > as_["xg"], as_["xg"] > hs["xg"]),
        ("ATK · 공격력", f"{prev['h_radar'][0]}점", f"{prev['a_radar'][0]}점", prev["h_radar"][0] > prev["a_radar"][0], prev["a_radar"][0] > prev["h_radar"][0]),
        ("DEF · 수비력", f"{prev['h_radar'][1]}점", f"{prev['a_radar'][1]}점", prev["h_radar"][1] > prev["a_radar"][1], prev["a_radar"][1] > prev["h_radar"][1]),
        ("CTL · 주도권", f"{prev['h_radar'][2]}점", f"{prev['a_radar'][2]}점", prev["h_radar"][2] > prev["a_radar"][2], prev["a_radar"][2] > prev["h_radar"][2]),
    ]
    trs = ""
    for i, (lbl, hv, av, h_win, a_win) in enumerate(stats):
        bg = p["row1"] if i % 2 == 0 else p["row2"]
        trs += f"""
        <tr>
            <td width="28%" bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:12.5px; font-weight:800; color:{p['blue'] if h_win else p['body']}; text-align:right; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{hv}</td>
            <td width="44%" bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:11.5px; font-weight:700; color:{p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">{lbl}</td>
            <td width="28%" bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:12.5px; font-weight:800; color:{p['red'] if a_win else p['body']}; text-align:left; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{av}</td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">⚔️ 1:1 MATCHUP PREVIEW</div>
                <div style="font-size:16px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">{prev['home']}(홈) vs {prev['away']}(원정) 전력·전술 비교</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:12px; color:{p['blue']}; text-align:right;">🔵 {prev['home']}</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">핵심 비교</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:12px; color:{p['red']}; text-align:left;">🔴 {prev['away']}</th>
        </tr>
        {trs}
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:10px 14px; font-size:12px; color:{p['body']}; line-height:1.8; text-align:left;">
                <b style="color:{p['txt']};">♟️ 전술·템포:</b> {prev['tactics_matchup']}<br>
                <b style="color:{p['txt']};">⏱️ 전반전(HT):</b> {prev['ht_note']}<br>
                <b style="color:{p['txt']};">⚠️ 체크 변수:</b> {prev['risk_warning']}
            </td>
        </tr>
    </table>
    """


def _generate_compact_sim_html(prev, sim, theme_mode="dark", max_w="480px", naver_blog=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    top3 = " · ".join([f"<b style='color:{p['txt']};'>{sc}</b> ({pr}%)" for sc, pr in sim["top5_scores"][:3]])
    combo = " · ".join([f"<b>{lbl}</b> ({pr}%)" for lbl, pr in sim.get("combo_top3", [])[:2]])
    h_names = ", ".join([f"{pl['선수명']}({pl['포지션']})" for pl in sim["h_inj"]["players"][:4]]) or "결장자 없음"
    a_names = ", ".join([f"{pl['선수명']}({pl['포지션']})" for pl in sim["a_inj"]["players"][:4]]) or "결장자 없음"
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">🎮 MONTE CARLO SIMULATION ({sim['n_sims']:,}회 · 부상 반영)</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">기대득점 보정: 홈 {sim['base_lam_h']}→{sim['adj_lam_h']} | 원정 {sim['base_lam_a']}→{sim['adj_lam_a']}</div>
            </td>
        </tr>
        <tr>
            <td bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.85; text-align:left; border-bottom:1px solid {p['bd']};">
                <b style="color:{p['gold']};">🎲 최다 스코어 TOP 3:</b> {top3}<br>
                <b style="color:{p['green']};">🎯 복합 시나리오:</b> {combo}<br>
                <b style="color:{p['txt']};">🔥 개별 득점 확률:</b> 홈 1골↑ <b>{sim.get('h_1g_pct', 0)}%</b> · 원정 1골↑ <b>{sim.get('a_1g_pct', 0)}%</b> · BTTS <b>{sim['btts_pct']}%</b>
            </td>
        </tr>
        <tr>
            <td bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:10px 14px; font-size:12px; color:{p['body']}; line-height:1.75; text-align:left;">
                <b style="color:{p['blue']};">🏠 {prev['home']} 결장 {sim['h_inj']['count']}명 (-{sim['h_inj']['atk_drop_pct']}%):</b> {h_names}<br>
                <b style="color:{p['red']};">🚗 {prev['away']} 결장 {sim['a_inj']['count']}명 (-{sim['a_inj']['atk_drop_pct']}%):</b> {a_names}
            </td>
        </tr>
    </table>
    """


def _generate_compact_odds_band_html(h_st, a_st, scope_label, theme_mode="dark", max_w="480px", naver_blog=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)

    def _blk(st_o, title, col):
        if not st_o["valid_range"] or st_o["n"] == 0:
            return f"<div style='font-weight:800; color:{col};'>{title} {st_o['team']}</div><div style='font-size:12px; color:{p['sub']};'>해당 배당대 과거 기록 없음</div>"
        rng = f"{st_o['min_odd']:.2f}~{st_o['max_odd']:.2f}"
        roi_c = p["green"] if st_o["roi_pct"] >= 0 else p["red"]
        return (
            f"<div style='font-size:13px; font-weight:900; color:{col}; margin-bottom:2px;'>{title} {st_o['team']} "
            f"<span style='font-size:11px; color:{p['gold']};'>[{rng} · {st_o['venue_mode']} {st_o['n']}전]</span></div>"
            f"<div style='font-size:12px; color:{p['body']}; line-height:1.75;'>"
            f"• 전적: <b>{st_o['w']}승 {st_o['d']}무 {st_o['l']}패 ({st_o['win_pct']}%)</b> · ROI <b style='color:{roi_c};'>{st_o['roi_pct']:+.1f}%</b><br>"
            f"• 핸디({format_hc_label(st_o['hc_line'])}) 적중 <b>{st_o['hc_w_pct']}%</b> · {st_o['ou_line']}오버 <b>{st_o['ov_pct']}%</b>"
            f"</div>"
        )

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">📊 TEAM-SPECIFIC ODDS BAND ({scope_label})</div>
                <div style="font-size:16px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">오늘 설정 배당대 맞춤 전적</div>
            </td>
        </tr>
        <tr><td bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 14px; text-align:left; border-bottom:1px solid {p['bd']};">{_blk(h_st, '🏠 홈', p['blue'])}</td></tr>
        <tr><td bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:11px 14px; text-align:left;">{_blk(a_st, '🚗 원정', p['red'])}</td></tr>
    </table>
    """


def _generate_compact_h2h_html(bundle, theme_mode="dark", max_w="480px", naver_blog=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    if not bundle:
        return ""
    fl = bundle["first_leg"]["summary"]
    trs = ""
    for i, (lbl, (vh, va)) in enumerate(bundle["gauge_stats"].items()):
        bg = p["row1"] if i % 2 == 0 else p["row2"]
        trs += f"""
        <tr>
            <td width="30%" bgcolor="{bg}" style="background-color:{bg}; padding:7px; font-size:12.5px; font-weight:800; color:{p['blue'] if vh > va else p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">{'🔥 ' if vh > va else ''}{vh}</td>
            <td width="40%" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:7px; font-size:11.5px; font-weight:700; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']};">{lbl}</td>
            <td width="30%" bgcolor="{bg}" style="background-color:{bg}; padding:7px; font-size:12.5px; font-weight:800; color:{p['red'] if va > vh else p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">{'🔥 ' if va > vh else ''}{va}</td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">🔄 HEAD-TO-HEAD &amp; 1ST LEG</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">{bundle['home']} vs {bundle['away']} 맞대결 기록</div>
                <div style="font-size:11.5px; color:{p['hdr_sub']}; margin-top:3px;">전체: {bundle['flat']['전체전적']} · 1차전: {fl}</div>
            </td>
        </tr>
        {trs}
    </table>
    """


def _generate_compact_scout_html(h_rpt, a_rpt, theme_mode="dark", max_w="480px", naver_blog=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    rows = ""
    for side, col, r, bg in [("🏠 홈", p["blue"], h_rpt, p["row1"]), ("🚗 원정", p["red"], a_rpt, p["row2"])]:
        if not r:
            continue
        r5 = "".join(r["recent5_list"])
        rows += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:11px 14px; font-size:12px; color:{p['body']}; line-height:1.8; text-align:left; border-bottom:1px solid {p['bd']};">
                <div style="font-weight:900; color:{col}; font-size:13px; margin-bottom:2px;">{side} {r['team']} ({r['grade']} · {r['radar_avg']}점 · {r['w']}승{r['d']}무{r['l']}패)</div>
                • 소속 리그 순위: 득점 <b>{r['rank_gf']}</b> · 최소실점 <b>{r['rank_ga']}</b><br>
                • 최근 5전: <b>{r5}</b> · {r['sel_ou']}오버 <b>{r['sel_ov_pct']}%</b> · 승 ROI <b>{r['roi_pct']:+.1f}%</b> · xGD <b>{r['xgd']:+.2f}</b>
            </td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">📋 TEAM SCOUTING SUMMARY</div>
                <div style="font-size:16px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">양 팀 시즌 스카우팅 핵심 요약</div>
            </td>
        </tr>
        {rows}
    </table>
    """
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================

def _assemble_all_in_one_html(
    bundle,
    sel_parts,
    platform_mode,
    layout_mode,
    theme_mode,
    inc_disc,
    ob_cfg,
    df_stats,
    df_filtered,
    bm_lookup,
):
    """체크된 파트 + 플랫폼(네이버 카페/네이버 블로그/구글 블로그) + 화면폭(모바일/PC)에 맞춰 HTML 조립"""
    from tabs.tab8_scouting import (
        SAME_ODDS_TOL,
        _compute_team_custom_odds_band_stats,
        generate_naver_executive_summary_card,
        generate_naver_matchup_preview_infographic,
        generate_naver_simulation_infographic,
        generate_naver_matchup_odds_band_infographic,
        generate_naver_scouting_infographic,
        _generate_match_grouped_scouting_summary_html,
    )

    is_naver_blog = platform_mode.startswith("📝")
    is_naver_cafe = platform_mode.startswith("☕")
    is_mobile = layout_mode.startswith("📱")

    eff_theme = "light" if is_naver_blog else theme_mode
    max_w = "480px" if is_mobile else "820px"
    use_compact = is_mobile or is_naver_blog
    cafe_mode_flag = is_naver_cafe or is_naver_blog

    prev = bundle["prev"]
    sim = bundle["sim"]
    so_rows = bundle["so_rows"]
    h2h_bundle = bundle["h2h_bundle"]
    h_rpt = bundle["h_rpt"]
    a_rpt = bundle["a_rpt"]
    fx = bundle["fx"]
    sn_lbl = bundle["season"]

    blocks = []

    # ① 1장 핵심 요약 & 컨센서스
    if sel_parts["exec"]:
        if use_compact:
            blocks.append(_generate_compact_exec_html(prev, sim, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            blocks.append(generate_naver_executive_summary_card(prev, sim, theme_mode=eff_theme, include_disclaimer=False))

    # ② 동일배당(±0.03) 업체별 표
    if sel_parts["sameodds"]:
        blocks.append(_generate_same_odds_table_html(so_rows, tol=SAME_ODDS_TOL, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))

    # ③ 1:1 매치 프리뷰
    if sel_parts["preview"]:
        if use_compact:
            blocks.append(_generate_compact_preview_html(prev, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            p_html = generate_naver_matchup_preview_infographic(prev, theme_mode=eff_theme, cafe_mode=cafe_mode_flag, include_disclaimer=False)
            blocks.append(_strip_all_disclaimers(p_html))

    # ④ 부상자 반영 10,000회 시뮬레이션
    if sel_parts["sim"]:
        if use_compact:
            blocks.append(_generate_compact_sim_html(prev, sim, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            s_html = generate_naver_simulation_infographic(prev, sim, theme_mode=eff_theme, include_disclaimer=False)
            blocks.append(_strip_all_disclaimers(s_html))

    # ⑤ 오늘 설정 배당대 맞춤 전적
    if sel_parts["oddsband"]:
        df_src = df_stats if ob_cfg["use_all_history"] else df_filtered
        tol = ob_cfg["tol"]
        bm_h, bm_a = prev["bm_h"], prev["bm_a"]
        h_lo = max(1.01, bm_h - tol) if bm_h >= 1.01 else 0.0
        h_hi = (bm_h + tol) if bm_h >= 1.01 else 0.0
        a_lo = max(1.01, bm_a - tol) if bm_a >= 1.01 else 0.0
        a_hi = (bm_a + tol) if bm_a >= 1.01 else 0.0

        h_ob = _compute_team_custom_odds_band_stats(
            df_src, prev["home"], bm_lookup, h_lo, h_hi,
            venue_mode=ob_cfg["h_venue"], hc_line=prev["hc_line"], ou_line=prev["ou_line"],
            base_odd=(bm_h if bm_h >= 1.01 else None),
        )
        a_ob = _compute_team_custom_odds_band_stats(
            df_src, prev["away"], bm_lookup, a_lo, a_hi,
            venue_mode=ob_cfg["a_venue"], hc_line=-prev["hc_line"], ou_line=prev["ou_line"],
            base_odd=(bm_a if bm_a >= 1.01 else None),
        )
        if use_compact:
            blocks.append(_generate_compact_odds_band_html(h_ob, a_ob, ob_cfg["scope_label"], theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            ob_html = generate_naver_matchup_odds_band_infographic(h_ob, a_ob, ob_cfg["scope_label"], theme_mode=eff_theme, include_disclaimer=False)
            blocks.append(_strip_all_disclaimers(ob_html))

    # ⑥ 역대 맞대결(H2H) & 올 시즌 1차전
    if sel_parts["h2h"] and h2h_bundle:
        if use_compact:
            blocks.append(_generate_compact_h2h_html(h2h_bundle, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            pair_sum = _generate_batch_h2h_html(
                [h2h_bundle["flat"]],
                custom_title=f"[{prev['league']}] {prev['home']} vs {prev['away']} 역대 맞대결(H2H) 핵심 요약",
                theme_mode=eff_theme, include_disclaimer=False,
            )
            ind_h2h = generate_naver_match_infographic(
                h2h_bundle["home"], h2h_bundle["away"], h2h_bundle["gauge_stats"], h2h_bundle["df_goals"],
                h2h_all_str=h2h_bundle["h2h_all_text"], h2h_exact_str=h2h_bundle["h2h_exact_text"],
                theme_mode=eff_theme, include_disclaimer=False,
            )
            blocks.append(_strip_all_disclaimers(pair_sum))
            blocks.append(_strip_all_disclaimers(ind_h2h))
            if h2h_bundle["first_leg"]["matches"]:
                fl_html = _generate_first_leg_card_html(
                    h2h_bundle["home"], h2h_bundle["away"], h2h_bundle["first_leg"],
                    theme_mode=eff_theme, include_disclaimer=False,
                )
                blocks.append(_strip_all_disclaimers(fl_html))

    # ⑦ 홈/원정 팀 상세 스카우팅
    if sel_parts["scout"] and (h_rpt or a_rpt):
        if use_compact:
            blocks.append(_generate_compact_scout_html(h_rpt, a_rpt, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            mp = {
                "league": prev["league"], "date": prev["date"],
                "home": prev["home"], "away": prev["away"],
                "h_rpt": h_rpt, "a_rpt": a_rpt,
            }
            grp_html = _generate_match_grouped_scouting_summary_html(
                [mp], sn_lbl, theme_mode=eff_theme,
                custom_title=f"[{prev['league']}] {prev['home']} vs {prev['away']} 양 팀 핵심 스카우팅 비교",
                include_disclaimer=False,
            )
            blocks.append(_strip_all_disclaimers(grp_html))
            if h_rpt:
                blocks.append(_strip_all_disclaimers(generate_naver_scouting_infographic(h_rpt, theme_mode=eff_theme, cafe_mode=cafe_mode_flag, include_disclaimer=False)))
            if a_rpt:
                blocks.append(_strip_all_disclaimers(generate_naver_scouting_infographic(a_rpt, theme_mode=eff_theme, cafe_mode=cafe_mode_flag, include_disclaimer=False)))

    if not blocks:
        return "", eff_theme

    # 하단 면책 조항 1회만 부착
    if inc_disc:
        blocks.append(_build_disclaimer_block(theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))

    return "\n<br>\n".join(blocks), eff_theme


def render_all_in_one_report(
    spreadsheet_id,
    overseas_bookmakers,
    df_filtered,
    df_stats,
    sel_season,
    sel_league,
    theme_mode,
    inc_disc,
):
    """[8번 탭 신규 메뉴] 라운드스캔 경기 1개 선택 -> 7개 파트 체크박스 통합 올인원 리포트 빌더"""
    from tabs.tab8_scouting import (
        LOGO_FOLDER_ID,
        SAME_ODDS_TOL,
        _load_round_scan_fixtures,
        _build_odds_lookups_cached,
        _load_drive_logo_map,
        _load_injury_sheet_cached,
        _get_team_injury_impact,
        _run_monte_carlo_match_sim,
        _build_matchup_preview_data,
        _generate_matchup_chart_image,
        _compute_single_team_scouting_report,
        _generate_charts_image,
    )

    st.markdown("### 📦 올인원 경기 리포트 (라운드스캔 1경기 → 전체 파트 원클릭 통합)")
    st.caption("여러 탭을 돌아다닐 필요 없이 라운드스캔에서 경기 1개만 고르면 7개 파트가 한 번에 모여 중복 면책조항 없이 복사됩니다.")

    if st.button("📡 '라운드스캔' 시트 경기 목록 불러오기", type="primary", use_container_width=True, key="btn_aio_load_rs"):
        with st.spinner("라운드스캔 시트에서 등록된 경기를 불러오는 중입니다..."):
            fixtures, rs_cols = _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers)
            if not fixtures:
                st.warning(f"⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다. (감지 컬럼: {rs_cols or '없음'})")
                st.session_state.pop("t8_aio_fixtures", None)
            else:
                st.session_state["t8_aio_fixtures"] = fixtures
                st.success(f"✅ 총 {len(fixtures)}경기를 불러왔습니다! 아래에서 경기를 선택하세요.")

    fixtures = st.session_state.get("t8_aio_fixtures", [])
    if not fixtures:
        st.info("💡 위 버튼을 눌러 '라운드스캔' 시트 경기를 먼저 불러와 주세요.")
        return

    match_labels = [
        f"#{i+1} [{fx.get('league') or '-'}] {fx['home']} vs {fx['away']} "
        f"(배트맨 {fx['bm_h']:.2f}/{fx['bm_d']:.2f}/{fx['bm_a']:.2f} · 핸디 {format_hc_label(fx['hc_line'])} · 언오버 {fx['ou_line']})"
        for i, fx in enumerate(fixtures)
    ]
    sel_idx = st.selectbox(
        "⚽ 올인원 리포트를 작성할 경기 선택",
        range(len(match_labels)),
        format_func=lambda i: match_labels[i],
        key="aio_sel_match_idx",
    )
    fx = fixtures[sel_idx]

    # 출력 플랫폼 & 화면 폭 선택
    c_p1, c_p2 = st.columns([1.6, 1.4])
    platform_mode = c_p1.radio(
        "📤 출력 플랫폼 (네이버 버전 로고·차트 자동 제외)",
        [
            "☕ 네이버 카페 전용 (로고·차트 제외 · 다크/라이트)",
            "📝 네이버 블로그 전용 (저품질 방지 클린 화이트 표)",
            "🌐 구글 블로그 원본 (로고 + 6각형/포아송 차트 포함)",
        ],
        index=0,
        key="aio_platform_mode",
    )
    layout_mode = c_p2.radio(
        "📐 화면 폭 레이아웃",
        [
            "📱 모바일 최적화형 (480px · 폰 화면 1~4열 압축)",
            "💻 PC 표준형 (820px · 상세 풀버전)",
        ],
        index=0,
        key="aio_layout_mode",
    )

    # 7개 파트 체크박스 + 프리셋 버튼
    st.markdown("##### ☑️ 포함할 분석 파트 선택 (체크한 항목만 하나의 리포트로 합쳐집니다)")
    pr1, pr2, _ = st.columns([1.1, 1.0, 2.0])
    if pr1.button("⚡ 모바일 1분 추천 조합", use_container_width=True, key="btn_aio_preset_fast"):
        st.session_state["aio_chk_exec"] = True
        st.session_state["aio_chk_sameodds"] = True
        st.session_state["aio_chk_preview"] = False
        st.session_state["aio_chk_sim"] = True
        st.session_state["aio_chk_oddsband"] = False
        st.session_state["aio_chk_h2h"] = True
        st.session_state["aio_chk_scout"] = False
        st.rerun()
    if pr2.button("📦 7개 전체 선택", use_container_width=True, key="btn_aio_preset_all"):
        for k in ["exec", "sameodds", "preview", "sim", "oddsband", "h2h", "scout"]:
            st.session_state[f"aio_chk_{k}"] = True
        st.rerun()

    k1, k2, k3, k4 = st.columns(4)
    chk_exec = k1.checkbox("① ⚡ 1장 핵심 요약", value=True, key="aio_chk_exec")
    chk_sameodds = k2.checkbox("② 🎯 동일배당(±0.03) 표", value=True, key="aio_chk_sameodds")
    chk_preview = k3.checkbox("③ ⚔️ 1:1 매치 프리뷰", value=True, key="aio_chk_preview")
    chk_sim = k4.checkbox("④ 🎮 부상자 10,000회 시뮬", value=True, key="aio_chk_sim")

    k5, k6, k7, _ = st.columns(4)
    chk_oddsband = k5.checkbox("⑤ 📊 오늘 배당대 맞춤 전적", value=True, key="aio_chk_oddsband")
    chk_h2h = k6.checkbox("⑥ 🔄 역대 맞대결 & 1차전", value=True, key="aio_chk_h2h")
    chk_scout = k7.checkbox("⑦ 📋 양 팀 상세 스카우팅", value=False, key="aio_chk_scout")

    with st.expander("⚙️ ⑤ 배당대 맞춤 전적 세부 설정 (기본 ±0.05 · 역대 누적)", expanded=False):
        o1, o2, o3 = st.columns(3)
        ob_tol = o1.number_input("배당 허용 오차 (±)", min_value=0.01, max_value=1.00, value=0.05, step=0.01, format="%.2f", key="aio_ob_tol")
        ob_venue = o2.selectbox("장소 기준", ["홈은 홈만 · 원정은 원정만", "전체 (홈+원정 통합)"], index=0, key="aio_ob_venue")
        ob_scope = o3.selectbox("표본 기간", ["역대 전체 누적", "현재 시즌/리그 필터"], index=0, key="aio_ob_scope")

    ob_cfg = {
        "tol": float(ob_tol),
        "h_venue": "홈만" if ob_venue.startswith("홈은") else "전체",
        "a_venue": "원정만" if ob_venue.startswith("홈은") else "전체",
        "use_all_history": ob_scope.startswith("역대"),
        "scope_label": ob_scope,
    }

    if st.button(f"🚀 [{fx['home']} vs {fx['away']}] 올인원 경기 리포트 생성하기", type="primary", use_container_width=True, key="btn_aio_generate"):
        with st.spinner(f"[{fx['home']} vs {fx['away']}] 7개 파트 데이터를 한 번에 수집·분석 중입니다..."):
            bm_lookup, ov_lookup = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
            logo_map = _load_drive_logo_map(LOGO_FOLDER_ID)
            df_inj = _load_injury_sheet_cached()

            lg_lbl = fx.get("league") or sel_league
            dt_lbl = fx.get("date") or "-"
            bm_h, bm_d, bm_a = float(fx.get("bm_h", 0.0)), float(fx.get("bm_d", 0.0)), float(fx.get("bm_a", 0.0))
            ov_dict = fx.get("ov_odds_dict", {})
            hc_l, ou_l = float(fx.get("hc_line", -1.0)), float(fx.get("ou_line", 2.5))

            prev_data = _build_matchup_preview_data(
                df_filtered, df_stats, fx["home"], fx["away"],
                bm_lookup, spreadsheet_id, overseas_bookmakers, logo_map,
                ou_line=ou_l, hc_line=hc_l, bm_h=bm_h, bm_d=bm_d, bm_a=bm_a,
                ov_odds_dict=ov_dict, league_label=lg_lbl, date_label=dt_lbl,
                use_transparent_logo=True,
            )
            p_uri, _ = _generate_matchup_chart_image(prev_data, theme_mode=theme_mode)
            prev_data["chart_uri"] = p_uri

            h_inj = _get_team_injury_impact(df_inj, fx["home"], sel_season)
            a_inj = _get_team_injury_impact(df_inj, fx["away"], sel_season)
            sim_data = _run_monte_carlo_match_sim(
                prev_data["poiss"]["lam_h"], prev_data["poiss"]["lam_a"],
                h_inj, a_inj, ou_line=ou_l, hc_line=hc_l,
            )

            so_rows = _build_same_odds_rows(
                spreadsheet_id, overseas_bookmakers,
                (prev_data["bm_h"], prev_data["bm_d"], prev_data["bm_a"]),
                ov_dict, tol=SAME_ODDS_TOL,
            )

            latest_sn = sel_season
            if latest_sn == "전체" and "시즌" in df_stats.columns:
                sns = sorted(df_stats["시즌"].dropna().astype(str).str.strip().unique().tolist(), reverse=True)
                if sns:
                    latest_sn = sns[0]
            h2h_bundle = _compute_h2h_pair_bundle(df_stats, fx["home"], fx["away"], target_season=latest_sn, target_league=lg_lbl)
            if h2h_bundle:
                h2h_bundle["flat"]["리그"] = lg_lbl

            h_rpt = _compute_single_team_scouting_report(
                df_filtered, df_stats, fx["home"], sel_season, lg_lbl,
                bm_lookup, ov_lookup, logo_map, [-1.0, 1.0], ou_l,
                compare_team=fx["away"], use_transparent_logo=True, ov_total_bms=len(overseas_bookmakers),
            )
            if h_rpt:
                h_uri, _ = _generate_charts_image(h_rpt, theme_mode=theme_mode)
                h_rpt["chart_uri"] = h_uri

            a_rpt = _compute_single_team_scouting_report(
                df_filtered, df_stats, fx["away"], sel_season, lg_lbl,
                bm_lookup, ov_lookup, logo_map, [-1.0, 1.0], ou_l,
                compare_team=fx["home"], use_transparent_logo=True, ov_total_bms=len(overseas_bookmakers),
            )
            if a_rpt:
                a_uri, _ = _generate_charts_image(a_rpt, theme_mode=theme_mode)
                a_rpt["chart_uri"] = a_uri

            st.session_state["t8_aio_bundle"] = {
                "fx": fx, "season": sel_season, "prev": prev_data, "sim": sim_data,
                "so_rows": so_rows, "h2h_bundle": h2h_bundle, "h_rpt": h_rpt, "a_rpt": a_rpt,
            }

    bundle = st.session_state.get("t8_aio_bundle")
    if bundle and bundle["fx"]["home"] == fx["home"] and bundle["fx"]["away"] == fx["away"]:
        sel_parts = {
            "exec": chk_exec, "sameodds": chk_sameodds, "preview": chk_preview,
            "sim": chk_sim, "oddsband": chk_oddsband, "h2h": chk_h2h, "scout": chk_scout,
        }
        cnt_sel = sum(1 for v in sel_parts.values() if v)
        if cnt_sel == 0:
            st.warning("⚠️ 포함할 분석 파트를 1개 이상 체크해 주세요.")
            return

        bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
        final_html, eff_theme = _assemble_all_in_one_html(
            bundle, sel_parts, platform_mode, layout_mode, theme_mode, inc_disc,
            ob_cfg, df_stats, df_filtered, bm_lookup,
        )

        st.success(
            f"✅ **{fx['home']} vs {fx['away']}** 올인원 리포트 준비 완료! "
            f"({cnt_sel}개 파트 통합 · {platform_mode.split('(')[0].strip()} · {layout_mode.split('(')[0].strip()} · 면책조항 중복 0건)"
        )
        est_h = min(2800, 480 + cnt_sel * 340)
        render_clipboard_component(
            final_html,
            f"t8_aio_clip_{fx['home']}_{fx['away']}_{cnt_sel}_{eff_theme}_{layout_mode[:2]}_{platform_mode[:2]}_{int(inc_disc)}",
            height=est_h,
            include_disclaimer=inc_disc,
            theme_mode=eff_theme,
        )
# ==================== PART 2 끝 ====================
