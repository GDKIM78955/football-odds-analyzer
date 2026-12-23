# ==================== PART 1 시작 ====================
import streamlit as st
import pandas as pd
import numpy as np
from database import load_sheet_data
from auto_scanner import render_auto_scanner, col_num_to_letter
from hybrid_scanner import render_hybrid_scanner

# 구글 시트 '라운드스캔' 탭의 기본 열 순서 (unibet, ladbrokes 추가 -> 10개사)
DEFAULT_SCAN_SHEET_OBMS = [
    "10x10", "1xbet", "betway", "bwin",
    "william hill", "bet365", "pinnacle", "stake",
    "unibet", "ladbrokes"
]

# 0.5 단위 클릭 선택 옵션 (-0.5 ~ -5.0 -> 0.0 -> +0.5 ~ +5.0 순서 고정)
HC_OPTIONS = [
    -0.5, -1.0, -1.5, -2.0, -2.5, -3.0, -3.5, -4.0, -4.5, -5.0,
    0.0,
    0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0
]
OU_OPTIONS = [1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5]


@st.cache_data(ttl=300, show_spinner=False)
def get_scan_autocomplete_options(spreadsheet_id):
    """구글 시트(경기내용·배트맨·라운드스캔)에서 기존 시즌·리그명·팀명 목록을 중복 제거해 추출"""
    seasons_set, leagues_set, teams_set = set(), set(), set()

    for sheet_name in ["경기내용", "배트맨", "라운드스캔"]:
        try:
            df = load_sheet_data(sheet_name, spreadsheet_id)
            if df is None or df.empty:
                continue
            if "시즌" in df.columns:
                seasons_set.update(v for v in df["시즌"].dropna().astype(str).str.strip() if v and v != "-")
            for lg_c in ["리그명", "리그"]:
                if lg_c in df.columns:
                    leagues_set.update(v for v in df[lg_c].dropna().astype(str).str.strip() if v and v != "-")
            for tm_c in ["홈팀", "원정팀"]:
                if tm_c in df.columns:
                    teams_set.update(v for v in df[tm_c].dropna().astype(str).str.strip() if v and v != "-")
        except Exception:
            pass

    seasons = sorted(seasons_set, reverse=True)
    if "25-26" not in seasons:
        seasons.insert(0, "25-26")

    leagues = sorted(leagues_set)
    if "PL" not in leagues:
        leagues.insert(0, "PL")

    teams = sorted(teams_set)
    return seasons, leagues, teams


def scan_autocomplete_input(container, label, options, default_val="", key=None, placeholder="선택 또는 직접 입력 후 Enter"):
    """접힌 상태에서 검색·선택 및 신규 항목 직접 입력을 지원하는 자동완성 위젯"""
    opts = list(options)
    cur_state = st.session_state.get(key) if key else None
    if cur_state and cur_state not in opts:
        opts.insert(0, cur_state)
    if default_val and default_val not in opts:
        opts.insert(0, default_val)

    if key and key in st.session_state and st.session_state[key] == "":
        st.session_state[key] = None

    idx = opts.index(default_val) if (default_val and default_val in opts) else None
    try:
        kwargs = {
            "options": opts,
            "placeholder": placeholder,
            "accept_new_options": True,
            "key": key
        }
        if not (key and key in st.session_state):
            kwargs["index"] = idx
        val = container.selectbox(label, **kwargs)
        return str(val).strip() if val is not None else ""
    except TypeError:
        if key and key in st.session_state and st.session_state[key] is None:
            st.session_state[key] = ""
        val = container.text_input(label, value=default_val, placeholder=placeholder, key=key)
        return str(val).strip()


def format_hc_label(x):
    return f"+{x}" if x > 0 else str(x)


def sort_hc_lines(hc_list):
    return sorted(
        [float(x) for x in hc_list],
        key=lambda x: (0 if x < 0 else (1 if x == 0 else 2), abs(x))
    )


def parse_hc_lines(raw_val, default_list=None):
    if default_list is None:
        default_list = [-1.0]
    if raw_val is None or str(raw_val).strip() == "":
        return list(default_list)
    res = []
    for part in str(raw_val).split(","):
        try:
            v = float(part.strip().replace("+", ""))
            if v in HC_OPTIONS and v not in res:
                res.append(v)
        except Exception:
            pass
    return sort_hc_lines(res) if res else list(default_list)


def format_hc_lines(hc_list):
    if not hc_list:
        return "-1.0"
    ordered = sort_hc_lines(hc_list)
    return ", ".join(format_hc_label(x) for x in ordered)


def parse_ou_line(raw_val, default_val=2.5):
    try:
        v = float(str(raw_val).strip())
        if v in OU_OPTIONS:
            return v
    except Exception:
        pass
    return default_val


def build_scan_row_by_sheet_headers(header_row, base_info_list, odds_dict, fallback_obms, hc_str="-1.0", ou_val=2.5):
    """시트 1행 헤더 이름에 맞춰 안전하게 행을 조립 (업체 수 증가에도 자동 대응)"""
    hc_safe = f"'{hc_str}" if str(hc_str).strip() else ""
    if header_row and len(header_row) >= 10:
        base_map = {
            "시즌": base_info_list[0],
            "리그명": base_info_list[1],
            "경기날짜": base_info_list[2],
            "홈팀": base_info_list[3],
            "원정팀": base_info_list[4],
            "배트맨_홈": base_info_list[5],
            "배트맨_무": base_info_list[6],
            "배트맨_원": base_info_list[7],
            "핸디캡기준": hc_safe,
            "언오버기준": ou_val,
        }
        out_row = []
        for h in header_row:
            h_clean = str(h).strip()
            if h_clean in base_map:
                out_row.append(base_map[h_clean])
            else:
                matched_val = ""
                for obm in fallback_obms:
                    oh, od, oa = odds_dict.get(obm, (0.0, 0.0, 0.0))
                    if h_clean.lower() == f"{obm.lower()}_홈":
                        matched_val = oh if oh > 0 else ""
                        break
                    elif h_clean.lower() == f"{obm.lower()}_무":
                        matched_val = od if od > 0 else ""
                        break
                    elif h_clean.lower() == f"{obm.lower()}_원":
                        matched_val = oa if oa > 0 else ""
                        break
                out_row.append(matched_val)
        return out_row

    # 헤더가 비어있을 때의 기본 폴백
    row = list(base_info_list)
    for obm in DEFAULT_SCAN_SHEET_OBMS:
        oh, od, oa = odds_dict.get(obm, (0.0, 0.0, 0.0))
        row.extend([oh if oh > 0 else "", od if od > 0 else "", oa if oa > 0 else ""])
    row.extend([hc_safe, ou_val])
    return row


@st.cache_data(ttl=300, show_spinner=False)
def get_preprocessed_bm_db_v3(bm_name, spreadsheet_id):
    df_db = load_sheet_data(bm_name, spreadsheet_id)
    if df_db.empty:
        return None
    try:
        arr = df_db.to_numpy(dtype=object).copy()
        n_r, n_c = arr.shape
        if n_c >= 35:
            for r_i in range(n_r):
                res_idx = next((c_i for c_i in range(n_c - 1, 27, -1) if str(arr[r_i, c_i]).strip() in ("홈승", "무승부", "원정승")), None)
                if res_idx is not None and res_idx > 34:
                    for idx_b, offset in enumerate(range(-6, 2)):
                        if 28 + idx_b < n_c and 0 <= res_idx + offset < n_c:
                            arr[r_i, 28 + idx_b] = arr[r_i, res_idx + offset]

        cols = [str(c).strip() if str(c).strip() else ("적중배당" if i == 35 else f"_col_{i}") for i, c in enumerate(df_db.columns)]
        df_w = pd.DataFrame(arr, columns=cols)
        h_col = next((c for c in cols if any(k in c for k in ["해당_홈", "배당_홈", "홈배당", "홈_승", "H_ODDS"])), cols[12] if len(cols) > 14 else None)
        d_col = next((c for c in cols if any(k in c for k in ["해당_무", "배당_무", "무배당", "무승부", "D_ODDS"])), cols[13] if len(cols) > 14 else None)
        a_col = next((c for c in cols if any(k in c for k in ["해당_원", "배당_원", "원정배당", "원정_승", "A_ODDS"])), cols[14] if len(cols) > 14 else None)
        res_col = next((c for c in cols if any(k in c for k in ["경기결과", "결과", "Result"])), cols[34] if len(cols) > 34 else cols[-1])
        date_col = next((c for c in cols if any(k in c for k in ["날짜", "경기날짜", "Date"])), None)
        home_col = next((c for c in cols if any(k in c for k in ["홈팀", "Home"])), None)
        away_col = next((c for c in cols if any(k in c for k in ["원정팀", "Away"])), None)
        hs_col = next((c for c in cols if any(k in str(c) for k in ["홈스코어", "홈_스코어", "Home_Score", "홈득점"])), cols[28] if len(cols) > 29 else None)
        as_col = next((c for c in cols if any(k in str(c) for k in ["원정스코어", "원정_스코어", "Away_Score", "원정득점"])), cols[29] if len(cols) > 29 else None)

        df_w["H_num"] = pd.to_numeric(df_w[h_col], errors="coerce").fillna(0.0)
        df_w["D_num"] = pd.to_numeric(df_w[d_col], errors="coerce").fillna(0.0)
        df_w["A_num"] = pd.to_numeric(df_w[a_col], errors="coerce").fillna(0.0)
        hs_n = pd.to_numeric(df_w[hs_col].astype(str).str.strip(), errors="coerce") if hs_col else pd.Series(-1.0, index=df_w.index)
        as_n = pd.to_numeric(df_w[as_col].astype(str).str.strip(), errors="coerce") if as_col else pd.Series(-1.0, index=df_w.index)
        df_w["_tot_goals"] = np.where(hs_n.notna() & as_n.notna() & (hs_n >= 0) & (as_n >= 0), hs_n + as_n, -1.0)

        df_v = df_w[(df_w["H_num"] >= 1.01) & (df_w["D_num"] >= 1.01) & (df_w["A_num"] >= 1.01)].reset_index(drop=True)
        if df_v.empty:
            return None
        return {
            "h_arr": df_v["H_num"].to_numpy(dtype=float),
            "d_arr": df_v["D_num"].to_numpy(dtype=float),
            "a_arr": df_v["A_num"].to_numpy(dtype=float),
            "tot_goals_arr": df_v["_tot_goals"].to_numpy(dtype=float),
            "res_arr": df_v[res_col].astype(str).str.strip().to_numpy() if res_col in df_v.columns else np.array(["-"] * len(df_v)),
            "date_arr": df_v[date_col].astype(str).to_numpy() if date_col and date_col in df_v.columns else np.array(["-"] * len(df_v)),
            "home_arr": df_v[home_col].astype(str).to_numpy() if home_col and home_col in df_v.columns else np.array(["-"] * len(df_v)),
            "away_arr": df_v[away_col].astype(str).to_numpy() if away_col and away_col in df_v.columns else np.array(["-"] * len(df_v))
        }
    except Exception:
        return None


def render_tab2(spreadsheet_id, bookmakers, overseas_bookmakers, tol):
    st.subheader("📡 라운드 경기 배당 자동 스캐너 & 추천픽 레이더")
    st.caption("API(해외 7개사) + AI 스크린샷으로 배당을 빠르게 모아 검토 후 '라운드스캔' 시트에 저장 및 분석합니다.")

    ac_seasons, ac_leagues, ac_teams = get_scan_autocomplete_options(spreadsheet_id)

    scanner_sheet_name = "라운드스캔"
    stats_sheet_name = "경기내용"

    df_scan_raw = load_sheet_data(scanner_sheet_name, spreadsheet_id)

    def safe_flt(val, default):
        try:
            res = float(str(val).replace("%", "").strip())
            return res if res > 0 else default
        except:
            return default

    scan_input_mode = st.radio(
        "스캔 경기 입력 방식",
        [
            "🤖 [자동화] API(7개사) + 스샷 AI ➔ 검토표 일괄 저장 (신규 ⭐)",
            "🧩 [하이브리드] 18시 7개사 + 스마트폰AI 3개사 + 배트맨 스샷 (신규 ✨)",
            "🚀 [2단계 분할 입력] 와이즈토토 먼저 모아서 ➔ 해외 배당 순차 입력",
            "⚡ [1경기 직접 등록 및 기존 배당/기준점 수정]"
        ],
        horizontal=True,
        key="scan_input_mode_radio"
    )

    if "하이브리드" in scan_input_mode:
        render_hybrid_scanner(spreadsheet_id, overseas_bookmakers)

    elif "자동화" in scan_input_mode:
        render_auto_scanner(spreadsheet_id, overseas_bookmakers)

    elif "2단계 분할 입력" in scan_input_mode:
        c_sc_step1, c_sc_step2 = st.columns([1, 1], gap="large")

        with c_sc_step1:
            st.markdown("##### 1️⃣ [1단계] 와이즈토토 배트맨 경기 연속 등록")
            st.caption("와이즈토토를 보면서 이번 라운드 경기들의 배트맨 배당과 핸디캡·언오버 기준점을 대기열에 담아둡니다.")

            with st.container(border=True):
                c_sq1, c_sq2, c_sq3 = st.columns(3)
                sq_season = scan_autocomplete_input(c_sq1, "시즌", ac_seasons, default_val="25-26", key="sq_in_season", placeholder="예: 25-26")
                sq_league = scan_autocomplete_input(c_sq2, "리그명", ac_leagues, default_val="PL", key="sq_in_league", placeholder="예: PL")
                sq_date = c_sq3.text_input("경기 날짜", value="25.08.30", key="sq_in_date")

                c_sqt1, c_sqt2 = st.columns(2)
                sq_home = scan_autocomplete_input(c_sqt1, "홈팀명", ac_teams, default_val="", key="sq_in_home", placeholder="팀명 검색 또는 신규 입력 후 Enter")
                sq_away = scan_autocomplete_input(c_sqt2, "원정팀명", ac_teams, default_val="", key="sq_in_away", placeholder="팀명 검색 또는 신규 입력 후 Enter")

                st.markdown("**🏢 배트맨 최종 배당**")
                sqb_h, sqb_d, sqb_a = st.columns(3)
                sq_bh = sqb_h.number_input("홈", value=0.0, step=0.01, min_value=0.0, key="sq_in_bh")
                sq_bd = sqb_d.number_input("무", value=0.0, step=0.01, min_value=0.0, key="sq_in_bd")
                sq_ba = sqb_a.number_input("원정", value=0.0, step=0.01, min_value=0.0, key="sq_in_ba")

                st.markdown("**🎯 경기별 핸디캡 & 언오버 기준점 (클릭 선택)**")
                c_sq_ln1, c_sq_ln2 = st.columns([2, 1])
                sq_hc_lines = c_sq_ln1.multiselect(
                    "핸디캡 기준점 (복수 선택 가능)",
                    HC_OPTIONS,
                    default=[-1.0],
                    format_func=format_hc_label,
                    key="sq_in_hc"
                )
                sq_ou_line = c_sq_ln2.selectbox(
                    "언오버 기준점",
                    OU_OPTIONS,
                    index=OU_OPTIONS.index(2.5),
                    key="sq_in_ou"
                )

                if st.button("➕ 스캔 대기열에 경기 추가 (계속 등록)", type="primary", use_container_width=True, key="btn_add_scan_queue"):
                    if sq_home.strip() and sq_away.strip():
                        chosen_hcs = sort_hc_lines(sq_hc_lines) if sq_hc_lines else [-1.0]
                        st.session_state.scan_queue.append({
                            "season": sq_season, "league": sq_league, "date": sq_date,
                            "home": sq_home.strip(), "away": sq_away.strip(),
                            "batman_odds": (sq_bh, sq_bd, sq_ba),
                            "hc_lines": chosen_hcs,
                            "ou_line": float(sq_ou_line)
                        })
                        st.success(f"🎉 [{sq_home} vs {sq_away}] 스캔 대기열 추가 완료! (총 {len(st.session_state.scan_queue)}경기 대기 중)")
                    else:
                        st.warning("홈팀명과 원정팀명을 입력해 주세요.")

            if st.session_state.scan_queue:
                st.markdown("##### 📋 현재 스캔 대기열 목록")
                sq_preview = []
                for i, m in enumerate(st.session_state.scan_queue):
                    status = "👉 [작성 차례]" if i == st.session_state.current_scan_queue_idx else ("⏳ [대기 중]" if i > st.session_state.current_scan_queue_idx else "✅ [완료]")
                    hc_disp = format_hc_lines(m.get("hc_lines", [-1.0]))
                    ou_disp = m.get("ou_line", 2.5)
                    sq_preview.append({
                        "순번": i + 1, "상태": status,
                        "매치업": f"{m['home']} vs {m['away']}", "리그/날짜": f"{m['league']} ({m['date']})",
                        "배트맨 배당": f"{m['batman_odds'][0]} / {m['batman_odds'][1]} / {m['batman_odds'][2]}",
                        "기준점(핸/언)": f"핸({hc_disp}) / 언({ou_disp})"
                    })
                st.dataframe(pd.DataFrame(sq_preview), use_container_width=True, hide_index=True)

                with st.container(border=True):
                    st.markdown("##### ✏️ 스캔 대기열 특정 경기 내용 수정하기")
                    sq_indices = [f"#{i+1} : {m['home']} vs {m['away']}" for i, m in enumerate(st.session_state.scan_queue)]
                    sel_sq_str = st.selectbox("수정할 스캔 대기 경기 선택", sq_indices, key="sel_scan_queue_to_edit")
                    sel_sq_idx = int(sel_sq_str.split(":")[0].replace("#", "").strip()) - 1
                    target_sq_item = st.session_state.scan_queue[sel_sq_idx]

                    e_sqh = scan_autocomplete_input(st, "홈팀명 수정", ac_teams, default_val=target_sq_item["home"], key=f"edit_sqh_{sel_sq_idx}")
                    e_sqa = scan_autocomplete_input(st, "원정팀명 수정", ac_teams, default_val=target_sq_item["away"], key=f"edit_sqa_{sel_sq_idx}")
                    e_sql = scan_autocomplete_input(st, "리그명 수정", ac_leagues, default_val=target_sq_item["league"], key=f"edit_sql_{sel_sq_idx}")
                    e_sqd = st.text_input("날짜 수정", value=target_sq_item["date"], key=f"edit_sqd_{sel_sq_idx}")

                    seb1, seb2, seb3 = st.columns(3)
                    e_sbh = seb1.number_input("배트맨 홈", value=float(target_sq_item["batman_odds"][0]), step=0.01, key=f"edit_sbh_{sel_sq_idx}")
                    e_sbd = seb2.number_input("배트맨 무", value=float(target_sq_item["batman_odds"][1]), step=0.01, key=f"edit_sbd_{sel_sq_idx}")
                    e_sba = seb3.number_input("배트맨 원정", value=float(target_sq_item["batman_odds"][2]), step=0.01, key=f"edit_sba_{sel_sq_idx}")

                    ec_ln1, ec_ln2 = st.columns([2, 1])
                    cur_hc_def = [x for x in target_sq_item.get("hc_lines", [-1.0]) if x in HC_OPTIONS] or [-1.0]
                    e_shc = ec_ln1.multiselect("핸디캡 기준 수정", HC_OPTIONS, default=cur_hc_def, format_func=format_hc_label, key=f"edit_shc_{sel_sq_idx}")
                    cur_ou_def = target_sq_item.get("ou_line", 2.5)
                    e_sou = ec_ln2.selectbox("언오버 기준 수정", OU_OPTIONS, index=OU_OPTIONS.index(cur_ou_def) if cur_ou_def in OU_OPTIONS else 2, key=f"edit_sou_{sel_sq_idx}")

                    if st.button("🔄 선택한 스캔 대기 경기 갱신", type="primary", use_container_width=True):
                        st.session_state.scan_queue[sel_sq_idx]["home"] = e_sqh.strip()
                        st.session_state.scan_queue[sel_sq_idx]["away"] = e_sqa.strip()
                        st.session_state.scan_queue[sel_sq_idx]["league"] = e_sql.strip()
                        st.session_state.scan_queue[sel_sq_idx]["date"] = e_sqd.strip()
                        st.session_state.scan_queue[sel_sq_idx]["batman_odds"] = (e_sbh, e_sbd, e_sba)
                        st.session_state.scan_queue[sel_sq_idx]["hc_lines"] = sort_hc_lines(e_shc) if e_shc else [-1.0]
                        st.session_state.scan_queue[sel_sq_idx]["ou_line"] = float(e_sou)
                        st.success(f"🎉 스캔 대기열 #{sel_sq_idx + 1} 경기 정보가 성공적으로 수정되었습니다!")
                        st.rerun()

                if st.button("🗑️ 스캔 대기열 비우기", key="btn_clear_scan_queue"):
                    st.session_state.scan_queue = []
                    st.session_state.current_scan_queue_idx = 0
                    st.rerun()

        with c_sc_step2:
            st.markdown("##### 2️⃣ [2단계] 해외 배당 입력 및 '라운드스캔' 시트 저장")
            s_q_len = len(st.session_state.scan_queue)
            s_cur_idx = st.session_state.current_scan_queue_idx

            if s_q_len == 0:
                st.info("💡 1단계에서 경기를 먼저 등록하시면 여기에 해외 배당 입력창이 순서대로 나타납니다.")
            elif s_cur_idx >= s_q_len:
                st.success(f"🎉 대기열의 모든 경기(총 {s_q_len}경기) 저장이 완료되었습니다! 아래 스캐너 랭킹을 확인하세요.")
                if st.button("🔄 새 스캔 대기열 시작하기", key="btn_restart_scan_queue"):
                    st.session_state.scan_queue = []
                    st.session_state.current_scan_queue_idx = 0
                    st.rerun()
            else:
                cur_s_match = st.session_state.scan_queue[s_cur_idx] if s_cur_idx < s_q_len else None
                if not cur_s_match:
                    st.session_state.current_scan_queue_idx = 0
                    st.rerun()

                next_s_match = st.session_state.scan_queue[s_cur_idx + 1] if s_cur_idx + 1 < s_q_len else None
                cur_hc_str = format_hc_lines(cur_s_match.get("hc_lines", [-1.0]))
                cur_ou_val = cur_s_match.get("ou_line", 2.5)

                st.markdown(f"""
                <div style="background-color: #047857; color: white; padding: 15px; border-radius: 8px; margin-bottom: 15px;">
                    <div style="font-size: 13px; color: #a7f3d0;">[진행 중: {s_cur_idx + 1} / {s_q_len} 번째 경기]</div>
                    <div style="font-size: 18px; font-weight: bold; margin-top: 4px;">👉 {cur_s_match['home']} vs {cur_s_match['away']} ({cur_s_match['league']})</div>
                    <div style="font-size: 13px; margin-top: 4px;">배트맨 배당: {cur_s_match['batman_odds'][0]} / {cur_s_match['batman_odds'][1]} / {cur_s_match['batman_odds'][2]} | 날짜: {cur_s_match['date']}</div>
                    <div style="font-size: 12px; color: #d1fae5; margin-top: 4px;">🎯 저장될 기준점: 핸디캡 ({cur_hc_str}) &nbsp;|&nbsp; 언오버 ({cur_ou_val})</div>
                </div>
                """, unsafe_allow_html=True)

                if next_s_match:
                    st.caption(f"⏭️ **다음 대기 경기:** [{next_s_match['home']} vs {next_s_match['away']}] ({next_s_match['league']})")
                else:
                    st.caption("🏁 이번 경기가 스캔 대기열의 마지막 경기입니다.")

                st.markdown("##### 🌐 주요 해외 북메이커 배당 입력 (있는 것만 입력)")
                sq_overseas_inputs = {}
                for i in range(0, len(overseas_bookmakers), 4):
                    cols_sq_bm = st.columns(4)
                    for j in range(4):
                        idx = i + j
                        if idx < len(overseas_bookmakers):
                            obm = overseas_bookmakers[idx]
                            with cols_sq_bm[j]:
                                with st.container(border=True):
                                    st.caption(f"**{obm.upper()}**")
                                    dh, dd, da = st.columns(3)
                                    h_v = dh.number_input("홈", value=0.0, step=0.01, min_value=0.0, key=f"sq_{s_cur_idx}_{obm}_h")
                                    d_v = dd.number_input("무", value=0.0, step=0.01, min_value=0.0, key=f"sq_{s_cur_idx}_{obm}_d")
                                    a_v = da.number_input("원정", value=0.0, step=0.01, min_value=0.0, key=f"sq_{s_cur_idx}_{obm}_a")
                                    sq_overseas_inputs[obm] = (h_v, d_v, a_v)

                if st.button("💾 '라운드스캔' 시트 저장 및 다음 경기 ➔", type="primary", use_container_width=True, key="btn_save_next_scan"):
                    from database import get_gspread_client
                    client = get_gspread_client()
                    if client:
                        try:
                            spreadsheet = client.open_by_key(spreadsheet_id)
                            ws_scan = spreadsheet.worksheet(scanner_sheet_name)
                            all_data = ws_scan.get_all_values()
                            header_row = all_data[0] if len(all_data) > 0 else []

                            base_info = [
                                cur_s_match["season"], cur_s_match["league"], cur_s_match["date"],
                                cur_s_match["home"], cur_s_match["away"],
                                cur_s_match["batman_odds"][0], cur_s_match["batman_odds"][1], cur_s_match["batman_odds"][2]
                            ]
                            new_scan_row = build_scan_row_by_sheet_headers(
                                header_row, base_info, sq_overseas_inputs, overseas_bookmakers,
                                hc_str=cur_hc_str, ou_val=cur_ou_val
                            )

                            target_row_idx = None
                            if len(all_data) > 1:
                                for r_i, row in enumerate(all_data[1:], start=2):
                                    if len(row) >= 5:
                                        r_home = str(row[3]).strip()
                                        r_away = str(row[4]).strip()
                                        if r_home == cur_s_match["home"] and r_away == cur_s_match["away"]:
                                            target_row_idx = r_i
                                            break

                            if target_row_idx:
                                end_col = col_num_to_letter(len(new_scan_row))
                                ws_scan.update(f"A{target_row_idx}:{end_col}{target_row_idx}", [new_scan_row], value_input_option="USER_ENTERED")
                            else:
                                ws_scan.append_row(new_scan_row, value_input_option="USER_ENTERED", table_range="A1")

                            st.session_state.current_scan_queue_idx += 1
                            st.cache_data.clear()
                            st.success(f"🎉 [{cur_s_match['home']} vs {cur_s_match['away']}] 저장 완료!")
                            import time
                            time.sleep(0.4)
                            st.rerun()
                        except Exception as e:
                            st.error(f"저장 실패: {e}")
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================
    else:
        def on_scan_match_change():
            sel = st.session_state.sel_scan_loader
            if sel == "➕ [새로운 경기 직접 입력]":
                st.session_state.ds_season = "25-26"
                st.session_state.ds_league = "PL"
                st.session_state.ds_date = "25.08.30"
                st.session_state.ds_home = None
                st.session_state.ds_away = None
                st.session_state.ds_bh = 0.0
                st.session_state.ds_bd = 0.0
                st.session_state.ds_ba = 0.0
                st.session_state.ds_hc = [-1.0]
                st.session_state.ds_ou = 2.5
                for obm in overseas_bookmakers:
                    st.session_state[f"ds_{obm}_h"] = 0.0
                    st.session_state[f"ds_{obm}_d"] = 0.0
                    st.session_state[f"ds_{obm}_a"] = 0.0
            else:
                if not df_scan_raw.empty:
                    for _, r in df_scan_raw.iterrows():
                        lbl = f"{r.get('홈팀', '')} vs {r.get('원정팀', '')} ({r.get('리그명', '')})"
                        if lbl == sel:
                            st.session_state.ds_season = str(r.get("시즌", "25-26")).strip() or "25-26"
                            st.session_state.ds_league = str(r.get("리그명", "PL")).strip() or "PL"
                            st.session_state.ds_date = str(r.get("경기날짜", "25.08.30"))
                            st.session_state.ds_home = str(r.get("홈팀", "")).strip() or None
                            st.session_state.ds_away = str(r.get("원정팀", "")).strip() or None
                            st.session_state.ds_bh = safe_flt(r.get("배트맨_홈"), 0.0)
                            st.session_state.ds_bd = safe_flt(r.get("배트맨_무"), 0.0)
                            st.session_state.ds_ba = safe_flt(r.get("배트맨_원"), 0.0)
                            st.session_state.ds_hc = parse_hc_lines(r.get("핸디캡기준", ""), [-1.0])
                            st.session_state.ds_ou = parse_ou_line(r.get("언오버기준", ""), 2.5)
                            for obm in overseas_bookmakers:
                                st.session_state[f"ds_{obm}_h"] = safe_flt(r.get(f"{obm}_홈"), 0.0)
                                st.session_state[f"ds_{obm}_d"] = safe_flt(r.get(f"{obm}_무"), 0.0)
                                st.session_state[f"ds_{obm}_a"] = safe_flt(r.get(f"{obm}_원"), 0.0)
                            break

        if "ds_hc" not in st.session_state:
            st.session_state.ds_hc = [-1.0]
        if "ds_ou" not in st.session_state:
            st.session_state.ds_ou = 2.5

        with st.container(border=True):
            if not df_scan_raw.empty and "홈팀" in df_scan_raw.columns:
                st.markdown("##### 🔍 [기존 등록 경기 배당 & 기준점 불러와서 수정하기]")
                match_labels = ["➕ [새로운 경기 직접 입력]"] + [f"{r.get('홈팀', '')} vs {r.get('원정팀', '')} ({r.get('리그명', '')})" for _, r in df_scan_raw.iterrows()]
                st.selectbox(
                    "불러올 경기 선택 (선택 시 아래 배당과 핸디캡/언오버 기준점이 즉시 자동 반영)",
                    match_labels,
                    index=0,
                    key="sel_scan_loader",
                    on_change=on_scan_match_change
                )

            c_ds1, c_ds2, c_ds3 = st.columns(3)
            ds_season = scan_autocomplete_input(c_ds1, "시즌", ac_seasons, default_val="25-26", key="ds_season", placeholder="예: 25-26")
            ds_league = scan_autocomplete_input(c_ds2, "리그명", ac_leagues, default_val="PL", key="ds_league", placeholder="예: PL")
            ds_date = c_ds3.text_input("경기 날짜", value="25.08.30", key="ds_date")

            c_dt1, c_dt2 = st.columns(2)
            ds_home = scan_autocomplete_input(c_dt1, "홈팀명", ac_teams, default_val="", key="ds_home", placeholder="팀명 검색 또는 신규 입력 후 Enter")
            ds_away = scan_autocomplete_input(c_dt2, "원정팀명", ac_teams, default_val="", key="ds_away", placeholder="팀명 검색 또는 신규 입력 후 Enter")

            st.markdown("**🏢 배트맨 최종 배당 (필수)**")
            c_db1, c_db2, c_db3 = st.columns(3)
            ds_bh = c_db1.number_input("홈", value=0.0, step=0.01, min_value=0.0, key="ds_bh")
            ds_bd = c_db2.number_input("무", value=0.0, step=0.01, min_value=0.0, key="ds_bd")
            ds_ba = c_db3.number_input("원정", value=0.0, step=0.01, min_value=0.0, key="ds_ba")

            st.markdown("**🎯 경기별 핸디캡 & 언오버 기준점 (변동 시 여기서 수정 후 덮어쓰기)**")
            c_ds_ln1, c_ds_ln2 = st.columns([2, 1])
            ds_hc_lines = c_ds_ln1.multiselect(
                "핸디캡 기준점 (복수 선택 가능)",
                HC_OPTIONS,
                format_func=format_hc_label,
                key="ds_hc"
            )
            ds_ou_line = c_ds_ln2.selectbox(
                "언오버 기준점",
                OU_OPTIONS,
                key="ds_ou"
            )

            st.markdown("**🌐 주요 해외 북메이커 배당 (선택: 있는 것만 입력)**")
            ds_overseas_inputs = {}
            for i in range(0, len(overseas_bookmakers), 4):
                cols_ds_bm = st.columns(4)
                for j in range(4):
                    idx = i + j
                    if idx < len(overseas_bookmakers):
                        obm = overseas_bookmakers[idx]
                        with cols_ds_bm[j]:
                            with st.container(border=True):
                                st.caption(f"**{obm.upper()}**")
                                dh, dd, da = st.columns(3)
                                h_v = dh.number_input("홈", value=0.0, step=0.01, min_value=0.0, key=f"ds_{obm}_h")
                                d_v = dd.number_input("무", value=0.0, step=0.01, min_value=0.0, key=f"ds_{obm}_d")
                                a_v = da.number_input("원정", value=0.0, step=0.01, min_value=0.0, key=f"ds_{obm}_a")
                                ds_overseas_inputs[obm] = (h_v, d_v, a_v)

            col_add_btn, col_del_btn = st.columns([2, 1])
            with col_add_btn:
                if st.button("💾 [라운드스캔] 신규 등록 또는 기존 배당/기준점 덮어쓰기(수정)", type="primary", use_container_width=True, key="btn_single_save_scan"):
                    if ds_home.strip() and ds_away.strip():
                        from database import get_gspread_client
                        client = get_gspread_client()
                        if client:
                            try:
                                spreadsheet = client.open_by_key(spreadsheet_id)
                                ws_scan = spreadsheet.worksheet(scanner_sheet_name)
                                all_data = ws_scan.get_all_values()
                                header_row = all_data[0] if len(all_data) > 0 else []

                                base_info = [
                                    ds_season, ds_league, ds_date, ds_home.strip(), ds_away.strip(),
                                    ds_bh, ds_bd, ds_ba
                                ]
                                hc_save_str = format_hc_lines(ds_hc_lines if ds_hc_lines else [-1.0])
                                new_scan_row = build_scan_row_by_sheet_headers(
                                    header_row, base_info, ds_overseas_inputs, overseas_bookmakers,
                                    hc_str=hc_save_str, ou_val=float(ds_ou_line)
                                )

                                target_row_idx = None
                                if len(all_data) > 1:
                                    for r_i, row in enumerate(all_data[1:], start=2):
                                        if len(row) >= 5:
                                            r_home = str(row[3]).strip()
                                            r_away = str(row[4]).strip()
                                            if r_home == ds_home.strip() and r_away == ds_away.strip():
                                                target_row_idx = r_i
                                                break

                                if target_row_idx:
                                    end_col = col_num_to_letter(len(new_scan_row))
                                    ws_scan.update(f"A{target_row_idx}:{end_col}{target_row_idx}", [new_scan_row], value_input_option="USER_ENTERED")
                                    import time
                                    time.sleep(0.3)
                                    st.cache_data.clear()
                                    st.success(f"🔄 [{ds_home} vs {ds_away}] 기존 경기의 배당 및 기준점이 최신 데이터로 수정되었습니다!")
                                else:
                                    ws_scan.append_row(new_scan_row, value_input_option="USER_ENTERED", table_range="A1")
                                    import time
                                    time.sleep(0.3)
                                    st.cache_data.clear()
                                    st.success(f"🎉 [{ds_home} vs {ds_away}] 경기가 `라운드스캔` 시트에 신규 저장되었습니다!")

                                st.rerun()
                            except Exception as e:
                                st.error(f"저장 실패: {e}")
                    else:
                        st.warning("홈팀명과 원정팀명을 입력해 주세요.")

            with col_del_btn:
                if st.button("🗑️ [라운드스캔] 최근 등록 1경기 삭제", type="secondary", use_container_width=True, key="btn_del_single_scan"):
                    from database import get_gspread_client
                    client = get_gspread_client()
                    if client:
                        try:
                            spreadsheet = client.open_by_key(spreadsheet_id)
                            ws_scan = spreadsheet.worksheet(scanner_sheet_name)
                            all_rows = ws_scan.get_all_values()
                            if len(all_rows) > 1:
                                ws_scan.delete_rows(len(all_rows))
                                import time
                                time.sleep(0.3)
                                st.cache_data.clear()
                                st.success("🗑️ 최근 등록된 마지막 1경기가 삭제되었습니다.")
                                st.rerun()
                            else:
                                st.info("삭제할 데이터가 없습니다.")
                        except Exception as e:
                            st.error(f"삭제 실패: {e}")

    st.markdown("---")

    df_h2h_all_db = load_sheet_data(stats_sheet_name, spreadsheet_id)

    if df_scan_raw.empty:
        st.warning(f"⚠️ `{scanner_sheet_name}` 시트에 스캔할 경기 데이터가 없습니다. 위의 [자동화], [2단계 분할 입력] 또는 [1경기 직접 등록]을 통해 경기를 등록해 주세요.")
    else:
        AVG_LABEL = f"🌟 해외 {len(overseas_bookmakers)}개사 종합평균"
        ALL_CRITERIA_OPTIONS = ["배트맨"] + overseas_bookmakers + [AVG_LABEL]

        cached_dbs = {}
        for bm in bookmakers:
            cached_dbs[bm] = get_preprocessed_bm_db_v3(bm, spreadsheet_id)

        def count_matched_in_db(prep_db, h_val, d_val, a_val, ou_line=2.5):
            if not prep_db or h_val < 1.01 or d_val < 1.01 or a_val < 1.01:
                return 0, 0, 0, 0, 0, 0, 0
            try:
                h_arr, d_arr, a_arr = prep_db["h_arr"], prep_db["d_arr"], prep_db["a_arr"]
                cond = (
                    (h_arr >= h_val - tol) & (h_arr <= h_val + tol) &
                    (d_arr >= d_val - tol) & (d_arr <= d_val + tol) &
                    (a_arr >= a_val - tol) & (a_arr <= a_val + tol)
                )
                cnt = int(np.sum(cond))
                if cnt > 0:
                    m_res = prep_db["res_arr"][cond]
                    hw, dr, aw = int(np.sum(m_res == "홈승")), int(np.sum(m_res == "무승부")), int(np.sum(m_res == "원정승"))
                    v_goals = prep_db["tot_goals_arr"][cond]
                    v_goals = v_goals[v_goals >= 0]
                    ou_cnt = int(len(v_goals))
                    ov_cnt = int(np.sum(v_goals > ou_line)) if ou_cnt > 0 else 0
                    return cnt, hw, dr, aw, ou_cnt, ov_cnt, int(ou_cnt - ov_cnt)
            except Exception:
                pass
            return 0, 0, 0, 0, 0, 0, 0

        def get_matched_details_in_db(prep_db, h_val, d_val, a_val):
            if not prep_db or h_val < 1.01 or d_val < 1.01 or a_val < 1.01:
                return []
            try:
                h_arr, d_arr, a_arr = prep_db["h_arr"], prep_db["d_arr"], prep_db["a_arr"]
                cond = (
                    (h_arr >= h_val - tol) & (h_arr <= h_val + tol) &
                    (d_arr >= d_val - tol) & (d_arr <= d_val + tol) &
                    (a_arr >= a_val - tol) & (a_arr <= a_val + tol)
                )
                idxs = np.where(cond)[0]
                return [{
                    "날짜": prep_db["date_arr"][i],
                    "매치업": f"{prep_db['home_arr'][i]} vs {prep_db['away_arr'][i]}",
                    "당시배당(홈/무/원)": f"{h_arr[i]} / {d_arr[i]} / {a_arr[i]}",
                    "경기결과": prep_db["res_arr"][i]
                } for i in idxs]
            except Exception:
                return []

        matching_counts_summary = {crit: 0 for crit in ALL_CRITERIA_OPTIONS}
        detailed_match_records = {crit: [] for crit in ALL_CRITERIA_OPTIONS}

        for _, r in df_scan_raw.iterrows():
            r_home = str(r.get("홈팀", "")).strip()
            r_away = str(r.get("원정팀", "")).strip()
            r_lg = str(r.get("리그명", "")).strip()
            match_name_str = f"[{r_lg}] {r_home} vs {r_away}"

            bh = safe_flt(r.get("배트맨_홈"), 0.0)
            bd = safe_flt(r.get("배트맨_무"), 0.0)
            ba = safe_flt(r.get("배트맨_원"), 0.0)
            if bh >= 1.01 and bd >= 1.01 and ba >= 1.01:
                dets = get_matched_details_in_db(cached_dbs.get("배트맨"), bh, bd, ba)
                if dets:
                    matching_counts_summary["배트맨"] += len(dets)
                    for d in dets:
                        d["대상경기"] = match_name_str
                        detailed_match_records["배트맨"].append(d)

            valid_oh, valid_od, valid_oa = [], [], []
            for obm in overseas_bookmakers:
                oh = safe_flt(r.get(f"{obm}_홈"), 0.0)
                od = safe_flt(r.get(f"{obm}_무"), 0.0)
                oa = safe_flt(r.get(f"{obm}_원"), 0.0)
                if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                    valid_oh.append(oh)
                    valid_od.append(od)
                    valid_oa.append(oa)
                    dets = get_matched_details_in_db(cached_dbs.get(obm), oh, od, oa)
                    if dets:
                        matching_counts_summary[obm] += len(dets)
                        for d in dets:
                            d["대상경기"] = match_name_str
                            detailed_match_records[obm].append(d)

            if valid_oh:
                avg_oh = round(float(np.mean(valid_oh)), 2)
                avg_od = round(float(np.mean(valid_od)), 2)
                avg_oa = round(float(np.mean(valid_oa)), 2)
                if avg_oh >= 1.01 and avg_od >= 1.01 and avg_oa >= 1.01:
                    for obm in overseas_bookmakers:
                        dets = get_matched_details_in_db(cached_dbs.get(obm), avg_oh, avg_od, avg_oa)
                        if dets:
                            matching_counts_summary[AVG_LABEL] += len(dets)
                            for d in dets:
                                d["대상경기"] = match_name_str
                                detailed_match_records[AVG_LABEL].append(d)

        st.markdown("#### 📊 이번 라운드 경기들의 업체별 과거 동일배당 매칭 데이터 현황")

        badges = []
        for crit in ALL_CRITERIA_OPTIONS:
            cnt_val = matching_counts_summary[crit]
            if cnt_val > 0:
                color_bg, color_border, label_color, cnt_color = "#eff6ff", "#3b82f6", "#1e3a8a", "#2563eb"
            else:
                color_bg, color_border, label_color, cnt_color = "#f1f5f9", "#cbd5e1", "#334155", "#64748b"

            badges.append(
                f"<div style='background-color: {color_bg}; border: 1px solid {color_border}; border-radius: 6px; padding: 6px 12px; font-size: 13px; color: {label_color}; white-space: nowrap; display: inline-block;'>"
                f"<b style='color: {label_color};'>{crit}</b>: <span style='color: {cnt_color}; font-weight: bold;'>{cnt_val}건</span></div>"
            )

        badge_html = "<div style='display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px;'>" + "".join(badges) + "</div>"
        st.markdown(badge_html, unsafe_allow_html=True)

        with st.expander("🔍 [업체별 동일배당 매칭 상세 내역 검증기] (어떤 과거 경기가 카운팅되었는지 확인하기)", expanded=False):
            sel_inspect_bm = st.selectbox("상세 내역을 조회할 업체 선택", ALL_CRITERIA_OPTIONS, key="sel_inspect_bm_box")
            bm_records = detailed_match_records.get(sel_inspect_bm, [])

            if bm_records:
                st.success(f"📌 **[{sel_inspect_bm}]** 기준 총 **{len(bm_records)}건**의 과거 매칭 경기 내역입니다.")
                st.dataframe(pd.DataFrame(bm_records), use_container_width=True, hide_index=True)
            else:
                st.info(f"💡 **[{sel_inspect_bm}]** 시트에 이번 라운드 경기들과 일치하는 과거 동일배당 매칭 내역이 없습니다. (0건)")

        c_crit1, c_crit2 = st.columns([2, 3])
        with c_crit1:
            selected_radar_criteria = st.selectbox(
                "🎯 1, 2번 레이더 기준 북메이커(배당) 선택",
                ALL_CRITERIA_OPTIONS,
                index=0,
                key="sel_radar_criteria"
            )
        with c_crit2:
            st.caption(f"💡 현재 **[{selected_radar_criteria}]** 배당 및 각 경기에 저장된 **언오버 기준점**을 적용해 추천픽을 자동 계산합니다.")

        def run_round_scan(criteria_name):
            scanned_list = []

            for idx, r in df_scan_raw.iterrows():
                season = str(r.get("시즌", "25-26"))
                league = str(r.get("리그명", "PL"))
                m_date = str(r.get("경기날짜", "-"))
                home = str(r.get("홈팀", "")).strip()
                away = str(r.get("원정팀", "")).strip()

                if not home or not away:
                    continue

                row_hc_lines = parse_hc_lines(r.get("핸디캡기준", ""), [-1.0])
                row_ou_line = parse_ou_line(r.get("언오버기준", ""), 2.5)

                bh = safe_flt(r.get("배트맨_홈"), 0.0)
                bd = safe_flt(r.get("배트맨_무"), 0.0)
                ba = safe_flt(r.get("배트맨_원"), 0.0)

                all_bms_odds = {"배트맨": (bh, bd, ba)}
                valid_oh, valid_od, valid_oa = [], [], []

                for obm in overseas_bookmakers:
                    oh = safe_flt(r.get(f"{obm}_홈"), 0.0)
                    od = safe_flt(r.get(f"{obm}_무"), 0.0)
                    oa = safe_flt(r.get(f"{obm}_원"), 0.0)
                    all_bms_odds[obm] = (oh, od, oa)
                    if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                        valid_oh.append(oh)
                        valid_od.append(od)
                        valid_oa.append(oa)

                avg_oh = round(float(np.mean(valid_oh)), 2) if valid_oh else 0.0
                avg_od = round(float(np.mean(valid_od)), 2) if valid_od else 0.0
                avg_oa = round(float(np.mean(valid_oa)), 2) if valid_oa else 0.0

                match_cnt, win_prob, draw_prob, lose_prob = 0, 0.0, 0.0, 0.0
                ou_cnt, ov_cnt, un_cnt, over_prob, under_prob = 0, 0, 0, 0.0, 0.0
                crit_h, crit_d, crit_a = 0.0, 0.0, 0.0
                hw, dr, aw = 0, 0, 0

                if criteria_name == "배트맨":
                    crit_h, crit_d, crit_a = bh, bd, ba
                    if bh >= 1.01 and bd >= 1.01 and ba >= 1.01:
                        match_cnt, hw, dr, aw, ou_cnt, ov_cnt, un_cnt = count_matched_in_db(cached_dbs.get("배트맨"), bh, bd, ba, ou_line=row_ou_line)
                elif criteria_name in overseas_bookmakers:
                    crit_h, crit_d, crit_a = all_bms_odds.get(criteria_name, (0.0, 0.0, 0.0))
                    if crit_h >= 1.01 and crit_d >= 1.01 and crit_a >= 1.01:
                        match_cnt, hw, dr, aw, ou_cnt, ov_cnt, un_cnt = count_matched_in_db(cached_dbs.get(criteria_name), crit_h, crit_d, crit_a, ou_line=row_ou_line)
                elif criteria_name == AVG_LABEL:
                    crit_h, crit_d, crit_a = avg_oh, avg_od, avg_oa
                    if avg_oh >= 1.01 and avg_od >= 1.01 and avg_oa >= 1.01:
                        for obm in overseas_bookmakers:
                            c_m, c_hw, c_dr, c_aw, c_ou, c_ov, c_un = count_matched_in_db(cached_dbs.get(obm), avg_oh, avg_od, avg_oa, ou_line=row_ou_line)
                            match_cnt += c_m
                            hw += c_hw
                            dr += c_dr
                            aw += c_aw
                            ou_cnt += c_ou
                            ov_cnt += c_ov
                            un_cnt += c_un

                if match_cnt > 0:
                    win_prob = round((hw / match_cnt) * 100, 1)
                    draw_prob = round((dr / match_cnt) * 100, 1)
                    lose_prob = round((aw / match_cnt) * 100, 1)
                if ou_cnt > 0:
                    over_prob = round((ov_cnt / ou_cnt) * 100, 1)
                    under_prob = round((un_cnt / ou_cnt) * 100, 1)

                h2h_cnt, h2h_hw, h2h_dr, h2h_aw = 0, 0, 0, 0
                if not df_h2h_all_db.empty and "홈팀" in df_h2h_all_db.columns:
                    cond_h2h = ((df_h2h_all_db["홈팀"] == home) & (df_h2h_all_db["원정팀"] == away)) | \
                               ((df_h2h_all_db["홈팀"] == away) & (df_h2h_all_db["원정팀"] == home))
                    m_h2h = df_h2h_all_db[cond_h2h]
                    h2h_cnt = len(m_h2h)
                    for _, hr in m_h2h.iterrows():
                        hg = safe_flt(hr.get("전반득점_홈"), 0.0) + safe_flt(hr.get("후반득점_홈"), 0.0)
                        ag = safe_flt(hr.get("전반득점_원"), 0.0) + safe_flt(hr.get("후반득점_원", 0.0), 0.0)
                        if hr["홈팀"] == home:
                            if hg > ag: h2h_hw += 1
                            elif hg == ag: h2h_dr += 1
                            else: h2h_aw += 1
                        else:
                            if ag > hg: h2h_hw += 1
                            elif ag == hg: h2h_dr += 1
                            else: h2h_aw += 1

                diff_h = round(bh - avg_oh, 2) if (bh > 0 and avg_oh > 0) else 0.0
                tags = []

                if match_cnt >= 5 and (win_prob >= 70.0 or lose_prob >= 70.0):
                    tags.append(f"🔥 고승률({selected_radar_criteria})")
                if crit_h > 0 and crit_a > 0 and crit_h < crit_a and (draw_prob + lose_prob) >= 70.0 and match_cnt >= 5:
                    tags.append(f"⚡ 역배폭탄({selected_radar_criteria})")
                if ou_cnt >= 5 and over_prob >= 70.0:
                    tags.append(f"📈 {row_ou_line}오버({selected_radar_criteria})")
                if ou_cnt >= 5 and under_prob >= 70.0:
                    tags.append(f"📉 {row_ou_line}언더({selected_radar_criteria})")
                if diff_h >= 0.05:
                    tags.append("💰 배당 메리트")
                if h2h_cnt >= 2 and (h2h_hw == h2h_cnt or h2h_aw == h2h_cnt):
                    tags.append("⚔️ 천적 극상성")

                if not tags:
                    tags.append("일반 분석")

                scanned_list.append({
                    "season": season, "league": league, "date": m_date,
                    "home": home, "away": away,
                    "batman_odds": (bh, bd, ba),
                    "crit_odds": (crit_h, crit_d, crit_a),
                    "overseas_avg": (avg_oh, avg_od, avg_oa),
                    "all_odds": all_bms_odds,
                    "hc_lines": row_hc_lines,
                    "ou_line": row_ou_line,
                    "match_cnt": match_cnt,
                    "win_prob": win_prob, "draw_prob": draw_prob, "lose_prob": lose_prob,
                    "ou_cnt": ou_cnt, "ov_cnt": ov_cnt, "un_cnt": un_cnt,
                    "over_prob": over_prob, "under_prob": under_prob,
                    "h2h_cnt": h2h_cnt, "h2h_record": f"{h2h_cnt}전 {h2h_hw}승 {h2h_dr}무 {h2h_aw}패",
                    "diff_h": diff_h,
                    "tags": tags
                })

            return scanned_list

        scanned_results = run_round_scan(selected_radar_criteria)

        col_f1, col_f2, col_f3, col_f4, col_f5, col_f6, col_f7 = st.columns(7)
        f_all = col_f1.button("🌐 전체 경기 보기", use_container_width=True)
        f_high = col_f2.button("🔥 [고승률 TOP 5]", use_container_width=True)
        f_upset = col_f3.button("⚡ [역배폭탄 TOP 5]", use_container_width=True)
        f_over = col_f4.button("📈 [오버 TOP 5]", use_container_width=True)
        f_under = col_f5.button("📉 [언더 TOP 5]", use_container_width=True)
        f_value = col_f6.button("💰 [배당메리트 TOP 5]", use_container_width=True)
        f_h2h = col_f7.button("⚔️ [천적상성 TOP 5]", use_container_width=True)

        display_list = scanned_results
        filter_title = "📋 이번 라운드 전체 스캔 리스트"
        is_top5_view = False

        if f_high:
            display_list = [m for m in scanned_results if any("🔥 고승률" in t for t in m["tags"])]
            display_list = sorted(display_list, key=lambda x: (max(x["win_prob"], x["lose_prob"]), x["match_cnt"]), reverse=True)[:5]
            filter_title = f"🔥 [{selected_radar_criteria} 기준 고승률 / 주력픽 TOP 5] 추천 경기"
            is_top5_view = True
        elif f_upset:
            display_list = [m for m in scanned_results if any("⚡ 역배폭탄" in t for t in m["tags"])]
            display_list = sorted(display_list, key=lambda x: ((x["draw_prob"] + x["lose_prob"]), x["match_cnt"]), reverse=True)[:5]
            filter_title = f"⚡ [{selected_radar_criteria} 기준 역배 / 무승부 폭탄 주의픽 TOP 5] 추천 경기"
            is_top5_view = True
        elif f_over:
            display_list = [m for m in scanned_results if any("오버(" in t for t in m["tags"])]
            display_list = sorted(display_list, key=lambda x: (x["over_prob"], x["ou_cnt"]), reverse=True)[:5]
            filter_title = f"📈 [{selected_radar_criteria} 기준 오버 주력픽 TOP 5] 추천 경기"
            is_top5_view = True
        elif f_under:
            display_list = [m for m in scanned_results if any("언더(" in t for t in m["tags"])]
            display_list = sorted(display_list, key=lambda x: (x["under_prob"], x["ou_cnt"]), reverse=True)[:5]
            filter_title = f"📉 [{selected_radar_criteria} 기준 언더 주력픽 TOP 5] 추천 경기"
            is_top5_view = True
        elif f_value:
            display_list = [m for m in scanned_results if "💰 배당 메리트" in m["tags"]]
            display_list = sorted(display_list, key=lambda x: x["diff_h"], reverse=True)[:5]
            filter_title = "💰 [해외 대비 가치배당 / 메리트픽 TOP 5] 추천 경기"
            is_top5_view = True
        elif f_h2h:
            display_list = [m for m in scanned_results if "⚔️ 천적 극상성" in m["tags"]]
            display_list = sorted(display_list, key=lambda x: x["h2h_cnt"], reverse=True)[:5]
            filter_title = "⚔️ [상대전적 극상성 / 천적픽 TOP 5] 추천 경기"
            is_top5_view = True

        st.markdown("---")

        if is_top5_view:
            st.subheader(f"{filter_title} (총 {len(display_list)}경기)")
            if not display_list:
                st.info(f"💡 선택하신 조건({selected_radar_criteria})에 일치하는 추천 경기가 없습니다. (과거 매칭 5건 이상 및 확률 70% 이상 기준 미충족)")
            else:
                for i, item in enumerate(display_list):
                    with st.container(border=True):
                        c_head1, c_head2, c_head3 = st.columns([2, 3, 2])

                        with c_head1:
                            tag_badges = " ".join([f"`{t}`" for t in item["tags"]])
                            st.markdown(f"### #{i+1} {item['home']} vs {item['away']}")
                            st.caption(f"🏆 {item['league']} | 📅 {item['date']} | {tag_badges}")
                            st.caption(f"🎯 기준점: 핸디캡 `{format_hc_lines(item['hc_lines'])}` / 언오버 `{item['ou_line']}`")

                        with c_head2:
                            bh, bd, ba = item["batman_odds"]
                            oh, od, oa = item["overseas_avg"]
                            ch, cd, ca = item["crit_odds"]
                            diff_str = f"+{item['diff_h']}" if item['diff_h'] > 0 else f"{item['diff_h']}"

                            st.markdown(f"**🏢 배트맨 배당:** `{bh}` / `{bd}` / `{ba}` &nbsp;|&nbsp; **해외 평균:** `{oh}` / `{od}` / `{oa}` (편차: `{diff_str}`)")
                            st.markdown(f"🎯 **[{selected_radar_criteria} 동일배당 ({ch}/{cd}/{ca}) 승률 (과거 {item['match_cnt']}건)]**")
                            st.markdown(f"👉 홈승 **{item['win_prob']}%** / 무승부 **{item['draw_prob']}%** / 원정 **{item['lose_prob']}%**")
                            st.markdown(f"⚽ **{item['ou_line']} 언오버 (과거 {item['ou_cnt']}건):** 오버 **{item['over_prob']}%** ({item['ov_cnt']}회) / 언더 **{item['under_prob']}%** ({item['un_cnt']}회)")
                            st.caption(f"⚔️ **상대전적:** {item['h2h_record']}")

                        with c_head3:
                            st.markdown("<br>", unsafe_allow_html=True)
                            if st.button(f"👉 이 경기 즉시 분석/도표 생성", key=f"btn_scan_top5_{i}", type="primary", use_container_width=True):
                                st.session_state.selected_scan_match = item
                                st.session_state.t2_target_league = item["league"]
                                st.session_state.t2_home_team = item["home"]
                                st.session_state.t2_away_team = item["away"]
                                for bm in bookmakers:
                                    h_val, d_val, a_val = item["all_odds"].get(bm, (0.0, 0.0, 0.0))
                                    st.session_state[f"t2_{bm}_h"] = float(h_val)
                                    st.session_state[f"t2_{bm}_d"] = float(d_val)
                                    st.session_state[f"t2_{bm}_a"] = float(a_val)
                                st.session_state["t3_sel_hc_lines"] = item["hc_lines"]
                                st.session_state["t3_sel_ou_line"] = item["ou_line"]
                                st.session_state.sel_h2h_home = item["home"]
                                st.session_state.sel_h2h_away = item["away"]
                                st.session_state.inj_filter_team = item["home"]
                                st.rerun()

        else:
            st.subheader(f"📋 이번 라운드 전체 등록 경기 빠른 검색 & 원클릭 상세 분석 (총 {len(scanned_results)}경기)")

            f_col1, f_col2, f_col3 = st.columns([1.5, 1.5, 1])
            all_leagues = ["전체"] + sorted(list(set([m["league"] for m in scanned_results if m.get("league")])))
            with f_col1:
                selected_league = st.selectbox("🏆 리그 필터", all_leagues, key="filter_scan_league")
            with f_col2:
                search_team = st.text_input("🔍 팀명 검색 (홈/원정)", "", placeholder="예: 아스널, 맨시티", key="filter_scan_team")
            with f_col3:
                sort_option = st.selectbox("🔢 정렬 기준", ["등록순 (기본)", "배트맨 홈배당 낮은순", "배트맨 홈배당 높은순"], key="filter_scan_sort")

            filtered_matches = scanned_results.copy()
            if selected_league != "전체":
                filtered_matches = [m for m in filtered_matches if m["league"] == selected_league]
            if search_team.strip():
                t_term = search_team.strip().lower()
                filtered_matches = [m for m in filtered_matches if (t_term in m["home"].lower() or t_term in m["away"].lower())]

            if sort_option == "배트맨 홈배당 낮은순":
                filtered_matches = sorted(filtered_matches, key=lambda x: x["batman_odds"][0])
            elif sort_option == "배트맨 홈배당 높은순":
                filtered_matches = sorted(filtered_matches, key=lambda x: x["batman_odds"][0], reverse=True)

            st.caption(f"💡 검색 결과: 총 **{len(filtered_matches)}**경기 (전체 {len(scanned_results)}경기 중)")

            if not filtered_matches:
                st.info("검색 조건에 일치하는 경기가 없습니다.")
            else:
                summary_rows = []
                for m in filtered_matches:
                    bh, bd, ba = m["batman_odds"]
                    summary_rows.append({
                        "날짜": m["date"], "리그": m["league"], "홈팀": m["home"], "원정팀": m["away"],
                        "배트맨(홈)": bh, "배트맨(무)": bd, "배트맨(원)": ba,
                        "핸디캡기준": format_hc_lines(m["hc_lines"]),
                        "언오버기준": m["ou_line"],
                        "주요 레이더": ", ".join(m["tags"])
                    })

                st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, height=min(240, 36 * (len(summary_rows) + 1)), hide_index=True)
                st.markdown("#### 👉 상세 분석할 경기 선택")

                match_options = []
                for idx, m in enumerate(filtered_matches):
                    match_options.append((f"[{m['league']}] {m['date']} {m['home']} vs {m['away']}", idx))

                selected_label = st.selectbox("분석할 경기를 목록에서 선택하세요", options=[opt[0] for opt in match_options], key="scanner_match_selector")
                selected_match_idx = next(opt[1] for opt in match_options if opt[0] == selected_label)
                target_item = filtered_matches[selected_match_idx]

                with st.container():
                    bh, bd, ba = target_item["batman_odds"]
                    oh, od, oa = target_item["overseas_avg"]
                    ch, cd, ca = target_item["crit_odds"]
                    st.markdown(f"""
                    <div style="background-color: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px; margin-top: 10px; margin-bottom: 12px; color: #0f172a;">
                        <h4 style="margin: 0; color: #0f172a;">📌 [{target_item['league']}] {target_item['home']} (홈) vs {target_item['away']} (원정)</h4>
                        <p style="margin: 6px 0 0 0; color: #334155; font-size: 13px;">
                            배트맨 배당: <b style="color: #dc2626;">승 {bh}</b> | <b style="color: #059669;">무 {bd}</b> | <b style="color: #2563eb;">패 {ba}</b> &nbsp;|&nbsp; 
                            해외 평균: <b>{oh} / {od} / {oa}</b><br>
                            🎯 <b>저장된 기준점:</b> 핸디캡 <b>{format_hc_lines(target_item['hc_lines'])}</b> &nbsp;|&nbsp; 언오버 <b>{target_item['ou_line']}</b><br>
                            🎯 <b>{selected_radar_criteria} 동일배당 ({ch}/{cd}/{ca}) 승률 (과거 {target_item['match_cnt']}건):</b> 
                            홈 <b>{target_item['win_prob']}%</b> / 무 <b>{target_item['draw_prob']}%</b> / 원 <b>{target_item['lose_prob']}%</b><br>
                            ⚽ <b>{target_item['ou_line']} 언오버 (과거 {target_item['ou_cnt']}건):</b> 
                            오버 <b style="color: #dc2626;">{target_item['over_prob']}% ({target_item['ov_cnt']}회)</b> / 언더 <b style="color: #2563eb;">{target_item['under_prob']}% ({target_item['un_cnt']}회)</b>
                        </p>
                    </div>
                    """, unsafe_allow_html=True)

                    if st.button("👉 이 경기 즉시 분석/도표 생성 (탭 3, 5, 6 전송)", key=f"btn_send_fast_{selected_match_idx}", type="primary", use_container_width=True):
                        st.session_state.selected_scan_match = target_item
                        st.session_state.t2_target_league = target_item["league"]
                        st.session_state.t2_home_team = target_item["home"]
                        st.session_state.t2_away_team = target_item["away"]
                        for bm in bookmakers:
                            h_val, d_val, a_val = target_item["all_odds"].get(bm, (0.0, 0.0, 0.0))
                            st.session_state[f"t2_{bm}_h"] = float(h_val)
                            st.session_state[f"t2_{bm}_d"] = float(d_val)
                            st.session_state[f"t2_{bm}_a"] = float(a_val)
                        st.session_state["t3_sel_hc_lines"] = target_item["hc_lines"]
                        st.session_state["t3_sel_ou_line"] = target_item["ou_line"]
                        st.session_state.sel_h2h_home = target_item["home"]
                        st.session_state.sel_h2h_away = target_item["away"]
                        st.session_state.inj_filter_team = target_item["home"]
                        st.success(f"🎯 [{target_item['home']} vs {target_item['away']}] 경기가 분석 탭으로 전송되었습니다! (상단 탭 3, 5, 6 확인)")
                        st.rerun()
# ==================== PART 2 끝 ====================
