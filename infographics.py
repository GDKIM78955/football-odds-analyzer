import math
import json
import streamlit as str_st
import streamlit.components.v1 as components


def _lcm(a, b):
    a, b = max(1, int(a)), max(1, int(b))
    return abs(a * b) // math.gcd(a, b)


def _disclaimer_tr(colspan, theme_mode="light"):
    """단일 테이블 맨 하단에 일체형으로 붙는 합법 안내 및 법적 면책 조항 행"""
    is_dark = (theme_mode == "dark")
    bg = "#0f172a" if is_dark else "#f8fafc"
    bd = "#334155" if is_dark else "#cbd5e1"
    title_fg = "#fbbf24" if is_dark else "#0f172a"
    body_fg = "#94a3b8" if is_dark else "#475569"
    return f"""
        <tr>
            <td colspan="{colspan}" bgcolor="{bg}" style="background-color: {bg}; padding: 12px 16px; border: 1px solid {bd}; font-size: 11.5px; color: {body_fg}; line-height: 1.75; text-align: left;">
                <div style="font-weight: 800; color: {title_fg}; margin-bottom: 4px;">⚖️ 이용 안내 및 법적 면책 조항</div>
• 본 분석실은 대한민국 합법 스포츠토토(배트맨) 대상 경기만을 분석하며, 건전한 스포츠 분석 정보 제공을 목적으로 운영됩니다.<br>
• 본 데이터는 AI 자동화 시스템을 통해 수집·기록되므로 일부 세부 수치에 미세한 오차가 발생할 수 있으나, 전체적인 분석 흐름과 통계 결과에는 큰 영향을 미치지 않습니다.<br>
• 제공되는 모든 통계 및 AI 시뮬레이션 지표는 과거 데이터와 해외 배당 흐름을 기반으로 한 순수 참고용 통계 자료입니다.<br>
• 스포츠 경기 특성상 돌발 변수(부상, 판정, 기후, 전술 변화 등)가 존재하므로 특정 결과의 적중을 확정하거나 보장하지 않습니다.<br>
• 본 자료를 바탕으로 행해진 모든 구매 및 판단에 대한 최종 책임은 이용자 본인에게 귀속되며, 채널 운영자는 일체의 민·형사상 손해배상 책임을 부담하지 않습니다.
            </td>
        </tr>
    """


def build_disclaimer_table(theme_mode="dark"):
    is_dark = (theme_mode == "dark")
    bg = "#0f172a" if is_dark else "#f8fafc"
    bd = "#334155" if is_dark else "#cbd5e1"
    return f"""
<table width="100%" cellpadding="0" cellspacing="0" style="font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; width: 100%; max-width: 820px; margin: 10px auto 0 auto; border-collapse: collapse; border: 1px solid {bd}; background-color: {bg};">
    {_disclaimer_tr(1, theme_mode=theme_mode)}
</table>
"""


DEFAULT_DISCLAIMER_HTML = build_disclaimer_table("light")


# =========================================================
# 🌟 네이버 블로그/카페 원클릭 복사 렌더러 컴포넌트 (면책 조항 ON/OFF 선택 지원)
# =========================================================
def render_clipboard_component(html_content, component_id, height=520, include_disclaimer=True, theme_mode="light"):
    if include_disclaimer and ("이용 안내 및 법적 면책 조항" not in str(html_content)):
        html_content = f"{html_content}\n{build_disclaimer_table(theme_mode)}"

    escaped_html = json.dumps(html_content)
    preview_bg = "#020617" if theme_mode == "dark" else "#ffffff"
    wrapper_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <style>
            body {{
                margin: 0;
                padding: 10px;
                font-family: 'Malgun Gothic', sans-serif;
                background-color: transparent;
            }}
            .copy-btn {{
                width: 100%;
                background-color: #03c75a;
                color: #ffffff;
                font-size: 15px;
                font-weight: bold;
                padding: 12px;
                border: none;
                border-radius: 8px;
                cursor: pointer;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 12px;
            }}
            .copy-btn:hover {{
                background-color: #02b150;
            }}
            .preview-box {{
                background-color: {preview_bg};
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 12px;
                overflow-x: auto;
            }}
        </style>
    </head>
    <body>
        <button class="copy-btn" onclick="copyHtmlToClipboard()">
            📋 [네이버 블로그/카페 서식 원클릭 복사하기] (클릭 후 Ctrl+V)
        </button>
        <div class="preview-box">
            {html_content}
        </div>

        <script>
            function copyHtmlToClipboard() {{
                const htmlData = {escaped_html};
                const blobHtml = new Blob([htmlData], {{ type: 'text/html' }});
                const blobText = new Blob([htmlData.replace(/<[^>]*>?/gm, '')], {{ type: 'text/plain' }});
                const data = [new ClipboardItem({{ 'text/html': blobHtml, 'text/plain': blobText }})];

                navigator.clipboard.write(data).then(() => {{
                    alert('🎉 네이버 블로그/카페용 서식이 복사되었습니다! 글쓰기 창에서 [Ctrl + V]를 누르세요.');
                }}).catch(err => {{
                    alert('복사 권한이 제한되었습니다. 아래 미리보기 영역을 직접 드래그(Ctrl+C)해주세요.');
                }});
            }}
        </script>
    </body>
    </html>
    """
    components.html(wrapper_html, height=height, scrolling=True)


# =========================================================
# 📊 카드 1: 동일 배당 매칭 스코어 기반 (승무패 + 복수 핸디캡 + 언오버) — 6열 단일 테이블
# =========================================================
def generate_naver_odds_with_handicap_infographic(
    b_odds, overseas_name, o_odds, league_name="", home_team="", away_team="",
    match_stats=None, hc_stats_list=None, ou_stats=None, include_disclaimer=True
):
    b_h, b_d, b_a = b_odds
    o_h, o_d, o_a = o_odds

    b_payout = (1 / ((1/b_h) + (1/b_d) + (1/b_a))) * 100 if (b_h > 0 and b_d > 0 and b_a > 0) else 0.0
    o_payout = (1 / ((1/o_h) + (1/o_d) + (1/o_a))) * 100 if (o_h > 0 and o_d > 0 and o_a > 0) else 0.0

    match_cnt_total = 0
    if match_stats and match_stats.get("count", 0) > 0:
        match_cnt_total = match_stats.get("count", 0)
        p_hw = f"{match_stats.get('home_win_pct', 0.0)}%"
        p_dr = f"{match_stats.get('draw_pct', 0.0)}%"
        p_aw = f"{match_stats.get('away_win_pct', 0.0)}%"
    else:
        p_hw, p_dr, p_aw = "데이터 없음", "데이터 없음", "데이터 없음"

    lg_badge = f"<span style='background-color: #2563eb; color: #ffffff; padding: 2px 7px; border-radius: 4px; font-size: 11px; margin-right: 6px;'>{league_name}</span>" if league_name else ""

    if home_team or away_team:
        match_title = f"<div style='font-size: 19px; font-weight: bold; color: #0f172a; margin-top: 4px;'><span style='color: #dc2626;'>{home_team}</span> <span style='font-size: 14px; color: #64748b;'>VS</span> <span style='color: #2563eb;'>{away_team}</span></div>"
    else:
        match_title = f"<div style='font-size: 18px; font-weight: bold; color: #0f172a; margin-top: 4px;'>{lg_badge}동일 배당 매칭 스코어 기반 종합 분석 리포트</div>"

    html = f"""
    <table align="center" width="100%" cellpadding="0" cellspacing="0" style="width: 100%; max-width: 640px; margin: 0 auto; font-family: 'Malgun Gothic', '맑은 고딕', AppleSDGothicNeo-Regular, sans-serif; background-color: #ffffff; border: 2px solid #1e293b; border-collapse: collapse; color: #0f172a; text-align: center;">
        <tr>
            <td colspan="6" bgcolor="#ffffff" style="padding: 18px 16px 14px 16px; border-bottom: 2px solid #0f172a; text-align: center;">
                <div style="font-size: 11px; font-weight: bold; color: #64748b; letter-spacing: 1px;">MATCH STATS &amp; PROBABILITY REPORT</div>
                {match_title}
                <div style="font-size: 12px; color: #475569; margin-top: 4px;">{lg_badge}동일 배당 매칭 데이터 총 <b>{match_cnt_total}건</b> 기준 분석</div>
            </td>
        </tr>
        <tr>
            <td colspan="6" bgcolor="#f1f5f9" style="padding: 9px 14px; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                📊 [동일 배당 매칭] 실제 경기 결과 확률 분포
            </td>
        </tr>
        <tr>
            <th colspan="2" bgcolor="#f8fafc" style="padding: 8px; border: 1px solid #cbd5e1; color: #dc2626; font-size: 13px; width: 33%;">🔴 홈 승 비율</th>
            <th colspan="2" bgcolor="#f8fafc" style="padding: 8px; border: 1px solid #cbd5e1; color: #059669; font-size: 13px; width: 34%;">🟢 무승부 비율</th>
            <th colspan="2" bgcolor="#f8fafc" style="padding: 8px; border: 1px solid #cbd5e1; color: #2563eb; font-size: 13px; width: 33%;">🔵 원정 승 비율</th>
        </tr>
        <tr>
            <td colspan="2" bgcolor="#ffffff" style="padding: 10px 8px; border: 1px solid #e2e8f0; font-weight: bold; color: #dc2626; font-size: 15px;">{p_hw}</td>
            <td colspan="2" bgcolor="#ffffff" style="padding: 10px 8px; border: 1px solid #e2e8f0; font-weight: bold; color: #059669; font-size: 15px;">{p_dr}</td>
            <td colspan="2" bgcolor="#ffffff" style="padding: 10px 8px; border: 1px solid #e2e8f0; font-weight: bold; color: #2563eb; font-size: 15px;">{p_aw}</td>
        </tr>
    """

    if hc_stats_list:
        for hc_stats in hc_stats_list:
            if hc_stats.get("count", 0) > 0:
                line = hc_stats.get("line", -1.0)
                cnt = hc_stats.get("count", 0)
                hw_p = hc_stats.get("home_win_pct", 0.0)
                hd_p = hc_stats.get("draw_pct", 0.0)
                aw_p = hc_stats.get("away_win_pct", 0.0)
                hw_cnt = hc_stats.get("home_win_cnt", 0)
                hd_cnt = hc_stats.get("draw_cnt", 0)
                aw_cnt = hc_stats.get("away_win_cnt", 0)
                line_str = f"+{line}" if line > 0 else str(line)

                html += f"""
        <tr>
            <td colspan="6" bgcolor="#f1f5f9" style="padding: 9px 14px; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                🎯 [동일 배당 매칭 스코어 기반 핸디캡 ({line_str})] 적중 확률 (총 {cnt}건)
            </td>
        </tr>
        <tr>
            <th colspan="2" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #dc2626; font-size: 13px;">🔴 홈 핸디캡 승</th>
            <th colspan="2" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #059669; font-size: 13px;">🟢 핸디캡 무승부</th>
            <th colspan="2" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #2563eb; font-size: 13px;">🔵 원정 핸디캡 승</th>
        </tr>
        <tr>
            <td colspan="2" bgcolor="#ffffff" style="padding: 9px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #dc2626; font-size: 14px;">{hw_p}% ({hw_cnt}회)</td>
            <td colspan="2" bgcolor="#ffffff" style="padding: 9px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #059669; font-size: 14px;">{hd_p}% ({hd_cnt}회)</td>
            <td colspan="2" bgcolor="#ffffff" style="padding: 9px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #2563eb; font-size: 14px;">{aw_p}% ({aw_cnt}회)</td>
        </tr>
                """

    if ou_stats and ou_stats.get("count", 0) > 0:
        line = ou_stats.get("line", 2.5)
        cnt = ou_stats.get("count", 0)
        ov_p = ou_stats.get("over_pct", 0.0)
        un_p = ou_stats.get("under_pct", 0.0)
        ov_cnt = ou_stats.get("over_cnt", 0)
        un_cnt = ou_stats.get("under_cnt", 0)
        html += f"""
        <tr>
            <td colspan="6" bgcolor="#f1f5f9" style="padding: 9px 14px; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                ⚡ [동일 배당 매칭 스코어 기반 언오버 ({line})] 적중 확률 (총 {cnt}건)
            </td>
        </tr>
        <tr>
            <th colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #d97706; font-size: 13px; width: 50%;">🟠 언더 (Under) 확률</th>
            <th colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #059669; font-size: 13px; width: 50%;">🟢 오버 (Over) 확률</th>
        </tr>
        <tr>
            <td colspan="3" bgcolor="#ffffff" style="padding: 9px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #d97706; font-size: 14px;">{un_p}% ({un_cnt}회)</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 9px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #059669; font-size: 14px;">{ov_p}% ({ov_cnt}회)</td>
        </tr>
        """

    disc_html = _disclaimer_tr(6, "light") if include_disclaimer else ""
    html += f"""
        <tr>
            <td colspan="6" bgcolor="#f1f5f9" style="padding: 10px; border-top: 1px solid #cbd5e1; font-size: 12px; color: #334155; text-align: center;">
                💰 환급률: <b>배트맨 {round(b_payout, 2)}%</b> / <b>{overseas_name} {round(o_payout, 2)}%</b>
            </td>
        </tr>
        {disc_html}
    </table>
    """
    return html


# =========================================================
# 📊 카드 2: 배당 편차 및 단순 배당 비교 인포그래픽 — 12열 단일 테이블
# =========================================================
def generate_naver_odds_infographic(b_odds, overseas_name, o_odds, league_name="", home_team="", away_team="", include_disclaimer=True):
    b_h, b_d, b_a = b_odds
    o_h, o_d, o_a = o_odds

    if b_h > 0 and b_d > 0 and b_a > 0:
        b_inv = (1/b_h) + (1/b_d) + (1/b_a)
        b_payout = (1 / b_inv) * 100
        b_prob_h = ((1/b_h) / b_inv) * 100
        b_prob_d = ((1/b_d) / b_inv) * 100
        b_prob_a = ((1/b_a) / b_inv) * 100
    else:
        b_payout, b_prob_h, b_prob_d, b_prob_a = 0.0, 33.3, 33.3, 33.4

    if o_h > 0 and o_d > 0 and o_a > 0:
        o_inv = (1/o_h) + (1/o_d) + (1/o_a)
        o_payout = (1 / o_inv) * 100
    else:
        o_payout = 0.0

    diff_h = round(b_h - o_h, 2) if (b_h > 0 and o_h > 0) else 0.0
    diff_d = round(b_d - o_d, 2) if (b_d > 0 and o_d > 0) else 0.0
    diff_a = round(b_a - o_a, 2) if (b_a > 0 and o_a > 0) else 0.0

    diff_h_str = f"+{diff_h}" if diff_h > 0 else f"{diff_h}"
    diff_d_str = f"+{diff_d}" if diff_d > 0 else f"{diff_d}"
    diff_a_str = f"+{diff_a}" if diff_a > 0 else f"{diff_a}"

    lg_badge = f"<span style='background-color: #2563eb; color: #ffffff; padding: 2px 7px; border-radius: 4px; font-size: 11px; margin-right: 6px;'>{league_name}</span>" if league_name else ""

    if home_team or away_team:
        match_title = f"<div style='font-size: 19px; font-weight: bold; color: #0f172a; margin-top: 4px;'><span style='color: #dc2626;'>{home_team}</span> <span style='font-size: 14px; color: #64748b;'>VS</span> <span style='color: #2563eb;'>{away_team}</span></div>"
    else:
        match_title = f"<div style='font-size: 18px; font-weight: bold; color: #0f172a; margin-top: 4px;'>{lg_badge}배당 편차 및 단순 배당 비교 리포트</div>"

    h_col_name = f"홈 ({home_team})" if home_team else "홈 승 (Home)"
    a_col_name = f"원정 ({away_team})" if away_team else "원정승 (Away)"
    disc_html = _disclaimer_tr(12, "light") if include_disclaimer else ""

    html = f"""
    <table align="center" width="100%" cellpadding="0" cellspacing="0" style="width: 100%; max-width: 640px; margin: 0 auto; font-family: 'Malgun Gothic', '맑은 고딕', AppleSDGothicNeo-Regular, sans-serif; background-color: #ffffff; border: 2px solid #1e293b; border-collapse: collapse; color: #0f172a; text-align: center;">
        <tr>
            <td colspan="12" bgcolor="#ffffff" style="padding: 18px 16px 14px 16px; border-bottom: 2px solid #0f172a; text-align: center;">
                <div style="font-size: 11px; font-weight: bold; color: #64748b; letter-spacing: 1px;">ODDS COMPARISON REPORT</div>
                {match_title}
                <div style="font-size: 12px; color: #475569; margin-top: 4px;">{lg_badge}기준: <b>배트맨</b> vs <b>{overseas_name.upper()}</b></div>
            </td>
        </tr>
        <tr>
            <td colspan="12" bgcolor="#f1f5f9" style="padding: 9px 14px; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                📊 배당률 기반 내재 확률 분포
            </td>
        </tr>
        <tr>
            <th colspan="4" bgcolor="#f8fafc" style="padding: 8px; border: 1px solid #cbd5e1; color: #dc2626; font-size: 13px;">🔴 홈 승 내재확률</th>
            <th colspan="4" bgcolor="#f8fafc" style="padding: 8px; border: 1px solid #cbd5e1; color: #059669; font-size: 13px;">🟢 무승부 내재확률</th>
            <th colspan="4" bgcolor="#f8fafc" style="padding: 8px; border: 1px solid #cbd5e1; color: #2563eb; font-size: 13px;">🔵 원정승 내재확률</th>
        </tr>
        <tr>
            <td colspan="4" bgcolor="#ffffff" style="padding: 9px 8px; border: 1px solid #e2e8f0; font-weight: bold; color: #dc2626; font-size: 15px;">{round(b_prob_h, 1)}%</td>
            <td colspan="4" bgcolor="#ffffff" style="padding: 9px 8px; border: 1px solid #e2e8f0; font-weight: bold; color: #059669; font-size: 15px;">{round(b_prob_d, 1)}%</td>
            <td colspan="4" bgcolor="#ffffff" style="padding: 9px 8px; border: 1px solid #e2e8f0; font-weight: bold; color: #2563eb; font-size: 15px;">{round(b_prob_a, 1)}%</td>
        </tr>
        <tr>
            <td colspan="12" bgcolor="#f1f5f9" style="padding: 9px 14px; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                ⚽ [일반 승무패] 배당 편차 비교
            </td>
        </tr>
        <tr>
            <th colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #334155; font-size: 13px;">구 분</th>
            <th colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #dc2626; font-size: 13px;">{h_col_name}</th>
            <th colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #059669; font-size: 13px;">무승부 (Draw)</th>
            <th colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #cbd5e1; color: #2563eb; font-size: 13px;">{a_col_name}</th>
        </tr>
        <tr>
            <td colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; font-size: 13px;">배트맨 배당</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #0f172a; font-size: 13px;">{b_h}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #0f172a; font-size: 13px;">{b_d}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: #0f172a; font-size: 13px;">{b_a}</td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; font-size: 13px;">{overseas_name}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; color: #334155; font-size: 13px;">{o_h}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; color: #334155; font-size: 13px;">{o_d}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; color: #334155; font-size: 13px;">{o_a}</td>
        </tr>
        <tr>
            <td colspan="3" bgcolor="#f8fafc" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; font-size: 13px;">배당 편차</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: {'#dc2626' if diff_h < 0 else '#2563eb'}; font-size: 13px;">{diff_h_str}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: {'#dc2626' if diff_d < 0 else '#2563eb'}; font-size: 13px;">{diff_d_str}</td>
            <td colspan="3" bgcolor="#ffffff" style="padding: 8px 4px; border: 1px solid #e2e8f0; font-weight: bold; color: {'#dc2626' if diff_a < 0 else '#2563eb'}; font-size: 13px;">{diff_a_str}</td>
        </tr>
        <tr>
            <td colspan="12" bgcolor="#f1f5f9" style="padding: 10px; border-top: 1px solid #cbd5e1; font-size: 12px; color: #334155; text-align: center;">
                💰 환급률: <b>배트맨 {round(b_payout, 2)}%</b> / <b>{overseas_name} {round(o_payout, 2)}%</b> &nbsp;|&nbsp; ⚡ 오차 허용: <b>±0.03</b>
            </td>
        </tr>
        {disc_html}
    </table>
    """
    return html


# =========================================================
# 📋 단일 팀 시즌 평균 리포트 도표 생성 함수 (4번 탭용) — 단일 테이블
# =========================================================
def generate_naver_team_stats_infographic(team_name, season, league, match_count_info, df_summary, tac_df, df_goals, include_disclaimer=True):
    n_sum = len(df_summary.columns) if (df_summary is not None and not df_summary.empty) else 1
    total_cols = _lcm(n_sum, 4)

    html = f"""
    <table align="center" width="100%" cellpadding="0" cellspacing="0" style="width: 100%; max-width: 660px; margin: 0 auto; font-family: 'Malgun Gothic', '맑은 고딕', AppleSDGothicNeo-Regular, sans-serif; background-color: #ffffff; border: 2px solid #1e293b; border-collapse: collapse; color: #0f172a; text-align: center;">
        <tr>
            <td colspan="{total_cols}" bgcolor="#ffffff" style="padding: 18px 16px 14px 16px; border-bottom: 2px solid #0f172a; text-align: center;">
                <div style="font-size: 11px; font-weight: bold; color: #2563eb; letter-spacing: 1px;">TEAM PERFORMANCE STATS</div>
                <div style="font-size: 19px; font-weight: bold; color: #0f172a; margin-top: 4px;">
                    📋 [{team_name}] 시즌 지표 종합 리포트
                </div>
                <div style="font-size: 12px; color: #64748b; margin-top: 4px;">
                    시즌: <b>{season}</b> | 리그: <b>{league}</b> ({match_count_info})
                </div>
            </td>
        </tr>
    """

    if df_summary is not None and not df_summary.empty:
        cs_sum = total_cols // n_sum
        html += f"""
        <tr>
            <td colspan="{total_cols}" bgcolor="#f1f5f9" style="padding: 9px 14px; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                📊 주요 세부 경기 지표 평균
            </td>
        </tr>
        <tr>
        """
        for col in df_summary.columns:
            html += f"<th colspan='{cs_sum}' bgcolor='#f8fafc' style='background-color: #f8fafc; color: #334155; padding: 7px 3px; border: 1px solid #cbd5e1; font-size: 12px; font-weight: bold; text-align: center;'>{col}</th>"
        html += "</tr>"
        for _, r in df_summary.iterrows():
            html += "<tr>"
            for col in df_summary.columns:
                html += f"<td colspan='{cs_sum}' bgcolor='#ffffff' style='background-color: #ffffff; color: #1e293b; padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;'>{r[col]}</td>"
            html += "</tr>"

    if tac_df is not None and not tac_df.empty:
        cs_4 = total_cols // 4
        html += f"""
        <tr>
            <td colspan="{total_cols}" bgcolor="#f1f5f9" style="padding: 9px 14px; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                ♟️ 팀 전술(포메이션) 사용 비율
            </td>
        </tr>
        <tr>
            <th colspan="{cs_4}" bgcolor="#f8fafc" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #334155; font-size: 12px; text-align: center;">포메이션</th>
            <th colspan="{cs_4}" bgcolor="#f8fafc" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #334155; font-size: 12px; text-align: center;">전체 사용(비율)</th>
            <th colspan="{cs_4}" bgcolor="#f8fafc" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #dc2626; font-size: 12px; text-align: center;">홈 경기</th>
            <th colspan="{cs_4}" bgcolor="#f8fafc" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #2563eb; font-size: 12px; text-align: center;">원정 경기</th>
        </tr>
        """
        for _, r in tac_df.iterrows():
            html += f"""
        <tr>
            <td colspan="{cs_4}" bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-weight: bold; font-size: 12px; text-align: center;">{r.get('전술 (포메이션)', '-')}</td>
            <td colspan="{cs_4}" bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; color: #0284c7; font-weight: bold; font-size: 12px; text-align: center;">{r.get('전체 사용 횟수', '-')}</td>
            <td colspan="{cs_4}" bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{r.get('홈경기 사용', '-')}</td>
            <td colspan="{cs_4}" bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{r.get('원정경기 사용', '-')}</td>
        </tr>
            """

    if df_goals is not None and not df_goals.empty:
        try:
            sub2 = df_goals[["구분", "전반 평균", "후반 평균", "합계 평균"]].copy()
            cs_4 = total_cols // 4
            html += f"""
        <tr>
            <td colspan="{total_cols}" bgcolor="#f1f5f9" style="padding: 9px 14px; border-top: 1px solid #cbd5e1; border-bottom: 1px solid #cbd5e1; font-size: 13px; font-weight: bold; color: #1e293b; text-align: left;">
                📈 경기당 평균 득점 통계
            </td>
        </tr>
        <tr>
            """
            for col in sub2.columns:
                html += f"<th colspan='{cs_4}' bgcolor='#f8fafc' style='padding: 7px 3px; border: 1px solid #cbd5e1; color: #334155; font-size: 12px; font-weight: bold; text-align: center;'>{col}</th>"
            html += "</tr>"
            for _, r in sub2.iterrows():
                html += "<tr>"
                for col in sub2.columns:
                    html += f"<td colspan='{cs_4}' bgcolor='#ffffff' style='padding: 6px 3px; border: 1px solid #e2e8f0; color: #1e293b; font-size: 12px; text-align: center;'>{r[col]}</td>"
                html += "</tr>"
        except Exception:
            pass

    disc_html = _disclaimer_tr(total_cols, "light") if include_disclaimer else ""
    html += f"""
        {disc_html}
    </table>
    """
    return html


# =========================================================
# ⚔️ 맞대결 인포그래픽 도표 생성 함수 (5번 탭용) — 다크/라이트 테마 통일 지원
# =========================================================
def generate_naver_match_infographic(
    home_team, away_team, stats_data, goal_df=None, h2h_all_str="", h2h_exact_str="",
    theme_mode="dark", include_disclaimer=True
):
    is_dark = (theme_mode == "dark")
    p = {
        "wrap_bg": "#0b1120" if is_dark else "#ffffff",
        "wrap_bd": "#334155" if is_dark else "#1e293b",
        "hdr_bg": "#0f172a" if is_dark else "#ffffff",
        "sec_bg": "#1e293b" if is_dark else "#f1f5f9",
        "sec_fg": "#38bdf8" if is_dark else "#1e293b",
        "th_bg": "#0f172a" if is_dark else "#f8fafc",
        "th_fg": "#cbd5e1" if is_dark else "#334155",
        "row1": "#111827" if is_dark else "#ffffff",
        "row2": "#172033" if is_dark else "#f8fafc",
        "bd": "#334155" if is_dark else "#e2e8f0",
        "bd_strong": "#475569" if is_dark else "#cbd5e1",
        "txt": "#f8fafc" if is_dark else "#0f172a",
        "body": "#cbd5e1" if is_dark else "#334155",
        "sub": "#94a3b8" if is_dark else "#475569",
        "h_col": "#38bdf8" if is_dark else "#dc2626",
        "a_col": "#fb7185" if is_dark else "#2563eb",
        "h_win_bg": "#0c2d48" if is_dark else "#fee2e2",
        "a_win_bg": "#3b1224" if is_dark else "#dbeafe",
    }

    sub1_cols, sub2_cols = [], []
    if goal_df is not None and not goal_df.empty:
        sub1_cols = [c for c in ["구분", "전반 총득점", "후반 총득점", "총점", "후반 득점비율"] if c in goal_df.columns]
        sub2_cols = [c for c in ["구분", "전반 평균", "후반 평균", "경기당 평균득점"] if c in goal_df.columns]

    total_cols = 3
    if sub1_cols:
        total_cols = _lcm(total_cols, len(sub1_cols))
    if sub2_cols:
        total_cols = _lcm(total_cols, len(sub2_cols))
    cs_3 = total_cols // 3

    html = f"""
    <table align="center" width="100%" cellpadding="0" cellspacing="0" style="width: 100%; max-width: 820px; margin: 0 auto; font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; background-color: {p['wrap_bg']}; border: 2px solid {p['wrap_bd']}; border-collapse: collapse; color: {p['txt']}; text-align: center;">
        <tr>
            <td colspan="{total_cols}" bgcolor="{p['hdr_bg']}" style="background-color: {p['hdr_bg']}; padding: 18px 16px 14px 16px; border-bottom: 2px solid {p['bd_strong']}; text-align: center;">
                <div style="font-size: 11.5px; font-weight: 800; color: {'#fbbf24' if is_dark else '#2563eb'}; letter-spacing: 1px;">HEAD TO HEAD STATS</div>
                <div style="font-size: 20px; font-weight: 900; color: {p['txt']}; margin-top: 4px;">
                    <span style="color: {p['h_col']};">{home_team}</span> <span style="font-size: 14px; color: {p['sub']};">VS</span> <span style="color: {p['a_col']};">{away_team}</span>
                </div>
                <div style="font-size: 12px; color: {p['body']}; margin-top: 6px; line-height: 1.6;">
                    🏆 <b>역대 전체 전적</b>: {h2h_all_str}<br>
                    🏠 <b>홈/원정 동일 매치업</b>: {h2h_exact_str}
                </div>
            </td>
        </tr>
        <tr>
            <td colspan="{total_cols}" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 14px; border-bottom: 1px solid {p['bd_strong']}; font-size: 13px; font-weight: 800; color: {p['sec_fg']}; text-align: left;">
                ⚔️ 양 팀 맞대결 세부 지표 비교 (우세팀 하이라이트)
            </td>
        </tr>
        <tr>
            <th colspan="{cs_3}" bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px; border: 1px solid {p['bd']}; color: {p['h_col']}; font-size: 13px;">🔵 {home_team}</th>
            <th colspan="{cs_3}" bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px; border: 1px solid {p['bd']}; color: {p['th_fg']}; font-size: 13px;">비교 항목</th>
            <th colspan="{cs_3}" bgcolor="{p['th_bg']}" style="background-color: {p['th_bg']}; padding: 8px; border: 1px solid {p['bd']}; color: {p['a_col']}; font-size: 13px;">🔴 {away_team}</th>
        </tr>
    """
    for label, (val_h, val_a) in stats_data.items():
        if val_h > val_a:
            h_bg, h_style, h_disp = p["h_win_bg"], f"font-weight: 800; color: {p['h_col']};", f"🔥 {val_h}"
            a_bg, a_style, a_disp = p["row1"], f"color: {p['sub']};", f"{val_a}"
        elif val_a > val_h:
            h_bg, h_style, h_disp = p["row1"], f"color: {p['sub']};", f"{val_h}"
            a_bg, a_style, a_disp = p["a_win_bg"], f"font-weight: 800; color: {p['a_col']};", f"🔥 {val_a}"
        else:
            h_bg, h_style, h_disp = p["row1"], f"color: {p['body']};", f"{val_h}"
            a_bg, a_style, a_disp = p["row1"], f"color: {p['body']};", f"{val_a}"

        html += f"""
        <tr>
            <td colspan="{cs_3}" bgcolor="{h_bg}" style="background-color: {h_bg}; padding: 7px; border: 1px solid {p['bd']}; font-size: 13px; {h_style}">{h_disp}</td>
            <td colspan="{cs_3}" bgcolor="{p['row2']}" style="background-color: {p['row2']}; padding: 7px; border: 1px solid {p['bd']}; font-size: 13px; font-weight: 700; color: {p['txt']};">{label}</td>
            <td colspan="{cs_3}" bgcolor="{a_bg}" style="background-color: {a_bg}; padding: 7px; border: 1px solid {p['bd']}; font-size: 13px; {a_style}">{a_disp}</td>
        </tr>
        """

    if goal_df is not None and not goal_df.empty:
        try:
            if sub1_cols:
                cs_1 = total_cols // len(sub1_cols)
                html += f"""
        <tr>
            <td colspan="{total_cols}" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 14px; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']}; font-size: 13px; font-weight: 800; color: {p['sec_fg']}; text-align: left;">
                ⚽ 맞대결 득점 총합 및 후반 집중도
            </td>
        </tr>
        <tr>
                """
                for col in sub1_cols:
                    html += f"<th colspan='{cs_1}' bgcolor='{p['th_bg']}' style='background-color: {p['th_bg']}; padding: 7px 3px; border: 1px solid {p['bd']}; color: {p['th_fg']}; font-size: 12px; font-weight: 700; text-align: center;'>{col}</th>"
                html += "</tr>"
                for r_idx, (_, r) in enumerate(goal_df[sub1_cols].iterrows()):
                    r_bg = p["row1"] if r_idx % 2 == 0 else p["row2"]
                    html += "<tr>"
                    for col in sub1_cols:
                        html += f"<td colspan='{cs_1}' bgcolor='{r_bg}' style='background-color: {r_bg}; padding: 6px 3px; border: 1px solid {p['bd']}; color: {p['txt']}; font-size: 12px; text-align: center;'>{r[col]}</td>"
                    html += "</tr>"

            if sub2_cols:
                cs_2 = total_cols // len(sub2_cols)
                html += f"""
        <tr>
            <td colspan="{total_cols}" bgcolor="{p['sec_bg']}" style="background-color: {p['sec_bg']}; padding: 9px 14px; border-top: 1px solid {p['bd_strong']}; border-bottom: 1px solid {p['bd_strong']}; font-size: 13px; font-weight: 800; color: {p['sec_fg']}; text-align: left;">
                📈 맞대결 경기당 평균득점 통계
            </td>
        </tr>
        <tr>
                """
                for col in sub2_cols:
                    html += f"<th colspan='{cs_2}' bgcolor='{p['th_bg']}' style='background-color: {p['th_bg']}; padding: 7px 3px; border: 1px solid {p['bd']}; color: {p['th_fg']}; font-size: 12px; font-weight: 700; text-align: center;'>{col}</th>"
                html += "</tr>"
                for r_idx, (_, r) in enumerate(goal_df[sub2_cols].iterrows()):
                    r_bg = p["row1"] if r_idx % 2 == 0 else p["row2"]
                    html += "<tr>"
                    for col in sub2_cols:
                        html += f"<td colspan='{cs_2}' bgcolor='{r_bg}' style='background-color: {r_bg}; padding: 6px 3px; border: 1px solid {p['bd']}; color: {p['txt']}; font-size: 12px; text-align: center;'>{r[col]}</td>"
                    html += "</tr>"
        except Exception:
            pass

    disc_html = _disclaimer_tr(total_cols, theme_mode) if include_disclaimer else ""
    html += f"""
        {disc_html}
    </table>
    """
    return html


# =========================================================
# 🚑 부상자 인포그래픽 도표 생성 함수 (6번 탭용) — 4열 단일 테이블
# =========================================================
def generate_naver_injury_infographic(team_name, league_title, confirmed_list, doubt_list, include_disclaimer=True):
    html = f"""
    <table align="center" width="100%" cellpadding="0" cellspacing="0" style="width: 100%; max-width: 640px; margin: 0 auto; font-family: 'Malgun Gothic', '맑은 고딕', AppleSDGothicNeo-Regular, sans-serif; background-color: #ffffff; border: 2px solid #1e293b; border-collapse: collapse; color: #0f172a; text-align: center;">
        <tr>
            <td colspan="4" bgcolor="#ffffff" style="padding: 18px 16px 14px 16px; border-bottom: 2px solid #0f172a; text-align: center;">
                <div style="font-size: 11px; font-weight: bold; color: #dc2626; letter-spacing: 1px;">INJURY &amp; SUSPENSION REPORT</div>
                <div style="font-size: 18px; font-weight: bold; color: #0f172a; margin-top: 4px;">
                    🚑 [{team_name}] 결장 및 결장의심 명단
                </div>
                <div style="font-size: 12px; color: #64748b; margin-top: 4px;">기준: <b>{league_title}</b></div>
            </td>
        </tr>
    """

    if not confirmed_list and not doubt_list:
        html += """
        <tr>
            <td colspan="4" bgcolor="#f0fdf4" style="background-color: #f0fdf4; padding: 20px; text-align: center; color: #166534; font-size: 14px; font-weight: bold; border-bottom: 1px solid #bbf7d0;">
                ✅ 현재 등록된 부상 및 징계 결장자가 없습니다.<br>
                <span style="font-size: 12px; color: #15803d; font-weight: normal; margin-top: 4px; display: inline-block;">(스쿼드 100% 전력 구성 완료 👑)</span>
            </td>
        </tr>
        """

    if confirmed_list:
        html += """
        <tr>
            <td colspan="4" bgcolor="#fef2f2" style="padding: 9px 14px; border-bottom: 1px solid #fecaca; font-size: 13px; font-weight: bold; color: #dc2626; text-align: left;">
                🔴 결장 확정 명단
            </td>
        </tr>
        <tr>
            <th bgcolor="#fee2e2" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #991b1b; font-size: 12px; text-align: center;">선수명</th>
            <th bgcolor="#fee2e2" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #991b1b; font-size: 12px; text-align: center;">포지션/역할</th>
            <th bgcolor="#fee2e2" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #991b1b; font-size: 12px; text-align: center;">시즌 기록</th>
            <th bgcolor="#fee2e2" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #991b1b; font-size: 12px; text-align: center;">사유/비고</th>
        </tr>
        """
        for p in confirmed_list:
            kr = p.get("선수한글명", "")
            en = p.get("선수영문명", "")
            name_str = f"<b>{kr}</b><br><span style='font-size: 10px; color: #64748b;'>{en}</span>" if kr and en else f"<b>{kr or en}</b>"
            pos = p.get("포지션", "MF")
            role = p.get("역할", "-")
            start = p.get("선발", 0)
            sub = p.get("교체", 0)
            goals = p.get("골", 0)
            assists = p.get("도움", 0)
            reason = p.get("결장사유", p.get("사유", "부상"))
            note = p.get("특이사항", "-")
            note_str = f"<br><span style='font-size: 10px; color: #64748b;'>({note})</span>" if note != "-" else ""
            role_badge = f"<span style='background-color: #ef4444; color: white; padding: 1px 5px; border-radius: 3px; font-size: 10px;'>{role}</span>" if "주전" in str(role) else f"<span style='background-color: #64748b; color: white; padding: 1px 5px; border-radius: 3px; font-size: 10px;'>{role}</span>"

            html += f"""
        <tr>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{name_str}</td>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{pos}<br>{role_badge}</td>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{start}선발 {sub}교체<br><b>{goals}골 {assists}도움</b></td>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; color: #dc2626; text-align: center;"><b>{reason}</b>{note_str}</td>
        </tr>
            """

    if doubt_list:
        html += """
        <tr>
            <td colspan="4" bgcolor="#fffbeb" style="padding: 9px 14px; border-top: 1px solid #fde68a; border-bottom: 1px solid #fde68a; font-size: 13px; font-weight: bold; color: #d97706; text-align: left;">
                🟡 결장 의심 명단 (GTD)
            </td>
        </tr>
        <tr>
            <th bgcolor="#fef3c7" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #92400e; font-size: 12px; text-align: center;">선수명</th>
            <th bgcolor="#fef3c7" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #92400e; font-size: 12px; text-align: center;">포지션/역할</th>
            <th bgcolor="#fef3c7" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #92400e; font-size: 12px; text-align: center;">시즌 기록</th>
            <th bgcolor="#fef3c7" style="padding: 7px 3px; border: 1px solid #cbd5e1; color: #92400e; font-size: 12px; text-align: center;">사유/비고</th>
        </tr>
        """
        for p in doubt_list:
            kr = p.get("선수한글명", "")
            en = p.get("선수영문명", "")
            name_str = f"<b>{kr}</b><br><span style='font-size: 10px; color: #64748b;'>{en}</span>" if kr and en else f"<b>{kr or en}</b>"
            pos = p.get("포지션", "MF")
            role = p.get("역할", "-")
            start = p.get("선발", 0)
            sub = p.get("교체", 0)
            goals = p.get("골", 0)
            assists = p.get("도움", 0)
            reason = p.get("결장사유", p.get("사유", "결장의심"))
            note = p.get("특이사항", "-")
            note_str = f"<br><span style='font-size: 10px; color: #64748b;'>({note})</span>" if note != "-" else ""
            role_badge = f"<span style='background-color: #f59e0b; color: white; padding: 1px 5px; border-radius: 3px; font-size: 10px;'>{role}</span>"

            html += f"""
        <tr>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{name_str}</td>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{pos}<br>{role_badge}</td>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; text-align: center;">{start}선발 {sub}교체<br><b>{goals}골 {assists}도움</b></td>
            <td bgcolor="#ffffff" style="padding: 6px 3px; border: 1px solid #e2e8f0; font-size: 12px; color: #d97706; text-align: center;"><b>{reason}</b>{note_str}</td>
        </tr>
            """

    disc_html = _disclaimer_tr(4, "light") if include_disclaimer else ""
    html += f"""
        {disc_html}
    </table>
    """
    return html
