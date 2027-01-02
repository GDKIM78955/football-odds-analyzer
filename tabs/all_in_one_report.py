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
from tabs.tab3_analysis import get_t3_preprocessed_bm_v3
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


def _polish_public_html(html_str):
    """
    [공개본 최종 보정]
    1) 추천/권유 오해 문구 중립화 ('가치 배당(+EV)', '우세', '우세팀 하이라이트')
    2) PC '🏠 홈 (N전)' / '🚗 원정 (N전)' 두 줄 꺾임 방지 (white-space: nowrap)
    3) PC 배당대 맞춤 전적 · 맞대결(H2H) 3전 미만(1~2전) 소표본 100% -> '표본 부족' 통일
       (단, 포아송·시뮬레이션 예상 스코어 등 모델 계산 확률은 예외로 원형 유지)
    """
    s = str(html_str)
    s = s.replace("가치 배당(+EV)", "배당 대비 모델 괴리율 (단순 산출·오차 주의)")
    s = s.replace("가치배당(+EV)", "모델 괴리율")
    s = s.replace("우세팀 하이라이트", "수치 우위팀 하이라이트")
    s = s.replace("우세팀", "수치 우위팀")
    s = s.replace("데이터 우세 방향", "데이터 수치 우위")
    s = s.replace("분포 우세", "분포 우위")
    s = s.replace("홈 우세", "홈 수치 우위")
    s = s.replace("원정 우세", "원정 수치 우위")
    s = re.sub(r"(\S+)\s+우세\b", r"\1 수치 우위", s)

    # 홈/원정 (N전) 셀 줄바꿈 방지
    s = re.sub(
        r'(<td\b[^>]*style="[^"]*)("[^>]*>\s*(?:🏠\s*홈|🚗\s*원정)\s*\(\d+전\)\s*</td>)',
        r'\1 white-space:nowrap;\2',
        s,
    )

    # 3전 미만(1~2전) 전적 뒤 퍼센트 -> (표본 부족) 통일
    def _mask_small_wdl(m):
        w, d, l = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 0 < (w + d + l) < 3:
            return f"{w}승 {d}무 {l}패 (표본 부족)"
        return m.group(0)

    s = re.sub(
        r"(\d+)\s*승\s*(\d+)\s*무\s*(\d+)\s*패\s*(?:\([^)]*%[^)]*\)|(?:<[^>]+>|\s)*[·|]?(?:<[^>]+>|\s)*(?:승률|무패)\s*(?:<[^>]+>|\s)*\d+(?:\.\d+)?%(?:</[^>]+>)*)",
        _mask_small_wdl,
        s,
    )

    # 1~2전 단독 표본 셀 내부의 승률/적중/오버/언더 % -> 표본 부족 통일
    # (포아송·시뮬레이션 예상 스코어 등 모델 계산값 셀은 제외)
    def _mask_small_td(m):
        td_html = m.group(0)
        if any(k in td_html for k in ("포아송", "예상 스코어", "최다 스코어", "시뮬")):
            return td_html
        if re.search(r"(?<!\d)(?:[3-9]|\d{2,})전", td_html):
            return td_html
        if re.search(r"(?<!\d)[12]전", td_html):
            td_html = re.sub(
                r"(승률|무패|적중률?|오버|언더)\s*((?:<[^>]+>)*)\s*\d+(?:\.\d+)?%",
                r"\1 \2표본 부족",
                td_html,
            )
            td_html = re.sub(
                r"(?<!\d:\d\s)(?<!\d:\d)\(\s*\d+(?:\.\d+)?%\s*\)",
                "(표본 부족)",
                td_html,
            )
        return td_html

    s = re.sub(r"<td\b[^>]*>(?:(?!<td\b)[\s\S])*?</td>", _mask_small_td, s, flags=re.IGNORECASE)
    return s


def _build_mobile_notice_block(theme_mode="dark", max_w="480px", naver_blog=False):
    """모바일 최적화형 전용 초슬림 1줄 상단 바 (첫 화면 1분 요약 가림 최소화)"""
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    bg = "#eff6ff" if naver_blog else ("#172554" if p["is_dark"] else "#eff6ff")
    bd = "#93c5fd" if naver_blog else ("#38bdf8" if p["is_dark"] else "#60a5fa")
    tfg = "#1e3a8a" if (naver_blog or not p["is_dark"]) else "#e0f2fe"
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif; width:100%; max-width:{max_w}; margin:0 auto 8px auto; border-collapse:collapse; background-color:{bg}; border:1px solid {bd};">
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 12px; text-align:center; font-size:12px; color:{tfg}; line-height:1.45; word-break:keep-all;">
                📱 <b>모바일 요약본</b> · 6각형 차트·전체 로그는 <b>PC 화면</b>에서 확인하세요
            </td>
        </tr>
    </table>
    """


def _build_disclaimer_block(theme_mode="dark", max_w="820px", naver_blog=False, is_mobile=False):
    """올인원 리포트 맨 하단에 1회만 부착되는 면책 조항"""
    if naver_blog:
        bg, bd, tfg, bfg = "#f3f4f6", "#d1d5db", "#111827", "#4b5563"
    elif theme_mode == "dark":
        bg, bd, tfg, bfg = "#0f172a", "#334155", "#fbbf24", "#94a3b8"
    else:
        bg, bd, tfg, bfg = "#f8fafc", "#cbd5e1", "#0f172a", "#475569"
    fs = "12px" if is_mobile else "11.5px"
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="font-family:'Malgun Gothic','Apple SD Gothic Neo',sans-serif; width:100%; max-width:{max_w}; margin:4px auto 0 auto; border-collapse:collapse; background-color:{bg}; border:1px solid {bd};">
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:11px 14px; font-size:{fs}; color:{bfg}; line-height:1.7; text-align:left; word-break:keep-all;">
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
# ③ 동일배당(±0.03) 승무패 + 핸디캡 + 언오버 적중률 동시 산출
# =========================================================
def _build_stats_score_lookup(df_stats):
    """경기내용 시트에서 (날짜/시즌, 홈팀, 원정팀) -> (홈득점, 원정득점) 룩업 생성"""
    from tabs.tab8_scouting import _norm_date, _to_float, _get_row_date
    by_dt, by_sn, by_pair = {}, {}, {}
    if df_stats is None or df_stats.empty:
        return by_dt, by_sn, by_pair
    for _, r in df_stats.iterrows():
        hm = str(r.get("홈팀", "")).strip()
        aw = str(r.get("원정팀", "")).strip()
        if not hm or not aw:
            continue
        hg = _to_float(r.get("전반득점_홈")) + _to_float(r.get("후반득점_홈"))
        ag = _to_float(r.get("전반득점_원")) + _to_float(r.get("후반득점_원"))
        ndt = _norm_date(_get_row_date(r, ""))
        sn = str(r.get("시즌", "")).strip()
        if ndt:
            by_dt[(ndt, hm, aw)] = (hg, ag)
        if sn:
            by_sn[(sn, hm, aw)] = (hg, ag)
        by_pair[(hm, aw)] = (hg, ag)
    return by_dt, by_sn, by_pair


def _extract_score_from_matched_row(r, cols, score_lookup):
    """동일배당 매칭 행에서 실제 스코어 (hg, ag) 안전 추출"""
    from tabs.tab8_scouting import _norm_date
    for sc_col in ("스코어", "최종스코어", "경기스코어", "점수", "Score"):
        if sc_col in cols:
            m = re.search(r"(\d+)\s*[:\-]\s*(\d+)", str(r.get(sc_col, "")))
            if m:
                return float(m.group(1)), float(m.group(2))

    h_c = next((c for c in cols if "홈팀" in c), None)
    a_c = next((c for c in cols if "원정팀" in c), None)
    if h_c and a_c:
        hm, aw = str(r.get(h_c, "")).strip(), str(r.get(a_c, "")).strip()
        dt_c = next((c for c in cols if any(k in c for k in ("경기날짜", "날짜", "Date"))), None)
        sn_c = next((c for c in cols if "시즌" in c), None)
        by_dt, by_sn, by_pair = score_lookup
        if dt_c:
            ndt = _norm_date(r.get(dt_c, ""))
            if (ndt, hm, aw) in by_dt:
                return by_dt[(ndt, hm, aw)]
        if sn_c:
            sn = str(r.get(sn_c, "")).strip()
            if (sn, hm, aw) in by_sn:
                return by_sn[(sn, hm, aw)]
        if (hm, aw) in by_pair:
            return by_pair[(hm, aw)]
    return None


def _query_bm_same_odds_full(bm_name, spreadsheet_id, h, d, a, hc_line, ou_line, score_lookup, tol=0.03):
    """단일 북메이커 ±0.03 매칭: 승무패 + 핸디캡 적중 + 언오버 적중 동시 산출"""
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
    h_c, d_c, a_c = int(res_c.get("홈승", 0)), int(res_c.get("무승부", 0)), int(res_c.get("원정승", 0))

    cols = list(matched.columns)
    sc_n = hc_w = ov_c = 0
    for _, r in matched.iterrows():
        sc = _extract_score_from_matched_row(r, cols, score_lookup)
        if sc is not None:
            hg, ag = sc
            sc_n += 1
            if (hg + hc_line) > ag:
                hc_w += 1
            if (hg + ag) > ou_line:
                ov_c += 1

    return {
        "n": n, "h_c": h_c, "d_c": d_c, "a_c": a_c,
        "h_pct": round((h_c / n) * 100, 1),
        "d_pct": round((d_c / n) * 100, 1),
        "a_pct": round((a_c / n) * 100, 1),
        "sc_n": sc_n, "hc_w": hc_w, "ov_c": ov_c,
        "hc_pct": round((hc_w / sc_n) * 100, 1) if sc_n > 0 else None,
        "ov_pct": round((ov_c / sc_n) * 100, 1) if sc_n > 0 else None,
    }


def _build_same_odds_rows(spreadsheet_id, overseas_bookmakers, bm_odds, ov_odds_dict, hc_line, ou_line, df_stats, tol=0.03):
    score_lookup = _build_stats_score_lookup(df_stats)
    rows = []
    bm_h, bm_d, bm_a = bm_odds
    bm_st = _query_bm_same_odds_full("배트맨", spreadsheet_id, bm_h, bm_d, bm_a, hc_line, ou_line, score_lookup, tol=tol)
    rows.append({
        "bm": "🏢 배트맨",
        "n": bm_st["n"] if bm_st else 0,
        "h_c": bm_st["h_c"] if bm_st else 0,
        "d_c": bm_st["d_c"] if bm_st else 0,
        "a_c": bm_st["a_c"] if bm_st else 0,
        "h_pct": bm_st["h_pct"] if bm_st else 0.0,
        "d_pct": bm_st["d_pct"] if bm_st else 0.0,
        "a_pct": bm_st["a_pct"] if bm_st else 0.0,
        "sc_n": bm_st["sc_n"] if bm_st else 0,
        "hc_pct": bm_st["hc_pct"] if bm_st else None,
        "ov_pct": bm_st["ov_pct"] if bm_st else None,
        "is_bold": True, "is_accent": False,
    })

    ov_details = []
    ov_n = ov_h = ov_d = ov_a = ov_sc_n = ov_hc_w = ov_ov_c = 0
    matched_bms = 0
    for obm in overseas_bookmakers:
        o_odds = (ov_odds_dict or {}).get(obm)
        if not o_odds:
            continue
        st_o = _query_bm_same_odds_full(obm, spreadsheet_id, o_odds[0], o_odds[1], o_odds[2], hc_line, ou_line, score_lookup, tol=tol)
        if st_o:
            matched_bms += 1
            ov_n += st_o["n"]
            ov_h += st_o["h_c"]
            ov_d += st_o["d_c"]
            ov_a += st_o["a_c"]
            ov_sc_n += st_o["sc_n"]
            ov_hc_w += st_o["hc_w"]
            ov_ov_c += st_o["ov_c"]
            ov_details.append({
                "bm": obm, "n": st_o["n"],
                "h_c": st_o["h_c"], "d_c": st_o["d_c"], "a_c": st_o["a_c"],
                "h_pct": st_o["h_pct"], "d_pct": st_o["d_pct"], "a_pct": st_o["a_pct"],
                "sc_n": st_o["sc_n"], "hc_pct": st_o["hc_pct"], "ov_pct": st_o["ov_pct"],
                "is_bold": False, "is_accent": False,
            })

    if ov_n > 0:
        rows.append({
            "bm": f"🌐 해외 {matched_bms}개사 통합 합산", "n": ov_n,
            "h_c": ov_h, "d_c": ov_d, "a_c": ov_a,
            "h_pct": round((ov_h / ov_n) * 100, 1),
            "d_pct": round((ov_d / ov_n) * 100, 1),
            "a_pct": round((ov_a / ov_n) * 100, 1),
            "sc_n": ov_sc_n,
            "hc_pct": round((ov_hc_w / ov_sc_n) * 100, 1) if ov_sc_n > 0 else None,
            "ov_pct": round((ov_ov_c / ov_sc_n) * 100, 1) if ov_sc_n > 0 else None,
            "is_bold": True, "is_accent": True,
        })
        ov_details.sort(key=lambda x: x["n"], reverse=True)
        rows.extend(ov_details)
    else:
        rows.append({
            "bm": f"🌐 해외 {len(overseas_bookmakers)}개사 통합 합산", "n": 0,
            "h_c": 0, "d_c": 0, "a_c": 0,
            "h_pct": 0.0, "d_pct": 0.0, "a_pct": 0.0, "sc_n": 0, "hc_pct": None, "ov_pct": None,
            "is_bold": True, "is_accent": True,
        })
    return rows


def _generate_same_odds_table_html(
    so_rows, hc_line, ou_line, tol=0.03, theme_mode="dark", max_w="820px",
    naver_blog=False, is_mobile=False, hide_ov_names=True
):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    hc_lbl = format_hc_label(hc_line)

    # 공개본 원칙: 해외 개별 업체명 숨기기 (배트맨 + 해외 합산만 표기)
    view_rows = [r for r in so_rows if r.get("is_bold")] if hide_ov_names else so_rows

    def _fmt_vals(r):
        n = int(r.get("n", 0))
        if n <= 0:
            return "-", "-", "-", "-", "-"
        if n < 3:
            # 3경기 미만 소표본은 자극적인 100% 대신 실제 건수 표기
            return f"{r.get('h_c', 0)}승", f"{r.get('d_c', 0)}무", f"{r.get('a_c', 0)}패", "소표본", "소표본"
        hc_t = f"{r['hc_pct']:.1f}%" if (r.get("hc_pct") is not None and r.get("sc_n", n) >= 3) else ("소표본" if r.get("hc_pct") is not None else "-")
        ov_t = f"{r['ov_pct']:.1f}%" if (r.get("ov_pct") is not None and r.get("sc_n", n) >= 3) else ("소표본" if r.get("ov_pct") is not None else "-")
        return f"{r['h_pct']:.1f}%", f"{r['d_pct']:.1f}%", f"{r['a_pct']:.1f}%", hc_t, ov_t

    if is_mobile:
        trs = ""
        for i, r in enumerate(view_rows):
            bg = p["sec_bg"] if r["is_accent"] else (p["row1"] if i % 2 == 0 else p["row2"])
            fw = "800" if r["is_bold"] else "600"
            name_c = p["gold"] if r["is_accent"] else p["txt"]
            h_txt, d_txt, a_txt, hc_txt, ov_txt = _fmt_vals(r)
            n_val = int(r.get("n", 0))
            sub_tag = f"({n_val}건·소표본)" if 0 < n_val < 3 else f"({n_val}건)"
            sub_ho = ""
            if n_val >= 3 and hc_txt not in ("-", "소표본") and ov_txt not in ("-", "소표본"):
                sub_ho = f"<br><span style='font-size:12px; color:{p['green']}; font-weight:700;'>핸디({hc_lbl}) {hc_txt} · {ou_line}오버 {ov_txt}</span>"
            trs += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 8px; font-size:12.5px; font-weight:{fw}; color:{name_c}; text-align:left; border-bottom:1px solid {p['bd']}; word-break:keep-all;">{r['bm']} <span style="font-size:12px; color:{p['sub']};">{sub_tag}</span>{sub_ho}</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{h_txt}</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:700; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{d_txt}</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 4px; font-size:12.5px; font-weight:700; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{a_txt}</td>
            </tr>
            """
        return f"""
        <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
            <tr>
                <td colspan="4" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                    <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">🎯 SAME ODDS HISTORY (±{tol:.2f})</div>
                    <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">동일배당 승·무·패 &amp; 핸디({hc_lbl})·언오버({ou_line})</div>
                </td>
            </tr>
            <tr>
                <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 8px; font-size:12px; color:{p['th_fg']}; text-align:left; border-bottom:1px solid {p['bd_str']};">구분 (표본)</th>
                <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 4px; font-size:12px; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd_str']}; white-space:nowrap;">홈승</th>
                <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 4px; font-size:12px; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd_str']}; white-space:nowrap;">무승부</th>
                <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:7px 4px; font-size:12px; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd_str']}; white-space:nowrap;">원정승</th>
            </tr>
            {trs}
        </table>
        """

    trs = ""
    for i, r in enumerate(view_rows):
        bg = p["sec_bg"] if r["is_accent"] else (p["row1"] if i % 2 == 0 else p["row2"])
        fw = "800" if r["is_bold"] else "600"
        name_c = p["gold"] if r["is_accent"] else p["txt"]
        h_txt, d_txt, a_txt, hc_txt, ov_txt = _fmt_vals(r)
        n_val = int(r.get("n", 0))
        sub_tag = f"({n_val}건·소표본)" if 0 < n_val < 3 else f"({n_val}건)"
        trs += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 10px; font-size:12.5px; font-weight:{fw}; color:{name_c}; text-align:left; border-bottom:1px solid {p['bd']};">{r['bm']} <span style="font-size:11.5px; color:{p['sub']};">{sub_tag}</span></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{h_txt}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:700; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{d_txt}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:700; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{a_txt}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['green']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{hc_txt}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{ov_txt}</td>
        </tr>
        """

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="6" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:13px 16px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11.5px; color:{p['hdr_tag']}; font-weight:800;">🎯 SAME ODDS HISTORY (±{tol:.2f}) — 1X2 · HANDICAP · OVER/UNDER</div>
                <div style="font-size:17px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">배트맨 &amp; 해외 통합 동일배당 역대 결과 (핸디 {hc_lbl} · 언오버 {ou_line})</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:8px 10px; font-size:12px; color:{p['th_fg']}; text-align:left; border-bottom:1px solid {p['bd_str']};">구분 (표본)</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:8px 5px; font-size:12px; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd_str']};">홈승</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:8px 5px; font-size:12px; color:{p['gold']}; text-align:center; border-bottom:1px solid {p['bd_str']};">무승부</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:8px 5px; font-size:12px; color:{p['red']}; text-align:center; border-bottom:1px solid {p['bd_str']};">원정승</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:8px 5px; font-size:12px; color:{p['green']}; text-align:center; border-bottom:1px solid {p['bd_str']};">홈 핸디({hc_lbl})</th>
            <th bgcolor="{p['th_bg']}" style="background-color:{p['th_bg']}; padding:8px 5px; font-size:12px; color:{p['th_fg']}; text-align:center; border-bottom:1px solid {p['bd_str']};">{ou_line} 오버</th>
        </tr>
        {trs}
    </table>
    """


# =========================================================
# ⑥ 양 팀 결장 확정 vs 결장 의심(GTD) 상세 명단 (모바일 3열 깔끔 레이아웃)
# =========================================================
def _extract_team_injury_split(df_inj, team_name, season_filter="전체"):
    """부상자명단 시트에서 팀별 결장 확정 / 결장 의심(GTD) 상세 목록 분리 추출"""
    from tabs.tab8_scouting import _norm_team_key, _to_float
    confirmed, doubt = [], []
    if df_inj is None or df_inj.empty or "팀명" not in df_inj.columns:
        return confirmed, doubt

    df_w = df_inj.copy()
    if season_filter != "전체" and "시즌" in df_w.columns:
        sub_s = df_w[df_w["시즌"].astype(str).str.strip() == str(season_filter).strip()]
        if not sub_s.empty:
            df_w = sub_s

    target_k = _norm_team_key(team_name)
    matched = df_w[df_w["팀명"].astype(str).apply(lambda x: _norm_team_key(x) == target_k)]
    for _, r in matched.iterrows():
        kr = str(r.get("선수한글명", "")).strip()
        en = str(r.get("선수영문명", "")).strip()
        name = kr if (kr and kr != "-" and kr.lower() != "nan") else (en or "미상")
        pos = str(r.get("포지션", "-")).strip().upper() or "-"
        role = str(r.get("역할", "-")).strip() or "-"
        starts = int(_to_float(r.get("선발", 0)))
        subs = int(_to_float(r.get("교체", 0)))
        goals = int(_to_float(r.get("골", 0)))
        assists = int(_to_float(r.get("도움", 0)))
        reason = str(r.get("결장사유", r.get("사유", "부상"))).strip() or "부상"
        note = str(r.get("특이사항", "")).strip()
        if note.lower() == "nan" or note == "-":
            note = ""

        item = {
            "name": name, "pos": pos, "role": role,
            "apps": f"{starts}선발 {subs}교체",
            "ga": f"{goals}골 {assists}도움",
            "reason": f"{reason} ({note})" if note else reason,
            "_imp": goals * 2 + assists * 1.5 + starts * 0.5,
        }
        status_txt = f"{reason} {note}".lower()
        if any(k in status_txt for k in ("의심", "불투명", "doubt", "questionable", "gtd")):
            doubt.append(item)
        else:
            confirmed.append(item)

    confirmed.sort(key=lambda x: x["_imp"], reverse=True)
    doubt.sort(key=lambda x: x["_imp"], reverse=True)
    return confirmed, doubt


def _generate_injury_detail_card_html(home_team, away_team, h_split_inj, a_split_inj, theme_mode="dark", max_w="820px", naver_blog=False, is_mobile=False):
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    h_conf, h_gtd = h_split_inj
    a_conf, a_gtd = a_split_inj

    if is_mobile:
        # 모바일 전용 3열 압축 + word-break:keep-all (글자 어색한 줄바꿈 0%)
        def _m_rows(t_name, side_lbl, accent_c, conf_list, gtd_list):
            html = f"""
            <tr>
                <td colspan="3" bgcolor="{p['sec_bg']}" style="background-color:{p['sec_bg']}; padding:8px 12px; font-size:12.5px; font-weight:800; color:{accent_c}; text-align:left; border-top:1px solid {p['bd_str']}; border-bottom:1px solid {p['bd_str']};">
                    {side_lbl} {t_name} — 확정 {len(conf_list)}명 · 의심 {len(gtd_list)}명
                </td>
            </tr>
            """
            if not conf_list and not gtd_list:
                return html + f"""
                <tr><td colspan="3" bgcolor="{p['row1']}" style="padding:9px 12px; font-size:12px; color:{p['green']}; font-weight:700; text-align:center; border-bottom:1px solid {p['bd']};">✅ 등록된 결장자 없음 (정상 전력)</td></tr>
                """
            rows_data = ([("🔴확정", p["red"], x) for x in conf_list] + [("🟡의심", p["gold"], x) for x in gtd_list])[:6]
            for idx, (st_lbl, st_c, x) in enumerate(rows_data):
                bg = p["row1"] if idx % 2 == 0 else p["row2"]
                short_reason = x["reason"].replace("팀 내 ", "")
                html += f"""
                <tr>
                    <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 5px; font-size:12px; font-weight:800; color:{st_c}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{st_lbl}</td>
                    <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 7px; font-size:12px; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']}; line-height:1.5; word-break:keep-all;">
                        <b>{x['name']}</b> <span style="color:{p['sub']};">({x['pos']}·{x['role']})</span><br>
                        <span style="color:{p['body']};">{x['apps']} · <b>{x['ga']}</b></span>
                    </td>
                    <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:12px; color:{st_c}; font-weight:700; text-align:center; border-bottom:1px solid {p['bd']}; line-height:1.45; word-break:keep-all;">{short_reason}</td>
                </tr>
                """
            return html

        return f"""
        <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
            <tr>
                <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                    <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">🚑 INJURY &amp; SUSPENSION REPORT</div>
                    <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">결장 확정 · 의심(GTD) 상세 명단</div>
                </td>
            </tr>
            <tr>
                <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:12px; color:{p['th_fg']}; text-align:center; width:17%; white-space:nowrap;">구분</th>
                <th bgcolor="{p['th_bg']}" style="padding:7px 7px; font-size:12px; color:{p['th_fg']}; text-align:left; width:53%;">선수 (포지션 · 시즌 기록)</th>
                <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:12px; color:{p['th_fg']}; text-align:center; width:30%;">결장 사유</th>
            </tr>
            {_m_rows(home_team, "🏠 홈", p["blue"], h_conf, h_gtd)}
            {_m_rows(away_team, "🚗 원정", p["red"], a_conf, a_gtd)}
        </table>
        """

    def _pc_rows(t_name, side_lbl, accent_c, conf_list, gtd_list):
        html = f"""
        <tr>
            <td colspan="4" bgcolor="{p['sec_bg']}" style="background-color:{p['sec_bg']}; padding:8px 12px; font-size:12.5px; font-weight:800; color:{accent_c}; text-align:left; border-top:1px solid {p['bd_str']}; border-bottom:1px solid {p['bd_str']};">
                {side_lbl} {t_name} — 결장 확정 {len(conf_list)}명 · 의심(GTD) {len(gtd_list)}명
            </td>
        </tr>
        """
        if not conf_list and not gtd_list:
            return html + f"""
            <tr><td colspan="4" bgcolor="{p['row1']}" style="padding:9px 12px; font-size:12px; color:{p['green']}; font-weight:700; text-align:center; border-bottom:1px solid {p['bd']};">✅ 등록된 부상 및 징계 결장자 없음 (정상 전력)</td></tr>
            """
        rows_data = [("🔴 확정", p["red"], x) for x in conf_list] + [("🟡 의심", p["gold"], x) for x in gtd_list]
        for idx, (st_lbl, st_c, x) in enumerate(rows_data):
            bg = p["row1"] if idx % 2 == 0 else p["row2"]
            html += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:12px; font-weight:800; color:{st_c}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{st_lbl}</td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 8px; font-size:12px; font-weight:800; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']}; word-break:keep-all;">{x['name']} <span style="font-size:11px; color:{p['sub']};">({x['pos']}·{x['role']})</span></td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{x['apps']} · <b>{x['ga']}</b></td>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:7px 6px; font-size:12px; color:{st_c}; font-weight:700; text-align:center; border-bottom:1px solid {p['bd']}; word-break:keep-all;">{x['reason']}</td>
            </tr>
            """
        return html

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="4" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11.5px; color:{p['hdr_tag']}; font-weight:800;">🚑 INJURY &amp; SUSPENSION REPORT</div>
                <div style="font-size:16.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">{home_team} vs {away_team} — 결장 확정 · 의심(GTD) 상세 명단</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:12px; color:{p['th_fg']}; text-align:center; width:13%; white-space:nowrap;">구분</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 8px; font-size:12px; color:{p['th_fg']}; text-align:left; width:35%;">선수명 (포지션·역할)</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:12px; color:{p['th_fg']}; text-align:center; width:26%;">시즌 기록</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 6px; font-size:12px; color:{p['th_fg']}; text-align:center; width:26%;">결장 사유</th>
        </tr>
        {_pc_rows(home_team, "🏠 홈", p["blue"], h_conf, h_gtd)}
        {_pc_rows(away_team, "🚗 원정", p["red"], a_conf, a_gtd)}
    </table>
    """
# ==================== PART 1 끝 (기존 PART 2·3은 그대로 유지!) ====================
# ==================== PART 2 시작 ====================
import numpy as np


# =========================================================
# ⑨ 팀별 세부 경기내용 평균 (4번 탭: 7대 지표 · 포메이션 · 전후반 득점)
# =========================================================
def _compute_team_avg_stats_t4(df_filtered, team_name, season_label, league_label):
    """4번 탭과 동일하게 특정 팀의 홈/원정/전체 7대 지표 평균 · 포메이션 · 전후반 득점 산출"""
    from tabs.tab8_scouting import _to_float

    if df_filtered is None or df_filtered.empty:
        return None

    h_rows, a_rows = [], []
    for _, r in df_filtered.iterrows():
        hm = str(r.get("홈팀", "")).strip()
        aw = str(r.get("원정팀", "")).strip()
        if hm != team_name and aw != team_name:
            continue
        is_h = (hm == team_name)
        suf = "홈" if is_h else "원"
        g1 = _to_float(r.get(f"전반득점_{suf}", 0))
        g2 = _to_float(r.get(f"후반득점_{suf}", 0))
        item = {
            "g1": g1, "g2": g2, "gt": g1 + g2,
            "poss": _to_float(r.get(f"점유율_{suf}", 0)),
            "sot": _to_float(r.get(f"유효슈팅_{suf}", 0)),
            "pass": _to_float(r.get(f"패스성공률_{suf}", 0)),
            "yc": _to_float(r.get(f"경고_{suf}", 0)),
            "rc": _to_float(r.get(f"퇴장_{suf}", 0)),
            "xg": _to_float(r.get(f"xG_{suf}", 0)),
            "ratio": _to_float(r.get(f"유효슈팅비율_{suf}", 0)),
            "tac": str(r.get(f"전술_{suf}", "")).strip(),
        }
        if is_h:
            h_rows.append(item)
        else:
            a_rows.append(item)

    all_rows = h_rows + a_rows
    n_all, n_h, n_a = len(all_rows), len(h_rows), len(a_rows)
    if n_all == 0:
        return None

    def _avg(lst, key, dec=2):
        vals = [x[key] for x in lst]
        return round(float(np.mean(vals)), dec) if vals else 0.0

    metrics = [
        ("점유율 (%)", f"{_avg(h_rows, 'poss')}%", f"{_avg(a_rows, 'poss')}%", f"{_avg(all_rows, 'poss')}%"),
        ("유효슈팅 (회)", f"{_avg(h_rows, 'sot')}", f"{_avg(a_rows, 'sot')}", f"{_avg(all_rows, 'sot')}"),
        ("패스성공률 (%)", f"{_avg(h_rows, 'pass')}%", f"{_avg(a_rows, 'pass')}%", f"{_avg(all_rows, 'pass')}%"),
        ("경고 (회)", f"{_avg(h_rows, 'yc')}", f"{_avg(a_rows, 'yc')}", f"{_avg(all_rows, 'yc')}"),
        ("퇴장 (회)", f"{_avg(h_rows, 'rc')}", f"{_avg(a_rows, 'rc')}", f"{_avg(all_rows, 'rc')}"),
        ("xG (기대득점)", f"{_avg(h_rows, 'xg')}", f"{_avg(a_rows, 'xg')}", f"{_avg(all_rows, 'xg')}"),
        ("유효슈팅비율 (%)", f"{_avg(h_rows, 'ratio')}%", f"{_avg(a_rows, 'ratio')}%", f"{_avg(all_rows, 'ratio')}%"),
    ]

    tac_all = Counter(x["tac"] for x in all_rows if x["tac"] and x["tac"] != "-")
    tac_h = Counter(x["tac"] for x in h_rows if x["tac"] and x["tac"] != "-")
    tac_a = Counter(x["tac"] for x in a_rows if x["tac"] and x["tac"] != "-")
    tactics = []
    for t_nm, cnt in tac_all.most_common(5):
        tactics.append({
            "tac": t_nm,
            "all": f"{cnt}회 ({round((cnt / n_all) * 100, 1)}%)",
            "h": f"{tac_h.get(t_nm, 0)}회",
            "a": f"{tac_a.get(t_nm, 0)}회",
        })

    goals = [
        ("홈 (평균)", _avg(h_rows, "g1"), _avg(h_rows, "g2"), _avg(h_rows, "gt")),
        ("원정 (평균)", _avg(a_rows, "g1"), _avg(a_rows, "g2"), _avg(a_rows, "gt")),
        ("시즌 전체 평균", _avg(all_rows, "g1"), _avg(all_rows, "g2"), _avg(all_rows, "gt")),
    ]

    return {
        "team": team_name, "season": season_label, "league": league_label,
        "n_all": n_all, "n_h": n_h, "n_a": n_a,
        "avg_gt": _avg(all_rows, "gt"), "avg_g1": _avg(all_rows, "g1"), "avg_g2": _avg(all_rows, "g2"),
        "avg_xg": _avg(all_rows, "xg"), "avg_poss": _avg(all_rows, "poss"),
        "avg_sot": _avg(all_rows, "sot"), "avg_pass": _avg(all_rows, "pass"),
        "main_tac": tactics[0]["tac"] if tactics else "-",
        "metrics": metrics, "tactics": tactics, "goals": goals,
    }


def _generate_team_avg_stats_card_html(h_avg, a_avg, league_label, date_label, theme_mode="dark", max_w="820px", naver_blog=False, is_mobile=False):
    """⑨ 4번 탭 팀별 세부 경기내용 비교 + PC 상세(7대 지표/포메이션/전후반 득점) 카드"""
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    if not h_avg and not a_avg:
        return ""

    if is_mobile:
        rows_html = ""
        for side, col, st_o, bg in [("🏠 홈", p["blue"], h_avg, p["row1"]), ("🚗 원정", p["red"], a_avg, p["row2"])]:
            if not st_o:
                continue
            rows_html += f"""
            <tr>
                <td bgcolor="{bg}" style="background-color:{bg}; padding:11px 13px; font-size:12.5px; color:{p['body']}; line-height:1.8; text-align:left; border-bottom:1px solid {p['bd']}; word-break:keep-all;">
                    <div style="font-weight:900; color:{col}; font-size:13.5px; margin-bottom:2px;">{side} {st_o['team']} <span style="font-size:12px; color:{p['sub']};">({st_o['n_all']}전 · 홈{st_o['n_h']}/원{st_o['n_a']})</span></div>
                    • 평균득점: <b>{st_o['avg_gt']}골</b> (전 {st_o['avg_g1']} / 후 {st_o['avg_g2']}) · 평균 xG <b>{st_o['avg_xg']}</b><br>
                    • 점유율 <b>{st_o['avg_poss']}%</b> · 유효슈팅 <b>{st_o['avg_sot']}회</b> · 패스 <b>{st_o['avg_pass']}%</b> · 주력 <b>{st_o['main_tac']}</b>
                </td>
            </tr>
            """
        return f"""
        <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
            <tr>
                <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                    <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">📈 MATCHUP TEAM AVERAGE STATS</div>
                    <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">양 팀 세부 경기내용 평균 비교</div>
                </td>
            </tr>
            {rows_html}
        </table>
        """

    sum_trs = ""
    for side, col, st_o, bg in [("🏠 홈", p["blue"], h_avg, p["row1"]), ("🚗 원정", p["red"], a_avg, p["row2"])]:
        if not st_o:
            continue
        sum_trs += f"""
        <tr>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12px; font-weight:800; color:{col}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{side}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 8px; font-size:12.5px; font-weight:800; color:{p['txt']}; text-align:left; border-bottom:1px solid {p['bd']};">{st_o['team']}<br><span style="font-size:11px; color:{p['sub']};">{st_o['n_all']}전 (홈{st_o['n_h']}/원{st_o['n_a']})</span></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{st_o['avg_gt']}골<br><span style="font-size:11px; color:{p['sub']};">({st_o['avg_g1']} / {st_o['avg_g2']})</span></td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['green']}; text-align:center; border-bottom:1px solid {p['bd']};">{st_o['avg_xg']}</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{st_o['avg_poss']}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{st_o['avg_sot']}회</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{st_o['avg_pass']}%</td>
            <td bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12px; font-weight:800; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{st_o['main_tac']}</td>
        </tr>
        """

    hm_n = h_avg["team"] if h_avg else "-"
    aw_n = a_avg["team"] if a_avg else "-"
    sum_table = f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="8" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:13px 16px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:11.5px; color:{p['hdr_tag']}; font-weight:800;">📈 MATCHUP TEAM AVERAGE STATS ({league_label} · {date_label})</div>
                <div style="font-size:17px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">{hm_n} vs {aw_n} — 양 팀 세부 경기내용 평균 비교</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">구분</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 8px; font-size:11.5px; color:{p['th_fg']}; text-align:left;">팀명 (표본)</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">평균득점(전/후)</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">평균 xG</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">점유율</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">유효슈팅</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">패스성공</th>
            <th bgcolor="{p['th_bg']}" style="padding:7px 5px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">주력전술</th>
        </tr>
        {sum_trs}
    </table>
    """

    def _single_team_detail_tbl(st_o, side_tag, accent_c):
        if not st_o:
            return ""
        m_trs = ""
        for idx, (lbl, hv, av, tv) in enumerate(st_o["metrics"]):
            bg = p["row1"] if idx % 2 == 0 else p["row2"]
            m_trs += f"""
            <tr>
                <td bgcolor="{bg}" style="padding:6px 8px; font-size:12px; font-weight:700; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']};">{lbl}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{hv}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{av}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; font-weight:800; color:{accent_c}; text-align:center; border-bottom:1px solid {p['bd']};">{tv}</td>
            </tr>
            """
        t_trs = ""
        for idx, tc in enumerate(st_o["tactics"]):
            bg = p["row1"] if idx % 2 == 0 else p["row2"]
            t_trs += f"""
            <tr>
                <td bgcolor="{bg}" style="padding:6px 8px; font-size:12px; font-weight:800; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']};">{tc['tac']}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; font-weight:800; color:{p['blue']}; text-align:center; border-bottom:1px solid {p['bd']};">{tc['all']}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{tc['h']}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{tc['a']}</td>
            </tr>
            """
        g_trs = ""
        for idx, (glbl, g1, g2, gt) in enumerate(st_o["goals"]):
            bg = p["row1"] if idx % 2 == 0 else p["row2"]
            g_trs += f"""
            <tr>
                <td bgcolor="{bg}" style="padding:6px 8px; font-size:12px; font-weight:700; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']};">{glbl}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{g1}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; color:{p['body']}; text-align:center; border-bottom:1px solid {p['bd']};">{g2}</td>
                <td bgcolor="{bg}" style="padding:6px 6px; font-size:12px; font-weight:800; color:{accent_c}; text-align:center; border-bottom:1px solid {p['bd']};">{gt}</td>
            </tr>
            """
        return f"""
        <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
            <tr>
                <td colspan="4" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:11px 16px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                    <div style="font-size:11px; color:{p['hdr_tag']}; font-weight:800;">{side_tag} TEAM PERFORMANCE STATS ({st_o['season']} · {st_o['league']})</div>
                    <div style="font-size:16px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">[{st_o['team']}] 시즌 지표 종합 (총 {st_o['n_all']}경기: 홈 {st_o['n_h']} / 원정 {st_o['n_a']})</div>
                </td>
            </tr>
            <tr><td colspan="4" bgcolor="{p['sec_bg']}" style="padding:7px 14px; font-size:12.5px; font-weight:800; color:{p['sec_fg']}; text-align:left;">📊 주요 세부 경기 지표 평균</td></tr>
            <tr>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">구분</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['blue']}; text-align:center;">홈 (Home)</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['red']}; text-align:center;">원정 (Away)</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">시즌 전체 평균</th>
            </tr>
            {m_trs}
            <tr><td colspan="4" bgcolor="{p['sec_bg']}" style="padding:7px 14px; font-size:12.5px; font-weight:800; color:{p['sec_fg']}; text-align:left;">♟️ 팀 전술(포메이션) 사용 비율</td></tr>
            <tr>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">포메이션</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">전체 사용(비율)</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['blue']}; text-align:center;">홈 경기</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['red']}; text-align:center;">원정 경기</th>
            </tr>
            {t_trs}
            <tr><td colspan="4" bgcolor="{p['sec_bg']}" style="padding:7px 14px; font-size:12.5px; font-weight:800; color:{p['sec_fg']}; text-align:left;">⚽ 경기당 평균 득점 통계</td></tr>
            <tr>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">구분</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">전반 평균</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">후반 평균</th>
                <th bgcolor="{p['th_bg']}" style="padding:6px; font-size:11.5px; color:{p['th_fg']}; text-align:center;">합계 평균</th>
            </tr>
            {g_trs}
        </table>
        """

    parts = [sum_table]
    if h_avg:
        parts.append(_single_team_detail_tbl(h_avg, "🏠 홈팀", p["blue"]))
    if a_avg:
        parts.append(_single_team_detail_tbl(a_avg, "🚗 원정팀", p["red"]))
    return "\n<br>\n".join(parts)


# =========================================================
# ①·④·⑤·⑦·⑧·⑩ 모바일 / 네이버 블로그 전용 컴팩트 카드들
# (모바일 최소 폰트 12px 보장 · 3경기 미만 소표본 100% 표기 차단)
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
        d_nm = f"{hm} 수치 우위" if top_dir == "H" else (f"{aw} 수치 우위" if top_dir == "A" else "접전/균형")
        if top_cnt >= 3:
            cons_txt, cons_c = f"🟢 지표 일치도 높음 ({len(sigs)}개 중 {top_cnt}개 → {d_nm})", p["green"]
        elif top_cnt == 2 and len(set(sigs)) <= 2:
            cons_txt, cons_c = f"🟡 부분 일치 · 혼조 ({len(sigs)}개 중 {top_cnt}개 → {d_nm})", p["gold"]
        else:
            cons_txt, cons_c = "🔴 지표 분산 구간 (변동성 높음)", p["red"]
    else:
        cons_txt, cons_c = "⚪ 지표 표본 누적 중", p["sub"]

    bm_str = f"{bm_h:.2f} · {bm_d:.2f} · {bm_a:.2f}" if (bm_h >= 1.01 and bm_a >= 1.01) else "미입력"
    ov_cnt = int(prev.get("ov_cnt", 0))
    ov_avg = prev.get("ov_avg", (0.0, 0.0, 0.0))
    bm_diff = prev.get("bm_diff", (0.0, 0.0, 0.0))
    ov_str = (
        f"<b style='color:{p['blue']};'>{ov_avg[0]:.2f} · {ov_avg[1]:.2f} · {ov_avg[2]:.2f}</b> "
        f"<span style='font-size:12px; color:{p['sub']};'>(편차 {bm_diff[0]:+.2f}/{bm_diff[1]:+.2f}/{bm_diff[2]:+.2f})</span>"
    ) if (ov_cnt > 0 and ov_avg[0] >= 1.01) else "미입력"

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, accent=True, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:14px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800; margin-bottom:3px;">⚡ 1-MINUTE BRIEFING · {prev['league']} · {prev['date']}</div>
                <div style="font-size:18px; font-weight:900; color:{p['hdr_fg']}; line-height:1.35; word-break:keep-all;">
                    <span style="color:{p['blue']};">{hm}</span> <span style="font-size:12.5px; color:{p['sub']};">({prev['h_grade']}·{prev['h_avg']})</span>
                    <span style="font-size:13px; color:{p['gold']};"> VS </span>
                    <span style="color:{p['red']};">{aw}</span> <span style="font-size:12.5px; color:{p['sub']};">({prev['a_grade']}·{prev['a_avg']})</span>
                </div>
                <div style="font-size:12.5px; font-weight:800; color:{cons_c}; margin-top:6px; word-break:keep-all;">{cons_txt}</div>
            </td>
        </tr>
        <tr>
            <td width="33%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 4px; text-align:center; border-right:1px solid {p['bd']}; border-bottom:1px solid {p['bd']};">
                <div style="font-size:12px; color:{p['sub']}; font-weight:700;">🏠 {hm} 승</div>
                <div style="font-size:20px; font-weight:900; color:{p['blue']}; margin-top:2px;">{fin_hw}%</div>
                <div style="font-size:12px; color:{p['sub']};">부상 {dh:+.1f}%p</div>
            </td>
            <td width="34%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 4px; text-align:center; border-right:1px solid {p['bd']}; border-bottom:1px solid {p['bd']};">
                <div style="font-size:12px; color:{p['sub']}; font-weight:700;">⚖️ 무승부</div>
                <div style="font-size:20px; font-weight:900; color:{p['gold']}; margin-top:2px;">{fin_dr}%</div>
                <div style="font-size:12px; color:{p['sub']};">최다 {top_sc[0]} ({top_sc[1]}%)</div>
            </td>
            <td width="33%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 4px; text-align:center; border-bottom:1px solid {p['bd']};">
                <div style="font-size:12px; color:{p['sub']}; font-weight:700;">🚗 {aw} 승</div>
                <div style="font-size:20px; font-weight:900; color:{p['red']}; margin-top:2px;">{fin_aw}%</div>
                <div style="font-size:12px; color:{p['sub']};">부상 {da:+.1f}%p</div>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.85; text-align:left; border-bottom:1px solid {p['bd']}; word-break:keep-all;">
                <b style="color:{p['txt']};">🏢 배트맨 배당:</b> <b>{bm_str}</b><br>
                <b style="color:{p['txt']};">🌐 해외 {ov_cnt if ov_cnt else prev.get('ov_total_bms', 10)}사 평균:</b> {ov_str}<br>
                <b style="color:{p['txt']};">⚽ 득점·핸디(시뮬):</b> {prev['ou_line']} 오버 <b>{sim['ov_pct']}%</b> · 핸디({format_hc_label(prev['hc_line'])}) 홈 <b>{sim['hc_w_pct']}%</b><br>
                <b style="color:{p['txt']};">🏥 결장 영향:</b> 홈 {sim['h_inj']['count']}명(-{sim['h_inj']['atk_drop_pct']}%) · 원정 {sim['a_inj']['count']}명(-{sim['a_inj']['atk_drop_pct']}%)
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:9px 14px; font-size:12px; color:{p['sub']}; line-height:1.6; text-align:left; word-break:keep-all;">
                📐 <b>등급 기준:</b> {GRADE_FORMULA_DESC}
            </td>
        </tr>
    </table>
    """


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
            <td width="28%" bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12.5px; font-weight:800; color:{p['blue'] if h_win else p['body']}; text-align:right; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{hv}</td>
            <td width="44%" bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12px; font-weight:700; color:{p['sub']}; text-align:center; border-bottom:1px solid {p['bd']}; word-break:keep-all;">{lbl}</td>
            <td width="28%" bgcolor="{bg}" style="background-color:{bg}; padding:8px 6px; font-size:12.5px; font-weight:800; color:{p['red'] if a_win else p['body']}; text-align:left; border-bottom:1px solid {p['bd']}; white-space:nowrap;">{av}</td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">⚔️ 1:1 MATCHUP PREVIEW</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">{prev['home']}(홈) vs {prev['away']}(원정) 전력·전술 비교</div>
            </td>
        </tr>
        <tr>
            <th bgcolor="{p['th_bg']}" style="padding:8px 6px; font-size:12px; color:{p['blue']}; text-align:right;">🔵 {prev['home']}</th>
            <th bgcolor="{p['th_bg']}" style="padding:8px 6px; font-size:12px; color:{p['th_fg']}; text-align:center;">핵심 비교</th>
            <th bgcolor="{p['th_bg']}" style="padding:8px 6px; font-size:12px; color:{p['red']}; text-align:left;">🔴 {prev['away']}</th>
        </tr>
        {trs}
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.8; text-align:left; word-break:keep-all;">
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
                <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">🎮 MONTE CARLO SIMULATION ({sim['n_sims']:,}회 · 부상 반영)</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">기대득점 보정: 홈 {sim['base_lam_h']}→{sim['adj_lam_h']} | 원정 {sim['base_lam_a']}→{sim['adj_lam_a']}</div>
            </td>
        </tr>
        <tr>
            <td bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.85; text-align:left; border-bottom:1px solid {p['bd']}; word-break:keep-all;">
                <b style="color:{p['gold']};">🎲 최다 스코어 TOP 3:</b> {top3}<br>
                <b style="color:{p['green']};">🎯 복합 시나리오:</b> {combo}<br>
                <b style="color:{p['txt']};">🔥 개별 득점 확률:</b> 홈 1골↑ <b>{sim.get('h_1g_pct', 0)}%</b> · 원정 1골↑ <b>{sim.get('a_1g_pct', 0)}%</b> · BTTS <b>{sim['btts_pct']}%</b>
            </td>
        </tr>
        <tr>
            <td bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.75; text-align:left; word-break:keep-all;">
                <b style="color:{p['blue']};">🏠 {prev['home']} 결장 {sim['h_inj']['count']}명 (-{sim['h_inj']['atk_drop_pct']}%):</b> {h_names}<br>
                <b style="color:{p['red']};">🚗 {prev['away']} 결장 {sim['a_inj']['count']}명 (-{sim['a_inj']['atk_drop_pct']}%):</b> {a_names}
            </td>
        </tr>
    </table>
    """


def _generate_compact_odds_band_html(h_st, a_st, scope_label, theme_mode="dark", max_w="480px", naver_blog=False):
    """⑦ 오늘 설정 배당대 맞춤 전적 (3경기 미만 소표본은 100% 대신 '표본 부족' 표기)"""
    p = _get_palette(theme_mode, naver_blog=naver_blog)

    def _blk(st_o, title, col):
        if not st_o["valid_range"] or st_o["n"] == 0:
            return f"<div style='font-weight:800; font-size:13.5px; color:{col};'>{title} {st_o['team']}</div><div style='font-size:12.5px; color:{p['sub']};'>해당 배당대 과거 기록 없음</div>"
        rng = f"{st_o['min_odd']:.2f}~{st_o['max_odd']:.2f}"
        n = int(st_o["n"])
        if n < 3:
            return (
                f"<div style='font-size:13.5px; font-weight:900; color:{col}; margin-bottom:2px;'>{title} {st_o['team']} "
                f"<span style='font-size:12px; color:{p['gold']};'>[{rng} · {st_o['venue_mode']} {n}전]</span></div>"
                f"<div style='font-size:12.5px; color:{p['body']}; line-height:1.8; word-break:keep-all;'>"
                f"• 전적: <b>{st_o['w']}승 {st_o['d']}무 {st_o['l']}패</b> <span style='color:{p['sub']};'>(표본 부족 · 3전 미만으로 승률% 미표기)</span>"
                f"</div>"
            )
        roi_c = p["green"] if st_o["roi_pct"] >= 0 else p["red"]
        return (
            f"<div style='font-size:13.5px; font-weight:900; color:{col}; margin-bottom:2px;'>{title} {st_o['team']} "
            f"<span style='font-size:12px; color:{p['gold']};'>[{rng} · {st_o['venue_mode']} {n}전]</span></div>"
            f"<div style='font-size:12.5px; color:{p['body']}; line-height:1.8; word-break:keep-all;'>"
            f"• 전적: <b>{st_o['w']}승 {st_o['d']}무 {st_o['l']}패 ({st_o['win_pct']}%)</b> · ROI <b style='color:{roi_c};'>{st_o['roi_pct']:+.1f}%</b><br>"
            f"• 핸디({format_hc_label(st_o['hc_line'])}) 적중 <b>{st_o['hc_w_pct']}%</b> · {st_o['ou_line']}오버 <b>{st_o['ov_pct']}%</b>"
            f"</div>"
        )

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">📊 TEAM-SPECIFIC ODDS BAND ({scope_label})</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">오늘 설정 배당대 맞춤 전적</div>
            </td>
        </tr>
        <tr><td bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:11px 14px; text-align:left; border-bottom:1px solid {p['bd']};">{_blk(h_st, '🏠 홈', p['blue'])}</td></tr>
        <tr><td bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:11px 14px; text-align:left;">{_blk(a_st, '🚗 원정', p['red'])}</td></tr>
    </table>
    """


def _generate_compact_h2h_html(bundle, theme_mode="dark", max_w="480px", naver_blog=False):
    """⑧ 역대 맞대결 & 1차전 (3경기 미만 소표본은 승률% 대신 표본 부족 안내)"""
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    if not bundle:
        return ""
    fl = bundle["first_leg"]["summary"]
    raw_all = str(bundle["flat"].get("전체전적", "-"))
    # 1~2전 소표본에서 '(100.0%)' 같은 과장된 퍼센트 제거
    m_cnt = re.search(r"(\d+)\s*전", raw_all)
    if m_cnt and int(m_cnt.group(1)) < 3:
        raw_all = re.sub(r"\(\s*\d+(?:\.\d+)?%\s*\)", "(표본 부족)", raw_all)

    trs = ""
    for i, (lbl, (vh, va)) in enumerate(bundle["gauge_stats"].items()):
        bg = p["row1"] if i % 2 == 0 else p["row2"]
        trs += f"""
        <tr>
            <td width="30%" bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['blue'] if vh > va else p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">{'🔥 ' if vh > va else ''}{vh}</td>
            <td width="40%" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:8px 5px; font-size:12px; font-weight:700; color:{p['txt']}; text-align:center; border-bottom:1px solid {p['bd']}; word-break:keep-all;">{lbl}</td>
            <td width="30%" bgcolor="{bg}" style="background-color:{bg}; padding:8px 5px; font-size:12.5px; font-weight:800; color:{p['red'] if va > vh else p['sub']}; text-align:center; border-bottom:1px solid {p['bd']};">{'🔥 ' if va > vh else ''}{va}</td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">🔄 HEAD-TO-HEAD &amp; 1ST LEG</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">{bundle['home']} vs {bundle['away']} 맞대결 기록</div>
                <div style="font-size:12px; color:{p['hdr_sub']}; margin-top:4px; line-height:1.55; word-break:keep-all;">전체: {raw_all}<br>1차전: {fl}</div>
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
            <td bgcolor="{bg}" style="background-color:{bg}; padding:11px 14px; font-size:12.5px; color:{p['body']}; line-height:1.8; text-align:left; border-bottom:1px solid {p['bd']}; word-break:keep-all;">
                <div style="font-weight:900; color:{col}; font-size:13.5px; margin-bottom:2px;">{side} {r['team']} ({r['grade']} · {r['radar_avg']}점 · {r['w']}승{r['d']}무{r['l']}패)</div>
                • 소속 리그 순위: 득점 <b>{r['rank_gf']}</b> · 최소실점 <b>{r['rank_ga']}</b><br>
                • 최근 5전: <b>{r5}</b> · {r['sel_ou']}오버 <b>{r['sel_ov_pct']}%</b> · 승 ROI <b>{r['roi_pct']:+.1f}%</b> · xGD <b>{r['xgd']:+.2f}</b>
            </td>
        </tr>
        """
    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
        <tr>
            <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:12px; color:{p['hdr_tag']}; font-weight:800;">📋 TEAM SCOUTING SUMMARY</div>
                <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">양 팀 시즌 스카우팅 핵심 요약</div>
            </td>
        </tr>
        {rows}
    </table>
    """
# ==================== PART 2 끝 (엔터 1번 후 PART 3 붙여넣기) ====================
# ==================== PART 3 시작 ====================

def _generate_cross_validation_card_html(
    prev,
    sim,
    rank_item,
    theme_mode="dark",
    max_w="820px",
    naver_blog=False,
    is_mobile=False,
):
    """② 모델 교차 검증 카드: 과거 배당 통계 순위(tab7 연동) vs AI 전력·부상 시뮬레이션 간극 비교"""
    p = _get_palette(theme_mode, naver_blog=naver_blog)
    hm, aw = prev["home"], prev["away"]
    fs_sub = "12px" if is_mobile else "11px"
    fs_body = "12.5px" if is_mobile else "12px"

    if not rank_item or rank_item.get("best_code") == "N" or rank_item.get("best_total", 0) == 0:
        return f"""
        <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, naver_blog=naver_blog)}">
            <tr>
                <td bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                    <div style="font-size:{fs_sub}; color:{p['hdr_tag']}; font-weight:800;">🔀 CROSS-VALIDATION · 과거 배당 순위 vs AI 시뮬레이션</div>
                    <div style="font-size:15.5px; font-weight:800; color:{p['hdr_fg']}; margin-top:2px;">모델 교차 검증 결과</div>
                </td>
            </tr>
            <tr>
                <td bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:12px 14px; font-size:{fs_body}; color:{p['sub']}; text-align:left; line-height:1.7; word-break:keep-all;">
                    ⚪ 현재 이 경기의 배당 구간과 일치하는 과거 동일배당 표본이 없어, <b>AI 전력·부상 시뮬레이션(홈 {sim['hw_pct']}% · 무 {sim['dr_pct']}% · 원정 {sim['aw_pct']}%)</b>을 단독 참고하시기 바랍니다.
                </td>
            </tr>
        </table>
        """

    code = rank_item["best_code"]
    rk = rank_item["rank"]
    tot_rk = rank_item["total_ranked"]
    hist_prob = float(rank_item["best_prob"])
    hits = int(rank_item["best_hits"])
    tot = int(rank_item["best_total"])
    adj_sc = rank_item["best_adj"]
    ou_l = rank_item.get("ou_line", prev["ou_line"])
    bm_cnt = rank_item.get("active_bm_cnt", 11)
    is_small = (tot < 5) or (not rank_item.get("qualified", True))
    small_badge = " (소표본)" if is_small else ""
    qual_txt = " · 소표본 주의" if is_small else ""

    # 동일 항목 기준 AI 시뮬레이션 확률 매칭
    if code == "H":
        item_name = f"🏠 {hm} 승"
        sim_prob = float(sim["hw_pct"])
        ai_top = max([("H", sim["hw_pct"]), ("D", sim["dr_pct"]), ("A", sim["aw_pct"])], key=lambda x: x[1])[0]
    elif code == "D":
        item_name = "⚖️ 무승부"
        sim_prob = float(sim["dr_pct"])
        ai_top = max([("H", sim["hw_pct"]), ("D", sim["dr_pct"]), ("A", sim["aw_pct"])], key=lambda x: x[1])[0]
    elif code == "A":
        item_name = f"🚗 {aw} 승"
        sim_prob = float(sim["aw_pct"])
        ai_top = max([("H", sim["hw_pct"]), ("D", sim["dr_pct"]), ("A", sim["aw_pct"])], key=lambda x: x[1])[0]
    elif code == "OV":
        item_name = f"📈 {ou_l} 오버"
        sim_prob = float(sim["ov_pct"])
        ai_top = "OV" if sim["ov_pct"] >= 50.0 else "UN"
    else:
        item_name = f"📉 {ou_l} 언더"
        sim_prob = round(100.0 - float(sim["ov_pct"]), 1)
        ai_top = "OV" if sim["ov_pct"] >= 50.0 else "UN"

    gap = round(sim_prob - hist_prob, 1)
    abs_gap = abs(gap)
    same_dir = (ai_top == code)

    # 방향 일치/불일치 문구 충돌 완전 해소
    if same_dir and abs_gap <= 10.0:
        verdict_txt = f"🟢 방향 일치 · 수치 근접{small_badge} (간극 {gap:+.1f}%p)"
        verdict_col = p["green"]
        verdict_desc = "과거 배당 통계와 현재 전력·부상 시뮬레이션이 같은 방향·유사한 확률로 수렴합니다."
    elif same_dir:
        verdict_txt = f"🟡 방향 일치 · 확률 간극 주의{small_badge} (간극 {gap:+.1f}%p)"
        verdict_col = p["gold"]
        verdict_desc = "두 모델이 가리키는 방향은 같으나, 표본 크기 또는 당일 결장·전력 변수로 확률 폭에 차이가 발생했습니다."
    else:
        verdict_txt = f"🔴 방향 불일치 · 간극 주의{small_badge} (간극 {gap:+.1f}%p)"
        verdict_col = p["red"]
        verdict_desc = "과거 배당 패턴과 현재 경기력·결장 시뮬레이션이 서로 다른 방향을 가리키고 있어 신중한 해석이 필요합니다."

    small_lead_html = (
        f"<b style='color:{p['gold']};'>⚠️ 소표본 주의 ({tot}건):</b> "
        f"과거 동일배당 표본이 5건 미만으로 적어 과거 통계 비중을 낮게 보시고, AI 전력·결장 시뮬레이션을 중심으로 참고하세요.<br>"
        if is_small else ""
    )

    h_drop = float(sim["h_inj"].get("atk_drop_pct", 0.0))
    a_drop = float(sim["a_inj"].get("atk_drop_pct", 0.0))
    h_cnt = int(sim["h_inj"].get("count", 0))
    a_cnt = int(sim["a_inj"].get("count", 0))
    if h_drop >= 10.0 or a_drop >= 10.0:
        cause_txt = f"결장자 공백 반영 (홈 {h_cnt}명 -{h_drop}% · 원정 {a_cnt}명 -{a_drop}%)"
    elif abs(float(prev["h_avg"]) - float(prev["a_avg"])) >= 8.0:
        cause_txt = f"양 팀 6각형 전력 격차 반영 ({hm} {prev['h_avg']}점 vs {aw} {prev['a_avg']}점)"
    else:
        cause_txt = "과거 배당 평균 분포 대비 올 시즌 양 팀 xG·득실 효율 차이 반영"

    pad_v = "10px 5px" if is_mobile else "12px 10px"
    num_sz = "18px" if is_mobile else "21px"

    return f"""
    <table width="100%" cellpadding="0" cellspacing="0" style="{_tbl_style(p, max_w=max_w, accent=True, naver_blog=naver_blog)}">
        <tr>
            <td colspan="3" bgcolor="{p['hdr_bg']}" style="background-color:{p['hdr_bg']}; padding:12px 14px; text-align:left; border-bottom:1px solid {p['bd_str']};">
                <div style="font-size:{fs_sub}; color:{p['hdr_tag']}; font-weight:800;">🔀 MODEL CROSS-VALIDATION · 당일 전경기 순위 연동</div>
                <div style="font-size:15.5px; font-weight:900; color:{p['hdr_fg']}; margin-top:2px; word-break:keep-all;">
                    과거 배당 통계 순위: <span style="color:{p['gold']};">전체 {tot_rk}경기 중 {rk}위</span>
                    <span style="font-size:{fs_sub}; color:{p['hdr_sub']}; font-weight:600;">(신뢰도 {adj_sc}점{qual_txt})</span>
                </div>
                <div style="font-size:12.5px; font-weight:800; color:{verdict_col}; margin-top:5px; word-break:keep-all;">{verdict_txt}</div>
            </td>
        </tr>
        <tr>
            <td width="34%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:{pad_v}; text-align:center; border-right:1px solid {p['bd']}; border-bottom:1px solid {p['bd']};">
                <div style="font-size:{fs_sub}; color:{p['sub']}; font-weight:700;">📊 과거 배당 통계</div>
                <div style="font-size:{num_sz}; font-weight:900; color:{p['blue']}; margin-top:2px;">{hist_prob:.1f}%</div>
                <div style="font-size:{fs_sub}; color:{p['sub']};">{item_name} ({hits}/{tot}건)</div>
            </td>
            <td width="33%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:{pad_v}; text-align:center; border-right:1px solid {p['bd']}; border-bottom:1px solid {p['bd']};">
                <div style="font-size:{fs_sub}; color:{p['sub']}; font-weight:700;">🤖 AI 데이터 시뮬</div>
                <div style="font-size:{num_sz}; font-weight:900; color:{p['txt']}; margin-top:2px;">{sim_prob:.1f}%</div>
                <div style="font-size:{fs_sub}; color:{p['sub']};">부상반영 10,000회</div>
            </td>
            <td width="33%" bgcolor="{p['row1']}" style="background-color:{p['row1']}; padding:{pad_v}; text-align:center; border-bottom:1px solid {p['bd']};">
                <div style="font-size:{fs_sub}; color:{p['sub']}; font-weight:700;">📐 모델 간극 (Gap)</div>
                <div style="font-size:{num_sz}; font-weight:900; color:{verdict_col}; margin-top:2px;">{gap:+.1f}%p</div>
                <div style="font-size:{fs_sub}; color:{p['sub']};">{'방향 일치' if same_dir else '방향 불일치'}</div>
            </td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="{p['row2']}" style="background-color:{p['row2']}; padding:10px 14px; font-size:{fs_body}; color:{p['body']}; line-height:1.8; text-align:left; word-break:keep-all;">
                {small_lead_html}
                <b style="color:{p['txt']};">• 교차 해석:</b> {verdict_desc}<br>
                <b style="color:{p['txt']};">• 주요 원인:</b> {cause_txt} <span style="color:{p['sub']};">({bm_cnt}개사 배당 통계 대조)</span><br>
                <span style="font-size:{fs_sub}; color:{p['sub']};">※ 특정 결과를 권유하지 않으며, 과거 배당 통계와 AI 전력 분석의 일치·간극 데이터만 객관적으로 제공합니다.</span>
            </td>
        </tr>
    </table>
    """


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
    hide_ov_names=True,
):
    """체크된 10개 파트 + 플랫폼(네이버 카페/블로그/구글) + 화면폭(모바일/PC)에 맞춰 HTML 조립"""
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
    rank_item = bundle.get("rank_item")
    so_rows = bundle.get("so_rows", [])
    h_inj_split = bundle.get("h_inj_split", ([], []))
    a_inj_split = bundle.get("a_inj_split", ([], []))
    h_avg_t4 = bundle.get("h_avg_t4")
    a_avg_t4 = bundle.get("a_avg_t4")
    h2h_bundle = bundle.get("h2h_bundle")
    h_rpt = bundle.get("h_rpt")
    a_rpt = bundle.get("a_rpt")
    sn_lbl = bundle.get("season", "전체")

    blocks = []

    # 📱 모바일 최적화형 전용 초슬림 1줄 상단 바
    if is_mobile:
        blocks.append(_build_mobile_notice_block(theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))

    # ① 1장 핵심 요약 & 컨센서스
    if sel_parts["exec"]:
        if use_compact:
            blocks.append(_generate_compact_exec_html(prev, sim, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            blocks.append(generate_naver_executive_summary_card(prev, sim, theme_mode=eff_theme, include_disclaimer=False))

    # ② 모델 교차 검증 (과거 배당 통계 당일 순위 vs AI 데이터 시뮬레이션 간극)
    if sel_parts["crossval"]:
        blocks.append(
            _generate_cross_validation_card_html(
                prev, sim, rank_item,
                theme_mode=eff_theme, max_w=max_w,
                naver_blog=is_naver_blog, is_mobile=is_mobile,
            )
        )

    # ③ 동일배당(±0.03) 승무패 + 핸디캡 + 언오버 표
    if sel_parts["sameodds"]:
        blocks.append(
            _generate_same_odds_table_html(
                so_rows, prev["hc_line"], prev["ou_line"],
                tol=SAME_ODDS_TOL, theme_mode=eff_theme, max_w=max_w,
                naver_blog=is_naver_blog, is_mobile=is_mobile,
                hide_ov_names=hide_ov_names,
            )
        )

    # ④ 1:1 매치 프리뷰
    if sel_parts["preview"]:
        if use_compact:
            blocks.append(_generate_compact_preview_html(prev, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            p_html = generate_naver_matchup_preview_infographic(prev, theme_mode=eff_theme, cafe_mode=cafe_mode_flag, include_disclaimer=False)
            blocks.append(_strip_all_disclaimers(p_html))

    # ⑤ 부상자 반영 10,000회 시뮬레이션
    if sel_parts["sim"]:
        if use_compact:
            blocks.append(_generate_compact_sim_html(prev, sim, theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog))
        else:
            s_html = generate_naver_simulation_infographic(prev, sim, theme_mode=eff_theme, include_disclaimer=False)
            blocks.append(_strip_all_disclaimers(s_html))

    # ⑥ 결장 확정 vs 결장 의심(GTD) 상세 명단
    if sel_parts["injury"]:
        blocks.append(
            _generate_injury_detail_card_html(
                prev["home"], prev["away"], h_inj_split, a_inj_split,
                theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog, is_mobile=is_mobile,
            )
        )

    # ⑦ 오늘 설정 배당대 맞춤 전적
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

    # ⑧ 역대 맞대결(H2H) & 올 시즌 1차전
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

    # ⑨ 팀별 세부 경기내용 평균 (4번 탭: 7대 지표 · 포메이션 · 전후반 득점)
    if sel_parts["teamavg"] and (h_avg_t4 or a_avg_t4):
        blocks.append(
            _generate_team_avg_stats_card_html(
                h_avg_t4, a_avg_t4, prev["league"], prev["date"],
                theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog, is_mobile=is_mobile,
            )
        )

    # ⑩ 홈/원정 팀 상세 스카우팅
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

    if not blocks or (is_mobile and len(blocks) == 1):
        return "", eff_theme

    # 하단 면책 조항 1회만 부착
    if inc_disc:
        blocks.append(_build_disclaimer_block(theme_mode=eff_theme, max_w=max_w, naver_blog=is_naver_blog, is_mobile=is_mobile))

    # 공개본 최종 보정 (+EV/우세 중립화 + PC 홈/원정 (N전) nowrap)
    joined_html = "\n<br>\n".join(blocks)
    return _polish_public_html(joined_html), eff_theme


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
    """[8번 탭 신규 메뉴] 라운드스캔 경기 1개 선택 -> 10개 파트(교차검증 포함) 올인원 리포트 빌더"""
    from tabs.tab7_top20 import compute_round_odds_ranking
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

    st.markdown("### 📦 올인원 경기 리포트 (라운드스캔 1경기 → 10개 전체 파트 & 모델 교차 검증 통합)")
    st.caption("3·4·5·7·8번 탭과 부상자 명단까지 한 곳에 모아 중복 면책조항 없이 한 번에 복사합니다. 당일 과거 배당 순위와 AI 시뮬레이션 간극도 자동 비교됩니다.")

    if st.button("📡 '라운드스캔' 시트 경기 목록 불러오기", type="primary", use_container_width=True, key="btn_aio_load_rs"):
        with st.spinner("라운드스캔 경기 목록과 당일 전경기 과거 배당 순위를 불러오는 중입니다..."):
            fixtures, rs_cols = _load_round_scan_fixtures(spreadsheet_id, overseas_bookmakers)
            if not fixtures:
                st.warning(f"⚠️ '라운드스캔' 시트에 등록된 경기가 없습니다. (감지 컬럼: {rs_cols or '없음'})")
                st.session_state.pop("t8_aio_fixtures", None)
                st.session_state.pop("t8_aio_rank_map", None)
            else:
                all_bms = ["배트맨"] + [b for b in overseas_bookmakers if b != "배트맨"]
                ranked_all, _, _ = compute_round_odds_ranking(
                    spreadsheet_id, all_bms, overseas_bookmakers,
                    tol=SAME_ODDS_TOL, min_match_cnt=5, default_ou=2.5,
                )
                rank_map = {(x["home"], x["away"]): x for x in ranked_all}
                st.session_state["t8_aio_fixtures"] = fixtures
                st.session_state["t8_aio_rank_map"] = rank_map
                st.success(f"✅ 총 {len(fixtures)}경기 및 당일 전경기 배당 순위 연동 완료! 아래에서 경기를 선택하세요.")

    fixtures = st.session_state.get("t8_aio_fixtures", [])
    if not fixtures:
        st.info("💡 위 버튼을 눌러 '라운드스캔' 시트 경기를 먼저 불러와 주세요.")
        return

    rank_map = st.session_state.get("t8_aio_rank_map", {})
    match_labels = []
    for i, fx_i in enumerate(fixtures):
        rk_o = rank_map.get((fx_i["home"], fx_i["away"]))
        rk_tag = f" [배당 {rk_o['rank']}/{rk_o['total_ranked']}위]" if rk_o else ""
        match_labels.append(
            f"#{i+1}{rk_tag} [{fx_i.get('league') or '-'}] {fx_i['home']} vs {fx_i['away']} "
            f"(배트맨 {fx_i['bm_h']:.2f}/{fx_i['bm_d']:.2f}/{fx_i['bm_a']:.2f} · 핸디 {format_hc_label(fx_i['hc_line'])} · 언오버 {fx_i['ou_line']})"
        )

    sel_idx = st.selectbox(
        "⚽ 올인원 리포트를 작성할 경기 선택",
        range(len(match_labels)),
        format_func=lambda i: match_labels[i],
        key="aio_sel_match_idx",
    )
    fx = fixtures[sel_idx]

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
            "📱 모바일 최적화형 (480px · 핵심 요약 + 초슬림 PC 안내)",
            "💻 PC 표준형 (820px · 10개 파트 전체 풀버전)",
        ],
        index=1,
        key="aio_layout_mode",
    )

    hide_ov_names = st.checkbox(
        "🔒 해외 개별 업체명 숨기기 (공개용 권장 · 체크 시 '배트맨 + 해외 통합 합산' 2줄만 표기)",
        value=True,
        key="aio_hide_ov_names",
    )

    st.markdown("##### ☑️ 포함할 분석 파트 선택 (10개 전체 파트 자유 조합)")
    pr1, pr2, _ = st.columns([1.2, 1.2, 1.7])
    if pr1.button("⚡ 모바일 1분 추천 조합", use_container_width=True, key="btn_aio_preset_fast"):
        st.session_state["aio_chk_exec"] = True
        st.session_state["aio_chk_crossval"] = True
        st.session_state["aio_chk_sameodds"] = True
        st.session_state["aio_chk_preview"] = False
        st.session_state["aio_chk_sim"] = True
        st.session_state["aio_chk_injury"] = True
        st.session_state["aio_chk_oddsband"] = False
        st.session_state["aio_chk_h2h"] = True
        st.session_state["aio_chk_teamavg"] = False
        st.session_state["aio_chk_scout"] = False
        st.rerun()
    if pr2.button("📦 10개 전체 선택 (PC 풀버전)", use_container_width=True, key="btn_aio_preset_all"):
        for k in ["exec", "crossval", "sameodds", "preview", "sim", "injury", "oddsband", "h2h", "teamavg", "scout"]:
            st.session_state[f"aio_chk_{k}"] = True
        st.rerun()

    k1, k2, k3 = st.columns(3)
    chk_exec = k1.checkbox("① ⚡ 1장 핵심 요약", value=True, key="aio_chk_exec")
    chk_crossval = k2.checkbox("② 🔀 모델 교차 검증 (순위·간극)", value=True, key="aio_chk_crossval")
    chk_sameodds = k3.checkbox("③ 🎯 동일배당(승무패·핸디·오버)", value=True, key="aio_chk_sameodds")

    k4, k5, k6 = st.columns(3)
    chk_preview = k4.checkbox("④ ⚔️ 1:1 매치 프리뷰", value=True, key="aio_chk_preview")
    chk_sim = k5.checkbox("⑤ 🎮 부상자 10,000회 시뮬", value=True, key="aio_chk_sim")
    chk_injury = k6.checkbox("⑥ 🚑 결장 확정·의심(GTD) 명단", value=True, key="aio_chk_injury")

    k7, k8, k9 = st.columns(3)
    chk_oddsband = k7.checkbox("⑦ 📊 오늘 배당대 맞춤 전적", value=True, key="aio_chk_oddsband")
    chk_h2h = k8.checkbox("⑧ 🔄 역대 맞대결 & 1차전", value=True, key="aio_chk_h2h")
    chk_teamavg = k9.checkbox("⑨ 📈 팀별 세부 경기내용 평균(4번탭)", value=True, key="aio_chk_teamavg")

    chk_scout = st.checkbox("⑩ 📋 양 팀 종합 스카우팅 (상세)", value=True, key="aio_chk_scout")

    with st.expander("⚙️ ⑦ 배당대 맞춤 전적 세부 설정 (기본 ±0.05 · 역대 누적)", expanded=False):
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

    if st.button(f"🚀 [{fx['home']} vs {fx['away']}] 10개 파트 올인원 리포트 생성하기", type="primary", use_container_width=True, key="btn_aio_generate"):
        with st.spinner(f"[{fx['home']} vs {fx['away']}] 10개 전체 파트 + 당일 배당 순위 교차 검증을 생성 중입니다..."):
            bm_lookup, ov_lookup = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
            logo_map = _load_drive_logo_map(LOGO_FOLDER_ID)
            df_inj = _load_injury_sheet_cached()

            lg_lbl = fx.get("league") or sel_league
            dt_lbl = fx.get("date") or "-"
            bm_h, bm_d, bm_a = float(fx.get("bm_h", 0.0)), float(fx.get("bm_d", 0.0)), float(fx.get("bm_a", 0.0))
            ov_dict = fx.get("ov_odds_dict", {})
            hc_l, ou_l = float(fx.get("hc_line", -1.0)), float(fx.get("ou_line", 2.5))

            cur_rank_map = st.session_state.get("t8_aio_rank_map")
            if not cur_rank_map:
                all_bms = ["배트맨"] + [b for b in overseas_bookmakers if b != "배트맨"]
                ranked_all, _, _ = compute_round_odds_ranking(
                    spreadsheet_id, all_bms, overseas_bookmakers,
                    tol=SAME_ODDS_TOL, min_match_cnt=5, default_ou=2.5,
                )
                cur_rank_map = {(x["home"], x["away"]): x for x in ranked_all}
                st.session_state["t8_aio_rank_map"] = cur_rank_map
            rank_item = cur_rank_map.get((fx["home"], fx["away"]))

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

            h_inj_split = _extract_team_injury_split(df_inj, fx["home"], sel_season)
            a_inj_split = _extract_team_injury_split(df_inj, fx["away"], sel_season)

            so_rows = _build_same_odds_rows(
                spreadsheet_id, overseas_bookmakers,
                (prev_data["bm_h"], prev_data["bm_d"], prev_data["bm_a"]),
                ov_dict, hc_l, ou_l, df_stats, tol=SAME_ODDS_TOL,
            )

            latest_sn = sel_season
            if latest_sn == "전체" and "시즌" in df_stats.columns:
                sns = sorted(df_stats["시즌"].dropna().astype(str).str.strip().unique().tolist(), reverse=True)
                if sns:
                    latest_sn = sns[0]
            h2h_bundle = _compute_h2h_pair_bundle(df_stats, fx["home"], fx["away"], target_season=latest_sn, target_league=lg_lbl)
            if h2h_bundle:
                h2h_bundle["flat"]["리그"] = lg_lbl

            h_avg_t4 = _compute_team_avg_stats_t4(df_filtered, fx["home"], sel_season, lg_lbl)
            a_avg_t4 = _compute_team_avg_stats_t4(df_filtered, fx["away"], sel_season, lg_lbl)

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

            st.session_state["t8_aio_bundle_v3"] = {
                "fx": fx, "season": sel_season, "prev": prev_data, "sim": sim_data,
                "rank_item": rank_item,
                "so_rows": so_rows, "h_inj_split": h_inj_split, "a_inj_split": a_inj_split,
                "h_avg_t4": h_avg_t4, "a_avg_t4": a_avg_t4,
                "h2h_bundle": h2h_bundle, "h_rpt": h_rpt, "a_rpt": a_rpt,
            }

    bundle = st.session_state.get("t8_aio_bundle_v3")
    if bundle and bundle["fx"]["home"] == fx["home"] and bundle["fx"]["away"] == fx["away"]:
        sel_parts = {
            "exec": chk_exec, "crossval": chk_crossval, "sameodds": chk_sameodds,
            "preview": chk_preview, "sim": chk_sim, "injury": chk_injury,
            "oddsband": chk_oddsband, "h2h": chk_h2h, "teamavg": chk_teamavg, "scout": chk_scout,
        }
        cnt_sel = sum(1 for v in sel_parts.values() if v)
        if cnt_sel == 0:
            st.warning("⚠️ 포함할 분석 파트를 1개 이상 체크해 주세요.")
            return

        bm_lookup, _ = _build_odds_lookups_cached(spreadsheet_id, tuple(overseas_bookmakers))
        final_html, eff_theme = _assemble_all_in_one_html(
            bundle, sel_parts, platform_mode, layout_mode, theme_mode, inc_disc,
            ob_cfg, df_stats, df_filtered, bm_lookup,
            hide_ov_names=hide_ov_names,
        )

        st.success(
            f"✅ **{fx['home']} vs {fx['away']}** 올인원 리포트 준비 완료! "
            f"({cnt_sel}/10개 파트 통합 · {platform_mode.split('(')[0].strip()} · {layout_mode.split('(')[0].strip()} · 면책조항 중복 0건)"
        )
        est_h = min(3400, 540 + cnt_sel * 320)
        render_clipboard_component(
            final_html,
            f"t8_aio_v4_{fx['home']}_{fx['away']}_{cnt_sel}_{eff_theme}_{layout_mode[:2]}_{platform_mode[:2]}_{int(inc_disc)}_{int(hide_ov_names)}",
            height=est_h,
            include_disclaimer=inc_disc,
            theme_mode=eff_theme,
        )
# ==================== PART 3 끝 ====================
