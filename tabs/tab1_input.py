# ==================== PART 1 시작 ====================
import difflib
import json
import re
import time
from datetime import datetime, timedelta, timezone
import requests
import gspread
import streamlit as st
import pandas as pd
from google.oauth2.service_account import Credentials
from database import save_match_data_to_sheets, load_sheet_data, get_gspread_client
from auto_scanner import (
    _encode_image_fast,
    get_ordered_gemini_models,
    render_gemini_model_tester,
    extract_odds_from_images,
)

# 리그명 별칭 그룹 (같은 그룹에 속한 표기를 내 구글 시트 기존 리그명으로 자동 통일)
LEAGUE_ALIAS_GROUPS = [
    ["PL", "EPL", "프리미어리그", "프리미어", "잉글랜드프리미어리그", "잉글랜드1부", "잉글랜드 1부", "영국1부", "Premier League"],
    ["챔피언십", "EFL챔피언십", "잉글랜드챔피언십", "잉글랜드2부", "잉글랜드 2부", "Championship"],
    ["라리가", "프리메라리가", "스페인라리가", "스페인1부", "스페인 1부", "La Liga", "LaLiga"],
    ["분데스리가", "독일분데스리가", "독일1부", "독일 1부", "Bundesliga"],
    ["세리에A", "세리에", "이탈리아세리에A", "이탈리아1부", "이탈리아 1부", "Serie A"],
    ["리그1", "리그앙", "프랑스리그1", "프랑스1부", "프랑스 1부", "Ligue 1"],
    ["에레디비시", "에레디비지에", "네덜란드1부", "네덜란드 1부", "Eredivisie"],
    ["포르투갈1부", "프리메이라리가", "포르투갈프리메이라리가", "포르투갈 1부", "포르투갈", "Primeira Liga"],
    ["튀르키예1부", "쉬페르리그", "터키1부", "터키 1부", "튀르키예 1부", "튀르키예", "Super Lig"],
    ["벨기에1부", "주필러리그", "벨기에주필러리그", "벨기에 1부", "벨기에", "Pro League"],
    ["UCL", "챔피언스리그", "챔스", "UEFA챔피언스리그", "유럽챔피언스리그", "Champions League"],
    ["UEL", "유로파리그", "유로파", "UEFA유로파리그", "Europa League"],
    ["UECL", "컨퍼런스리그", "유로파컨퍼런스리그", "UEFA컨퍼런스리그", "유로파컨퍼런스", "Conference League"],
]


def get_kst_today_str():
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%y.%m.%d")


@st.cache_data(ttl=300, show_spinner=False)
def get_sheet_autocomplete_options(spreadsheet_id):
    """구글 시트(경기내용·배트맨)에서 기존 시즌·리그명·팀명 목록을 중복 제거해 추출"""
    seasons_set, leagues_set, teams_set = set(), set(), set()

    for sheet_name in ["경기내용", "배트맨"]:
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
    if "26-27" not in seasons:
        seasons.insert(0, "26-27")
    if "25-26" not in seasons:
        seasons.append("25-26")

    leagues = sorted(leagues_set)
    if "PL" not in leagues:
        leagues.insert(0, "PL")

    teams = sorted(teams_set)
    return seasons, leagues, teams


def auto_match_sheet_team(raw_name, existing_teams):
    """추출된 팀명을 기존 구글 시트 팀명과 비교해 가장 비슷한 이름으로 자동 보정"""
    clean = str(raw_name).strip()
    if not clean or not existing_teams:
        return clean, "none"

    if clean in existing_teams:
        return clean, "exact"

    norm_raw = re.sub(r"\s+", "", clean).lower()
    norm_map = {re.sub(r"\s+", "", t).lower(): t for t in existing_teams}

    if norm_raw in norm_map:
        return norm_map[norm_raw], "auto"

    sub_candidates = []
    kr_core = re.sub(r"^[a-zA-Z]+", "", norm_raw)
    for n_sheet, orig_sheet in norm_map.items():
        if len(norm_raw) >= 2 and (norm_raw in n_sheet or n_sheet in norm_raw):
            sub_candidates.append((n_sheet, orig_sheet))
        elif len(kr_core) >= 2 and kr_core != norm_raw and kr_core in n_sheet:
            sub_candidates.append((n_sheet, orig_sheet))

    if sub_candidates:
        best = max(
            sub_candidates,
            key=lambda x: difflib.SequenceMatcher(None, norm_raw, x[0]).ratio(),
        )
        return best[1], "auto"

    close = difflib.get_close_matches(norm_raw, list(norm_map.keys()), n=1, cutoff=0.6)
    if close:
        return norm_map[close[0]], "auto"

    return clean, "none"


def auto_match_sheet_league(raw_league, existing_leagues):
    """추출된 리그명을 별칭 사전 + 기존 구글 시트 리그명 기준으로 자동 보정"""
    clean = str(raw_league or "").strip()
    if not clean:
        return "기타", "none"

    if existing_leagues and clean in existing_leagues:
        return clean, "exact"

    norm_raw = re.sub(r"\s+", "", clean).lower()
    norm_sheet = {re.sub(r"\s+", "", lg).lower(): lg for lg in (existing_leagues or [])}

    if norm_raw in norm_sheet:
        return norm_sheet[norm_raw], "auto"

    for grp in LEAGUE_ALIAS_GROUPS:
        norm_grp = [re.sub(r"\s+", "", g).lower() for g in grp]
        if norm_raw in norm_grp:
            for ng in norm_grp:
                if ng in norm_sheet:
                    return norm_sheet[ng], "auto"
            return grp[0], "none"

    close = difflib.get_close_matches(norm_raw, list(norm_sheet.keys()), n=1, cutoff=0.7)
    if close:
        return norm_sheet[close[0]], "auto"

    return clean, "none"


def normalize_match_date(raw_date, season_str="26-27"):
    """어떤 날짜 형식(12.19, 12/19, 2026-12-19 등)이든 시즌 기준 YY.MM.DD로 강제 통일"""
    s = str(raw_date or "").strip()
    if not s:
        return ""

    s_clean = re.sub(r"\d{1,2}:\d{2}(?::\d{2})?", " ", s)
    s_clean = re.sub(r"\([^)]*\)", " ", s_clean)

    m_full = re.search(r"(?:20)?(\d{2})\s*[./\-년]\s*(\d{1,2})\s*[./\-월]\s*(\d{1,2})", s_clean)
    if m_full:
        yy, mm, dd = int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            return f"{yy:02d}.{mm:02d}.{dd:02d}"

    m_md = re.search(r"(\d{1,2})\s*[./\-월]\s*(\d{1,2})", s_clean)
    if m_md:
        mm, dd = int(m_md.group(1)), int(m_md.group(2))
        if 1 <= mm <= 12 and 1 <= dd <= 31:
            m_s = re.search(r"(\d{2})\s*[-~/]\s*(\d{2})", str(season_str or ""))
            if m_s:
                y1, y2 = int(m_s.group(1)), int(m_s.group(2))
                yy = y1 if mm >= 7 else y2
            else:
                yy = (datetime.now(timezone.utc) + timedelta(hours=9)).year % 100
            return f"{yy:02d}.{mm:02d}.{dd:02d}"

    return s


def is_valid_match_date(date_str):
    return bool(re.match(r"^\d{2}\.\d{2}\.\d{2}$", str(date_str or "").strip()))


def make_row_check_label(lg_name, date_str, h_name, a_name, existing_leagues, existing_teams, h_status=None, a_status=None, lg_status=None):
    issues = []
    if existing_leagues and str(lg_name).strip() not in existing_leagues:
        issues.append("리그")
    if not is_valid_match_date(date_str):
        issues.append("날짜")
    if existing_teams:
        if str(h_name).strip() not in existing_teams:
            issues.append("홈")
        if str(a_name).strip() not in existing_teams:
            issues.append("원정")

    if issues:
        return f"⚠️ {'/'.join(issues)} 확인"
    if "auto" in (h_status, a_status, lg_status):
        return "🔄 자동보정(확인)"
    return "✅ 일치"


def autocomplete_input(container, label, options, default_val="", key=None, placeholder="선택 또는 직접 입력 후 Enter"):
    opts = list(options)
    if default_val and default_val not in opts:
        opts.insert(0, default_val)
    idx = opts.index(default_val) if (default_val and default_val in opts) else None
    try:
        val = container.selectbox(
            label,
            options=opts,
            index=idx,
            placeholder=placeholder,
            accept_new_options=True,
            key=key
        )
        return str(val).strip() if val is not None else ""
    except TypeError:
        val = container.text_input(label, value=default_val, placeholder=placeholder, key=key)
        return str(val).strip()


def _parse_int(val):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return max(0, int(round(val)))
    m = re.search(r"\d+", str(val))
    return max(0, int(m.group(0))) if m else None


def _parse_float(val, is_percent=False):
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        res = float(val)
    else:
        s = str(val).strip()
        if is_percent:
            mp = re.search(r"(\d+(?:\.\d+)?)\s*%", s)
            if mp:
                res = float(mp.group(1))
            else:
                m = re.search(r"\d+(?:\.\d+)?", s)
                if not m:
                    return None
                res = float(m.group(0))
        else:
            m = re.search(r"\d+(?:\.\d+)?", s)
            if not m:
                return None
            res = float(m.group(0))
    if is_percent:
        return round(min(100.0, max(0.0, res)), 1)
    return round(max(0.0, res), 2)


def _safe_odd(val):
    try:
        v = float(str(val).strip())
        return round(v, 2) if v >= 1.01 else 0.0
    except Exception:
        return 0.0


def _get_gspread_client_safe():
    client = get_gspread_client()
    if client:
        return client
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    if "gcp_service_account" in st.secrets:
        raw = st.secrets["gcp_service_account"]
        info = dict(raw) if not isinstance(raw, str) else json.loads(raw)
    elif "GCP_SERVICE_ACCOUNT_JSON" in st.secrets:
        raw = st.secrets["GCP_SERVICE_ACCOUNT_JSON"]
        info = dict(raw) if not isinstance(raw, str) else json.loads(raw)
    else:
        raise RuntimeError("Streamlit Secrets에 서비스 계정 정보가 없습니다.")
    creds = Credentials.from_service_account_info(info, scopes=scopes)
    return gspread.authorize(creds)


def save_team_mappings_to_sheet(spreadsheet_id, pairs):
    """(영문팀명, 시트한글팀명, 리그명) 목록을 '팀명매핑' 시트에 저장/갱신"""
    client = _get_gspread_client_safe()
    ws = client.open_by_key(spreadsheet_id).worksheet("팀명매핑")
    vals = ws.get_all_values()
    if not vals:
        vals = [["영문팀명", "시트한글팀명", "리그명"]]

    header = vals[0]
    rows = [r + [""] * max(0, 3 - len(r)) for r in vals[1:] if r and str(r[0]).strip()]
    idx_map = {str(r[0]).strip().lower(): i for i, r in enumerate(rows)}

    for en_nm, kr_nm, lg_nm in pairs:
        en_c, kr_c, lg_c = str(en_nm).strip(), str(kr_nm).strip(), str(lg_nm).strip()
        if not en_c or not kr_c:
            continue
        k = en_c.lower()
        if k in idx_map:
            rows[idx_map[k]] = [en_c, kr_c, lg_c or rows[idx_map[k]][2]]
        else:
            idx_map[k] = len(rows)
            rows.append([en_c, kr_c, lg_c])

    out = [header[:3]] + [r[:3] for r in rows]
    ws.clear()
    ws.update(f"A1:C{len(out)}", out, value_input_option="USER_ENTERED")
    st.cache_data.clear()


def _extract_bms_from_row(row, target_bms):
    found = {}
    for bm in target_bms:
        oh = _safe_odd(row.get(f"{bm}_홈", 0.0))
        od = _safe_odd(row.get(f"{bm}_무", 0.0))
        oa = _safe_odd(row.get(f"{bm}_원", 0.0))
        if oh > 0 and od > 0 and oa > 0:
            found[bm] = (oh, od, oa)
    return found


def load_odds_from_auto_sheet(spreadsheet_id, home, away, target_bms):
    """'피나클자동' 시트에서 팀명매핑을 활용해 현재 경기의 마감 배당을 찾아 반환"""
    df_auto = load_sheet_data("피나클자동", spreadsheet_id)
    if df_auto is None or df_auto.empty or "홈팀(영문)" not in df_auto.columns:
        return {}, ""

    en_to_kr = {}
    try:
        df_map = load_sheet_data("팀명매핑", spreadsheet_id)
        if df_map is not None and not df_map.empty and "영문팀명" in df_map.columns:
            for _, mr in df_map.iterrows():
                en_v = str(mr.get("영문팀명", "")).strip().lower()
                kr_v = str(mr.get("시트한글팀명", "")).strip()
                if en_v and kr_v:
                    en_to_kr[en_v] = kr_v
    except Exception:
        pass

    nh = re.sub(r"\s+", "", str(home)).lower()
    na = re.sub(r"\s+", "", str(away)).lower()
    if not nh or not na:
        return {}, ""

    for _, r in df_auto.iloc[::-1].iterrows():
        en_h = str(r.get("홈팀(영문)", "")).strip()
        en_a = str(r.get("원정팀(영문)", "")).strip()
        kr_h = en_to_kr.get(en_h.lower(), en_h)
        kr_a = en_to_kr.get(en_a.lower(), en_a)
        if re.sub(r"\s+", "", kr_h).lower() == nh and re.sub(r"\s+", "", kr_a).lower() == na:
            found = _extract_bms_from_row(r, target_bms)
            status = str(r.get("상태", "")).strip()
            return found, status

    return {}, ""


def load_odds_from_scan_sheet(spreadsheet_id, home, away, target_bms):
    """'라운드스캔' 시트에서 현재 경기(홈팀 vs 원정팀)의 저장된 배당을 찾아 반환 (보조용)"""
    df_scan = load_sheet_data("라운드스캔", spreadsheet_id)
    if df_scan is None or df_scan.empty or "홈팀" not in df_scan.columns:
        return {}

    nh = re.sub(r"\s+", "", str(home)).lower()
    na = re.sub(r"\s+", "", str(away)).lower()
    if not nh or not na:
        return {}

    for _, r in df_scan.iloc[::-1].iterrows():
        rh = re.sub(r"\s+", "", str(r.get("홈팀", ""))).lower()
        ra = re.sub(r"\s+", "", str(r.get("원정팀", ""))).lower()
        if rh == nh and ra == na:
            return _extract_bms_from_row(r, target_bms)

    return {}


def render_overseas_odds_ai_box(key_prefix, spreadsheet_id, home, away, target_bms, odds_key_fn):
    """해외 배당 자동 입력: 1순위 오즈포탈 -> 2순위 보조사이트(빈칸) -> 3순위 피나클자동(빈칸) + 영문↔한글 매핑/수정"""
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
    msg_key = f"{key_prefix}_odds_ai_msg"

    def _apply_odds_dict(found_odds, fill_only_empty=True):
        applied, skipped = [], []
        for bm, (oh, od, oa) in found_odds.items():
            kh, kd, ka = odds_key_fn(bm)
            cur_h = float(st.session_state.get(kh, 0.0) or 0.0)
            if (not fill_only_empty) or cur_h <= 0.0:
                st.session_state[kh] = float(oh)
                st.session_state[kd] = float(od)
                st.session_state[ka] = float(oa)
                applied.append(bm)
            else:
                skipped.append(bm)
        return applied, skipped

    with st.container(border=True):
        st.markdown("**🌐 해외 배당 자동 입력 (1순위 오즈포탈 ➔ 2순위 보조 스샷 ➔ 3순위 피나클자동)**")

        # 1~2순위: 스샷 AI
        c_up1, c_up2 = st.columns(2)
        with c_up1:
            op_files = st.file_uploader(
                "🥇 1순위: 오즈포탈 스샷 (최우선 반영)",
                type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                key=f"{key_prefix}_op_uploader",
            )
        with c_up2:
            sub_files = st.file_uploader(
                "🥈 2순위: 보조 사이트 스샷 (빈칸만 채우기)",
                type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                key=f"{key_prefix}_sub_uploader",
            )

        if st.button("🤖 [1·2순위] 스샷에서 해외 배당 읽어 자동 채우기", type="primary", use_container_width=True, key=f"{key_prefix}_btn_odds_ai"):
            if not gemini_api_key:
                st.error("Secrets에 `GEMINI_API_KEY`가 등록되어 있지 않습니다.")
            elif not op_files and not sub_files:
                st.warning("1순위(오즈포탈) 또는 2순위(보조 사이트) 스샷을 1장 이상 올려주세요.")
            else:
                with st.spinner("Gemini AI가 해외 배당 스샷을 읽고 있습니다..."):
                    try:
                        filled_bms = []
                        bm_lookup = {b.lower(): b for b in target_bms}

                        # 1순위: 오즈포탈 스샷 (무조건 우선 덮어쓰기)
                        if op_files:
                            ex_op = extract_odds_from_images(gemini_api_key, op_files, target_bms)
                            for item in ex_op:
                                for bm_raw, vals in item.get("odds", {}).items():
                                    bm_key = bm_lookup.get(str(bm_raw).strip().lower())
                                    if bm_key and isinstance(vals, list) and len(vals) == 3:
                                        oh, od, oa = _safe_odd(vals[0]), _safe_odd(vals[1]), _safe_odd(vals[2])
                                        if oh > 0 and od > 0 and oa > 0:
                                            kh, kd, ka = odds_key_fn(bm_key)
                                            st.session_state[kh] = oh
                                            st.session_state[kd] = od
                                            st.session_state[ka] = oa
                                            if bm_key not in filled_bms:
                                                filled_bms.append(bm_key)

                        # 2순위: 보조 사이트 스샷 (빈칸만 채우기)
                        if sub_files:
                            ex_sub = extract_odds_from_images(gemini_api_key, sub_files, target_bms)
                            for item in ex_sub:
                                for bm_raw, vals in item.get("odds", {}).items():
                                    bm_key = bm_lookup.get(str(bm_raw).strip().lower())
                                    if bm_key and isinstance(vals, list) and len(vals) == 3:
                                        kh, kd, ka = odds_key_fn(bm_key)
                                        cur_h = float(st.session_state.get(kh, 0.0) or 0.0)
                                        if cur_h <= 0.0:
                                            oh, od, oa = _safe_odd(vals[0]), _safe_odd(vals[1]), _safe_odd(vals[2])
                                            if oh > 0 and od > 0 and oa > 0:
                                                st.session_state[kh] = oh
                                                st.session_state[kd] = od
                                                st.session_state[ka] = oa
                                                if bm_key not in filled_bms:
                                                    filled_bms.append(bm_key)

                        if filled_bms:
                            st.session_state[msg_key] = f"✅ 스샷에서 총 {len(filled_bms)}개사({', '.join(filled_bms)}) 배당 입력 완료!"
                            st.rerun()
                        else:
                            st.warning("이미지에서 새로 채울 수 있는 해외 배당을 찾지 못했습니다.")
                    except Exception as e:
                        st.error(f"AI 분석 오류: {e}")

        st.divider()

        # 3순위: 피나클자동 마감 배당 (기본: 빈칸만 채우기)
        c_btn1, c_btn2 = st.columns([1.4, 1.6])
        with c_btn2:
            fill_only_empty = st.checkbox(
                "빈칸(0.0)만 채우기 (1·2순위 최종배당 보호)",
                value=True,
                key=f"{key_prefix}_auto_empty_only",
            )
        with c_btn1:
            if st.button("🥉 [3순위] 피나클자동 마감 배당 불러오기", use_container_width=True, key=f"{key_prefix}_btn_load_auto"):
                found_odds, st_lbl = load_odds_from_auto_sheet(spreadsheet_id, home, away, target_bms)
                src_name = f"피나클자동({st_lbl})" if st_lbl else "피나클자동"
                if not found_odds:
                    found_odds = load_odds_from_scan_sheet(spreadsheet_id, home, away, target_bms)
                    src_name = "라운드스캔"

                if not found_odds:
                    st.warning(f"자동 매칭 실패: [{home} vs {away}] — 아래 '🔗 영문↔한글 팀명 수동 연결 & 수정'에서 1번만 연결해 두세요.")
                else:
                    applied, skipped = _apply_odds_dict(found_odds, fill_only_empty=fill_only_empty)
                    if applied:
                        skip_txt = f" / 기존값 유지 {len(skipped)}개사" if skipped else ""
                        st.session_state[msg_key] = f"✅ `{src_name}`에서 {len(applied)}개사({', '.join(applied)}) 입력 완료!{skip_txt}"
                        st.rerun()
                    else:
                        st.info(f"ℹ️ `{src_name}` 경기를 찾았지만, 대상 업체({', '.join(skipped)})에 이미 1·2순위 값이 있어 모두 유지했습니다.")

        with st.expander("🔗 영문↔한글 팀명 수동 연결 & 수정 (`팀명매핑` 시트 영구 저장)", expanded=False):
            df_auto = load_sheet_data("피나클자동", spreadsheet_id)
            df_map = load_sheet_data("팀명매핑", spreadsheet_id)
            _, _, ac_teams = get_sheet_autocomplete_options(spreadsheet_id)

            en_to_kr_cur = {}
            en_to_lg_cur = {}
            if df_map is not None and not df_map.empty and "영문팀명" in df_map.columns:
                for _, mr in df_map.iterrows():
                    ev = str(mr.get("영문팀명", "")).strip()
                    kv = str(mr.get("시트한글팀명", "")).strip()
                    lv = str(mr.get("리그명", "")).strip()
                    if ev:
                        en_to_kr_cur[ev] = kv
                        en_to_lg_cur[ev] = lv

            tab_m1, tab_m2 = st.tabs(["① 현재 경기와 바로 연결", "② 영문 팀명 개별 지정/수정"])

            with tab_m1:
                if df_auto is None or df_auto.empty or "홈팀(영문)" not in df_auto.columns:
                    st.info("`피나클자동` 시트에 수집된 경기가 아직 없습니다.")
                else:
                    options_lbl, row_list = [], []
                    for _, r in df_auto.iloc[::-1].iterrows():
                        st_t = str(r.get("상태", "")).strip()
                        lg_t = str(r.get("리그명", "")).strip()
                        tm_t = str(r.get("시작시간(KST)", "")).strip()
                        eh_t = str(r.get("홈팀(영문)", "")).strip()
                        ea_t = str(r.get("원정팀(영문)", "")).strip()
                        if eh_t and ea_t:
                            options_lbl.append(f"[{st_t}] {lg_t} {tm_t} | {eh_t} vs {ea_t}")
                            row_list.append(r)

                    if options_lbl:
                        sel_idx = st.selectbox(
                            f"현재 경기 [{home} vs {away}]와 일치하는 영문 경기 선택 (없으면 선택 안 함)",
                            options=range(len(options_lbl)),
                            index=None,
                            placeholder="일치하는 경기가 있을 때만 선택하세요",
                            format_func=lambda i: options_lbl[i],
                            key=f"{key_prefix}_sel_auto_match",
                        )
                        if sel_idx is not None:
                            sel_row = row_list[sel_idx]
                            en_h = str(sel_row.get("홈팀(영문)", "")).strip()
                            en_a = str(sel_row.get("원정팀(영문)", "")).strip()
                            lg_v = str(sel_row.get("리그명", "")).strip()
                            st.caption(f"연결 미리보기: `{en_h}` ➔ **{home}** / `{en_a}` ➔ **{away}**")

                            if st.button("🔗 팀명매핑 저장 + 빈칸 배당 불러오기", type="primary", use_container_width=True, key=f"{key_prefix}_btn_save_map"):
                                if not str(home).strip() or not str(away).strip():
                                    st.warning("먼저 홈팀과 원정팀 한글 이름이 입력되어 있어야 합니다.")
                                else:
                                    try:
                                        save_team_mappings_to_sheet(spreadsheet_id, [(en_h, home, lg_v), (en_a, away, lg_v)])
                                        found_odds = _extract_bms_from_row(sel_row, target_bms)
                                        applied, skipped = _apply_odds_dict(found_odds, fill_only_empty=fill_only_empty)
                                        skip_txt = f" (기존값 유지 {len(skipped)}개사)" if skipped else ""
                                        st.session_state[msg_key] = f"✅ 팀명매핑 저장({en_h}→{home}, {en_a}→{away}) & {len(applied)}개사 입력 완료!{skip_txt}"
                                        st.rerun()
                                    except Exception as e:
                                        st.error(f"팀명매핑 저장 오류: {e}")

            with tab_m2:
                en_team_league = dict(en_to_lg_cur)
                if df_auto is not None and not df_auto.empty and "홈팀(영문)" in df_auto.columns:
                    for _, r in df_auto.iterrows():
                        lg_t = str(r.get("리그명", "")).strip()
                        for col_en in ["홈팀(영문)", "원정팀(영문)"]:
                            ev = str(r.get(col_en, "")).strip()
                            if ev and ev not in en_team_league:
                                en_team_league[ev] = lg_t

                en_choices = sorted(en_team_league.keys())
                if not en_choices:
                    st.info("매핑할 영문 팀명이 아직 없습니다.")
                else:
                    c_m1, c_m2 = st.columns(2)
                    sel_en = c_m1.selectbox(
                        "영문 팀명 선택 (`피나클자동` / 기존 매핑)",
                        options=en_choices,
                        index=None,
                        placeholder="수정할 영문 팀명 선택",
                        format_func=lambda e: f"{e} (현재: {en_to_kr_cur.get(e, '미매핑')})",
                        key=f"{key_prefix}_fix_en_tm",
                    )
                    cur_kr = en_to_kr_cur.get(sel_en, "") if sel_en else ""
                    new_kr = autocomplete_input(
                        c_m2,
                        "내 구글 시트 한글 팀명 선택 (또는 직접 입력)",
                        ac_teams,
                        default_val=cur_kr,
                        key=f"{key_prefix}_fix_kr_tm_{sel_en or 'none'}",
                        placeholder="기존 시트 팀명 검색 또는 직접 입력",
                    )
                    if st.button("💾 선택한 영문 팀명 매핑 저장/수정", use_container_width=True, key=f"{key_prefix}_btn_fix_single_map"):
                        if not sel_en or not new_kr:
                            st.warning("영문 팀명과 한글 팀명을 모두 선택/입력해 주세요.")
                        else:
                            try:
                                save_team_mappings_to_sheet(
                                    spreadsheet_id,
                                    [(sel_en, new_kr, en_team_league.get(sel_en, ""))],
                                )
                                st.session_state[msg_key] = f"✅ 팀명매핑 저장 완료: `{sel_en}` ➔ **{new_kr}**"
                                st.rerun()
                            except Exception as e:
                                st.error(f"팀명매핑 저장 오류: {e}")

        if msg_key in st.session_state:
            st.success(st.session_state.pop(msg_key))


def extract_fotmob_stats_from_images(gemini_api_key, uploaded_files, home_hint="", away_hint=""):
    """FotMob 경기 스탯/스코어/라인업 스샷에서 인게임 스탯 JSON 추출 (선택 모델 최우선 + 8개 예비 전환)"""
    hint_line = ""
    if home_hint or away_hint:
        hint_line = f"- 참고 경기 정보: 홈팀='{home_hint}', 원정팀='{away_hint}' (영문/약칭으로 표시되어 있어도 이 기준으로 홈/원정을 맞춰줘.)\n"

    prompt = f"""
너는 풋몹(FotMob) 축구 경기 통계 스크린샷 분석 전문가야.
첨부된 이미지(경기 스코어/타임라인, 라인업 포메이션, 통계 탭 등 1장 이상)에서 아래 항목을 추출해 JSON 객체 1개로만 응답해줘.

[추출 규칙]
{hint_line}- 기본적으로 왼쪽 숫자가 home(홈팀), 오른쪽 숫자가 away(원정팀)야.
- 전/후반 득점: 전반 종료 스코어(HT)와 최종 스코어(FT)가 보이면 전반 득점은 HT 그대로, 후반 득점은 (FT - HT)로 계산해. 득점 시간 목록만 보이면 45분 이하(45+ 포함)는 전반, 46분 이후(90+ 포함)는 후반으로 계산해.
- 포메이션(전술): "4-2-3-1", "4-3-3" 같은 형식 문자열로 추출해.
- 패스 성공률(Accurate passes): "412 (86%)"처럼 횟수와 퍼센트가 같이 적혀 있으면 퍼센트 숫자(86.0)만 넣어줘.
- 점유율(Ball possession): % 기호 뺀 숫자(예: 58.0)만 넣어줘.
- 기대 득점(xG / Expected goals): 소수점 숫자(예: 1.84) 그대로 넣어줘.
- 경고(Yellow cards)와 퇴장(Red cards): 해당 행이 화면에 보이고 값이 0이면 0으로 넣어줘.
- 이미지에 보이지 않는 항목은 반드시 null로 두고, 절대 추측해서 채우지 마.

반드시 아래 JSON 객체 형식으로만 응답해 (설명 없이 순수 JSON만):
{{
  "home_1h": null, "home_2h": null, "away_1h": null, "away_2h": null,
  "home_tac": null, "away_tac": null,
  "home_shots": null, "away_shots": null,
  "home_sot": null, "away_sot": null,
  "home_poss": null, "away_poss": null,
  "home_pass": null, "away_pass": null,
  "home_yc": null, "away_yc": null,
  "home_rc": null, "away_rc": null,
  "home_xg": null, "away_xg": null
}}
"""
    parts = [{"text": prompt}]
    for f in uploaded_files:
        parts.append({
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": _encode_image_fast(f),
            }
        })

    payload_fast = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    payload_json = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": 4096,
            "responseMimeType": "application/json",
        },
    }
    payload_plain = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 4096},
    }

    candidate_models = get_ordered_gemini_models(gemini_api_key)
    errors = []
    raw_text = ""

    for m_name in candidate_models[:8]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={gemini_api_key}"
        try:
            resp = requests.post(url, json=payload_fast, timeout=45)
            if resp.status_code == 400:
                resp = requests.post(url, json=payload_json, timeout=45)
            if resp.status_code == 400:
                resp = requests.post(url, json=payload_plain, timeout=45)
            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates") or []
                if cands:
                    resp_parts = (cands[0].get("content") or {}).get("parts", [])
                    chunks = [p.get("text", "") for p in resp_parts if p.get("text") and not p.get("thought")]
                    if not chunks:
                        chunks = [p.get("text", "") for p in resp_parts if p.get("text")]
                    raw_text = "\n".join(chunks).strip()
                    if raw_text:
                        break
                errors.append(f"[{m_name}] 빈 응답")
            else:
                errors.append(f"[{m_name}] HTTP {resp.status_code}: {resp.text[:150]}")
        except Exception as e:
            errors.append(f"[{m_name}] {e}")

    if not raw_text:
        raise RuntimeError(" / ".join(errors))

    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.IGNORECASE)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if not match:
        raise ValueError("AI 응답에서 JSON 데이터를 찾지 못했습니다.")
    return json.loads(match.group(0))


def apply_fotmob_stats_to_state(stats_json, key_map):
    int_fields = {
        "home_1h", "home_2h", "away_1h", "away_2h",
        "home_shots", "away_shots", "home_sot", "away_sot",
        "home_yc", "away_yc", "home_rc", "away_rc",
    }
    pct_fields = {"home_poss", "away_poss", "home_pass", "away_pass"}
    flt_fields = {"home_xg", "away_xg"}
    str_fields = {"home_tac", "away_tac"}

    filled = 0
    for field, target_key in key_map.items():
        if field not in stats_json:
            continue
        raw = stats_json.get(field)
        if field in int_fields:
            parsed = _parse_int(raw)
            if parsed is not None:
                st.session_state[target_key] = parsed
                filled += 1
        elif field in pct_fields:
            parsed = _parse_float(raw, is_percent=True)
            if parsed is not None:
                st.session_state[target_key] = parsed
                filled += 1
        elif field in flt_fields:
            parsed = _parse_float(raw, is_percent=False)
            if parsed is not None:
                st.session_state[target_key] = parsed
                filled += 1
        elif field in str_fields:
            if raw is not None:
                s = str(raw).strip()
                if s and s.lower() not in ("null", "none"):
                    st.session_state[target_key] = s
                    filled += 1
    return filled


def render_fotmob_ai_box(key_prefix, key_map, home_hint="", away_hint=""):
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
    msg_key = f"{key_prefix}_fotmob_msg"

    with st.container(border=True):
        st.markdown("**📸 풋몹(FotMob) 스샷 AI 자동 입력**")
        st.caption("스코어/라인업/세부 스탯 스샷을 1~3장 올리면 보이는 항목만 자동으로 채워줍니다. (안 보이는 항목은 기존 값 유지)")
        up_files = st.file_uploader(
            "풋몹 스크린샷 업로드 (여러 장 가능)",
            type=["png", "jpg", "jpeg", "webp"],
            accept_multiple_files=True,
            key=f"{key_prefix}_fotmob_uploader",
        )
        if st.button("🤖 스샷에서 스탯 읽어서 아래 칸 자동 채우기", use_container_width=True, key=f"{key_prefix}_btn_fotmob_ai"):
            if not gemini_api_key:
                st.error("Secrets에 `GEMINI_API_KEY`가 등록되어 있지 않습니다.")
            elif not up_files:
                st.warning("먼저 풋몹 스크린샷 이미지를 올려주세요.")
            else:
                with st.spinner("Gemini AI가 풋몹 스샷에서 스탯을 읽고 있습니다..."):
                    try:
                        stats_json = extract_fotmob_stats_from_images(gemini_api_key, up_files, home_hint, away_hint)
                        filled = apply_fotmob_stats_to_state(stats_json, key_map)
                        if filled > 0:
                            st.session_state[msg_key] = f"✅ 풋몹 스탯 {filled}개 항목 자동 입력 완료! 아래 숫자를 확인한 뒤 저장하세요."
                            st.rerun()
                        else:
                            st.warning("이미지에서 읽을 수 있는 스탯 항목을 찾지 못했습니다. 숫자가 선명하게 보이도록 다시 캡처해 주세요.")
                    except Exception as e:
                        st.error(f"AI 분석 오류: {e}")

        if msg_key in st.session_state:
            st.success(st.session_state.pop(msg_key))


def render_wisetoto_queue_ai_box(ac_leagues, ac_teams, overseas_bms, selected_overseas):
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
    existing_leagues = set(ac_leagues)
    existing_teams = set(ac_teams)

    if "t1_wt_df" not in st.session_state:
        st.session_state.t1_wt_df = pd.DataFrame()

    def _refresh_checks(df_target):
        df_target["체크"] = [
            make_row_check_label(
                r.get("리그명", ""),
                r.get("경기날짜", ""),
                r.get("홈팀", ""),
                r.get("원정팀", ""),
                existing_leagues,
                existing_teams,
            )
            for _, r in df_target.iterrows()
        ]
        return df_target

    with st.expander("📸 [AI 자동화] 와이즈토토 스샷으로 경기 목록 일괄 등록 (리그·날짜·팀명 자동 보정 & 수정)", expanded=True):
        st.caption("스샷을 올리면 내 구글 시트 기준으로 리그명·팀명을 자동 보정하고, 날짜도 적용 시즌 기준 YY.MM.DD로 자동 통일합니다.")
        c_wt1, c_wt2 = st.columns([2, 1])
        wt_files = c_wt1.file_uploader(
            "와이즈토토 스크린샷 업로드 (여러 장 가능)",
            type=["png", "jpg", "jpeg", "webp"],
            accept_multiple_files=True,
            key="t1_wt_uploader",
        )
        wt_season = c_wt2.text_input("적용 시즌", value="26-27", key="t1_wt_season")

        if st.button("🤖 와이즈토토 스샷에서 경기 목록 추출하기", type="primary", use_container_width=True, key="btn_t1_wt_ocr"):
            if not gemini_api_key:
                st.error("Secrets에 `GEMINI_API_KEY`가 등록되어 있지 않습니다.")
            elif not wt_files:
                st.warning("먼저 와이즈토토 스크린샷을 올려주세요.")
            else:
                with st.spinner("Gemini AI가 와이즈토토 스샷을 읽고 리그·날짜·팀명을 자동 보정 중..."):
                    try:
                        extracted = extract_odds_from_images(gemini_api_key, wt_files, overseas_bms)
                        rows = []
                        for item in extracted:
                            lg_name, lg_st = auto_match_sheet_league(item.get("league", ""), existing_leagues)
                            dt_norm = normalize_match_date(item.get("date", ""), wt_season)
                            h_name, h_st = auto_match_sheet_team(item.get("home", ""), existing_teams)
                            a_name, a_st = auto_match_sheet_team(item.get("away", ""), existing_teams)
                            b_odds = (item.get("odds") or {}).get("배트맨", [0.0, 0.0, 0.0])
                            if not (isinstance(b_odds, list) and len(b_odds) == 3):
                                b_odds = [0.0, 0.0, 0.0]
                            rows.append({
                                "등록": True,
                                "체크": make_row_check_label(
                                    lg_name, dt_norm, h_name, a_name,
                                    existing_leagues, existing_teams,
                                    h_status=h_st, a_status=a_st, lg_status=lg_st,
                                ),
                                "시즌": wt_season,
                                "리그명": lg_name,
                                "경기날짜": dt_norm,
                                "홈팀": h_name,
                                "원정팀": a_name,
                                "배트맨_홈": _safe_odd(b_odds[0]),
                                "배트맨_무": _safe_odd(b_odds[1]),
                                "배트맨_원": _safe_odd(b_odds[2]),
                            })
                        if rows:
                            df_wt = pd.DataFrame(rows).sort_values(["리그명", "경기날짜"]).reset_index(drop=True)
                            st.session_state.t1_wt_df = df_wt
                            st.session_state.pop("t1_wt_league_filter", None)
                            st.success(f"🎉 총 {len(df_wt)}경기 추출 & 시트 기준(리그·날짜·팀명) 자동 보정 완료!")
                            st.rerun()
                        else:
                            st.warning("이미지에서 경기를 찾지 못했습니다.")
                    except Exception as e:
                        st.error(f"AI 분석 오류: {e}")

        if not st.session_state.t1_wt_df.empty:
            found_leagues = sorted(st.session_state.t1_wt_df["리그명"].dropna().astype(str).unique().tolist())
            sel_wt_leagues = st.multiselect(
                "🏆 대기열에 넣을 리그 선택 (시트에 안 쓰는 리그는 X 눌러 제외)",
                options=found_leagues,
                default=found_leagues,
                key="t1_wt_league_filter",
            )

            df_view = (
                st.session_state.t1_wt_df[st.session_state.t1_wt_df["리그명"].isin(sel_wt_leagues)]
                .sort_values(["리그명", "경기날짜"])
                .reset_index(drop=True)
            )

            if df_view.empty:
                st.info("선택된 리그가 없습니다. 위에서 등록할 리그를 1개 이상 선택해 주세요.")
            else:
                st.markdown("###### ✏️ 팀명 · 리그명 · 날짜 일괄 수정 (표 셀 더블클릭으로도 개별 수정 가능)")
                tab_f1, tab_f2, tab_f3 = st.tabs(["✏️ 팀명 일괄 변경", "🏆 리그명 일괄 변경", "📅 날짜 일괄 수정"])

                with tab_f1:
                    cur_teams = sorted(
                        set(df_view["홈팀"].astype(str).str.strip())
                        | set(df_view["원정팀"].astype(str).str.strip())
                    )
                    c_r1, c_r2, c_r3 = st.columns([1.4, 1.6, 1])
                    old_tm = c_r1.selectbox("바꿀 팀명", cur_teams, key="t1_wt_old_tm")
                    new_tm_sel = c_r2.selectbox(
                        "시트 기존 팀명 선택 (또는 직접 입력)",
                        options=ac_teams,
                        index=None,
                        placeholder="시트 팀명 검색 또는 직접 입력",
                        accept_new_options=True,
                        key="t1_wt_new_tm",
                    )
                    if c_r3.button("🔄 팀명 변경", use_container_width=True, key="btn_t1_wt_rename"):
                        if new_tm_sel and str(new_tm_sel).strip():
                            new_name = str(new_tm_sel).strip()
                            df_fix = st.session_state.t1_wt_df.copy()
                            df_fix["홈팀"] = df_fix["홈팀"].replace(old_tm, new_name)
                            df_fix["원정팀"] = df_fix["원정팀"].replace(old_tm, new_name)
                            st.session_state.t1_wt_df = _refresh_checks(df_fix)
                            st.success(f"✅ `{old_tm}` ➔ `{new_name}` 변경 완료!")
                            st.rerun()

                with tab_f2:
                    cur_lgs = sorted(set(df_view["리그명"].astype(str).str.strip()))
                    c_l1, c_l2, c_l3 = st.columns([1.4, 1.6, 1])
                    old_lg = c_l1.selectbox("바꿀 리그명", cur_lgs, key="t1_wt_old_lg")
                    new_lg_sel = c_l2.selectbox(
                        "시트 기존 리그명 선택 (또는 직접 입력)",
                        options=ac_leagues,
                        index=None,
                        placeholder="예: PL, 컨퍼런스리그",
                        accept_new_options=True,
                        key="t1_wt_new_lg",
                    )
                    if c_l3.button("🔄 리그 변경", use_container_width=True, key="btn_t1_wt_rename_lg"):
                        if new_lg_sel and str(new_lg_sel).strip():
                            new_lg = str(new_lg_sel).strip()
                            df_fix = st.session_state.t1_wt_df.copy()
                            df_fix["리그명"] = df_fix["리그명"].replace(old_lg, new_lg)
                            st.session_state.t1_wt_df = _refresh_checks(df_fix)
                            st.session_state.pop("t1_wt_league_filter", None)
                            st.success(f"✅ 리그명 `{old_lg}` ➔ `{new_lg}` 변경 완료!")
                            st.rerun()

                with tab_f3:
                    cur_dates = sorted(set(df_view["경기날짜"].astype(str).str.strip()))
                    c_d1, c_d2, c_d3 = st.columns([1.3, 1.4, 1.3])
                    old_dt = c_d1.selectbox("바꿀 날짜 (현재 표)", ["(전체 경기 일괄 적용)"] + cur_dates, key="t1_wt_old_dt")
                    default_new_dt = normalize_match_date(old_dt, wt_season) if old_dt != "(전체 경기 일괄 적용)" else get_kst_today_str()
                    new_dt_val = c_d2.text_input("새 날짜 (YY.MM.DD)", value=default_new_dt, key="t1_wt_new_dt")
                    if c_d3.button("🔄 날짜 적용", use_container_width=True, key="btn_t1_wt_rename_dt"):
                        fixed_dt = normalize_match_date(new_dt_val, wt_season)
                        if fixed_dt:
                            df_fix = st.session_state.t1_wt_df.copy()
                            if old_dt == "(전체 경기 일괄 적용)":
                                df_fix.loc[df_fix["리그명"].isin(sel_wt_leagues), "경기날짜"] = fixed_dt
                            else:
                                df_fix["경기날짜"] = df_fix["경기날짜"].replace(old_dt, fixed_dt)
                            st.session_state.t1_wt_df = _refresh_checks(df_fix)
                            st.success(f"✅ 날짜 `{fixed_dt}` 적용 완료!")
                            st.rerun()

                edited_wt = st.data_editor(
                    df_view,
                    use_container_width=True,
                    num_rows="dynamic",
                    key="t1_wt_editor",
                )

                c_b1, c_b2 = st.columns([3, 1])
                with c_b1:
                    if st.button("➕ 체크한 경기 대기열에 일괄 추가 (리그별 순서)", type="primary", use_container_width=True, key="btn_t1_wt_add_queue"):
                        df_chk = edited_wt[edited_wt["등록"] == True].sort_values(["리그명", "경기날짜"])
                        added = 0
                        for _, r in df_chk.iterrows():
                            h_t = str(r.get("홈팀", "")).strip()
                            a_t = str(r.get("원정팀", "")).strip()
                            if not h_t or not a_t:
                                continue
                            s_val = str(r.get("시즌", wt_season)).strip() or wt_season
                            dt_val = normalize_match_date(r.get("경기날짜", ""), s_val)
                            st.session_state.match_queue.append({
                                "season": s_val,
                                "league": str(r.get("리그명", "PL")).strip(),
                                "date": dt_val,
                                "home": h_t,
                                "away": a_t,
                                "batman_odds": (
                                    float(r.get("배트맨_홈", 0.0) or 0.0),
                                    float(r.get("배트맨_무", 0.0) or 0.0),
                                    float(r.get("배트맨_원", 0.0) or 0.0),
                                ),
                                "target_bms": list(selected_overseas) if selected_overseas else list(overseas_bms),
                            })
                            added += 1
                        if added > 0:
                            st.session_state.t1_wt_df = pd.DataFrame()
                            st.success(f"🎉 {added}경기가 리그별 순서대로 대기열에 일괄 등록되었습니다!")
                            st.rerun()
                        else:
                            st.warning("대기열에 추가할 경기를 1개 이상 체크해 주세요.")
                with c_b2:
                    if st.button("🗑️ 표 비우기", use_container_width=True, key="btn_t1_wt_clear"):
                        st.session_state.t1_wt_df = pd.DataFrame()
                        st.rerun()
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================
def render_tab1(spreadsheet_id, bookmakers):
    st.subheader("📝 경기 데이터 입력 & 저장")

    render_gemini_model_tester(key_prefix="tab1")

    ac_seasons, ac_leagues, ac_teams = get_sheet_autocomplete_options(spreadsheet_id)
    today_kst_str = get_kst_today_str()

    input_mode = st.radio(
        "입력 모드 선택",
        ["🚀 2단계 분할 입력 (와이즈토토 먼저 모아서 ➔ 해외 배당 순차 입력)", "⚡ 기존 일괄 입력 (한 경기씩 모든 데이터 작성)"],
        horizontal=True
    )
    st.markdown("---")

    if "2단계 분할 입력" in input_mode:
        col_step1, col_step2 = st.columns([1, 1], gap="large")

        with col_step1:
            st.subheader("1️⃣ [1단계] 와이즈토토 배트맨 경기 등록")
            st.caption("와이즈토토 스샷 AI로 한 번에 모으거나, 아래 수동 입력으로 대기열에 담아둡니다.")

            overseas_bms = [b for b in bookmakers if b != "배트맨"]
            current_selected_overseas = [obm for obm in overseas_bms if st.session_state.get(f"chk_{obm}", True)]

            render_wisetoto_queue_ai_box(ac_leagues, ac_teams, overseas_bms, current_selected_overseas)

            with st.container(border=True):
                st.markdown("##### ✍️ 수동 1경기 등록")
                c_q1, c_q2, c_q3 = st.columns(3)
                q_season = autocomplete_input(c_q1, "시즌", ac_seasons, default_val="26-27", key="q_in_season", placeholder="예: 26-27")
                q_league = autocomplete_input(c_q2, "리그명", ac_leagues, default_val="PL", key="q_in_league", placeholder="예: PL")
                q_date = c_q3.text_input("경기 날짜", value=today_kst_str, key="q_in_date")

                c_qt1, c_qt2 = st.columns(2)
                q_home = autocomplete_input(c_qt1, "홈팀", ac_teams, default_val="", key="q_in_home", placeholder="팀명 검색 또는 신규 입력 후 Enter")
                q_away = autocomplete_input(c_qt2, "원정팀", ac_teams, default_val="", key="q_in_away", placeholder="팀명 검색 또는 신규 입력 후 Enter")

                st.markdown("**🏢 [1] 배트맨 최종 배당 입력**")
                qb_h, qb_d, qb_a = st.columns(3)
                q_bh_val = qb_h.number_input("홈", value=0.0, step=0.01, min_value=0.0, key="q_in_bh")
                q_bd_val = qb_d.number_input("무", value=0.0, step=0.01, min_value=0.0, key="q_in_bd")
                q_ba_val = qb_a.number_input("원정", value=0.0, step=0.01, min_value=0.0, key="q_in_ba")

                st.markdown("**🌐 대상 해외 북메이커 선택**")
                selected_overseas = []
                cols_chk = st.columns(4)
                for idx, obm in enumerate(overseas_bms):
                    with cols_chk[idx % 4]:
                        if st.checkbox(obm.upper(), value=True, key=f"chk_{obm}"):
                            selected_overseas.append(obm)

                if st.button("➕ 대기열에 경기 등록 (와이즈토토 계속 입력)", type="primary", use_container_width=True):
                    if q_home.strip() and q_away.strip():
                        q_date_norm = normalize_match_date(q_date, q_season)
                        st.session_state.match_queue.append({
                            "season": q_season, "league": q_league, "date": q_date_norm,
                            "home": q_home.strip(), "away": q_away.strip(),
                            "batman_odds": (q_bh_val, q_bd_val, q_ba_val),
                            "target_bms": selected_overseas
                        })
                        st.success(f"🎉 [{q_home} vs {q_away}] 경기가 대기열에 추가되었습니다! (총 {len(st.session_state.match_queue)}경기 대기 중)")
                    else:
                        st.warning("홈팀과 원정팀명을 입력해 주세요.")

            if st.session_state.match_queue:
                st.markdown("##### 📋 현재 대기열에 등록된 경기 목록")
                q_preview = []
                for i, m in enumerate(st.session_state.match_queue):
                    status = "👉 [작성 차례]" if i == st.session_state.current_queue_idx else ("⏳ [대기 중]" if i > st.session_state.current_queue_idx else "✅ [완료]")
                    q_preview.append({
                        "순번": i + 1, "상태": status,
                        "경기": f"{m['home']} vs {m['away']}", "리그/날짜": f"{m['league']} ({m['date']})",
                        "배트맨 배당": f"{m['batman_odds'][0]} / {m['batman_odds'][1]} / {m['batman_odds'][2]}",
                        "대상 해외사": f"{len(m['target_bms'])}개사"
                    })
                st.dataframe(pd.DataFrame(q_preview), use_container_width=True, hide_index=True)

                with st.container(border=True):
                    st.markdown("##### ✏️ 대기열 특정 경기 내용 수정하기")
                    q_indices = [f"#{i+1} : {m['home']} vs {m['away']}" for i, m in enumerate(st.session_state.match_queue)]
                    sel_q_str = st.selectbox("수정할 대기 경기 선택", q_indices, key="sel_queue_to_edit")
                    sel_q_idx = int(sel_q_str.split(":")[0].replace("#", "").strip()) - 1
                    target_q_item = st.session_state.match_queue[sel_q_idx]

                    e_qh = autocomplete_input(st, "홈팀명 수정", ac_teams, default_val=target_q_item["home"], key=f"edit_qh_{sel_q_idx}")
                    e_qa = autocomplete_input(st, "원정팀명 수정", ac_teams, default_val=target_q_item["away"], key=f"edit_qa_{sel_q_idx}")
                    e_ql = autocomplete_input(st, "리그명 수정", ac_leagues, default_val=target_q_item["league"], key=f"edit_ql_{sel_q_idx}")
                    e_qd = st.text_input("날짜 수정 (YY.MM.DD)", value=target_q_item["date"], key=f"edit_qd_{sel_q_idx}")

                    eb1, eb2, eb3 = st.columns(3)
                    e_bh = eb1.number_input("배트맨 홈", value=float(target_q_item["batman_odds"][0]), step=0.01, key=f"edit_qbh_{sel_q_idx}")
                    e_bd = eb2.number_input("배트맨 무", value=float(target_q_item["batman_odds"][1]), step=0.01, key=f"edit_qbd_{sel_q_idx}")
                    e_ba = eb3.number_input("배트맨 원정", value=float(target_q_item["batman_odds"][2]), step=0.01, key=f"edit_qba_{sel_q_idx}")

                    if st.button("🔄 선택한 대기 경기 내용 갱신", type="primary", use_container_width=True):
                        st.session_state.match_queue[sel_q_idx]["home"] = e_qh.strip()
                        st.session_state.match_queue[sel_q_idx]["away"] = e_qa.strip()
                        st.session_state.match_queue[sel_q_idx]["league"] = e_ql.strip()
                        st.session_state.match_queue[sel_q_idx]["date"] = normalize_match_date(
                            e_qd.strip(), target_q_item.get("season", "26-27")
                        )
                        st.session_state.match_queue[sel_q_idx]["batman_odds"] = (e_bh, e_bd, e_ba)
                        st.success(f"🎉 대기열 #{sel_q_idx + 1} 경기 정보가 성공적으로 수정되었습니다!")
                        st.rerun()

                if st.button("🗑️ 대기열 전체 비우기"):
                    st.session_state.match_queue = []
                    st.session_state.current_queue_idx = 0
                    st.rerun()

        with col_step2:
            st.subheader("2️⃣ [2단계] 해외 배당 및 경기내용 순차 입력")
            queue_len = len(st.session_state.match_queue)
            cur_idx = st.session_state.current_queue_idx

            if queue_len == 0:
                st.info("💡 1단계에서 경기를 먼저 등록하시면 여기에 해외 배당 입력창이 순서대로 나타납니다.")
            elif cur_idx >= queue_len:
                st.success(f"🎉 대기열에 등록된 모든 경기(총 {queue_len}경기) 저장이 완료되었습니다!")
                if st.button("🔄 새 대기열 시작하기"):
                    st.session_state.match_queue = []
                    st.session_state.current_queue_idx = 0
                    st.rerun()
            else:
                cur_match = st.session_state.match_queue[cur_idx] if cur_idx < queue_len else None
                if not cur_match:
                    st.session_state.current_queue_idx = 0
                    st.rerun()

                next_match = st.session_state.match_queue[cur_idx + 1] if cur_idx + 1 < queue_len else None

                st.markdown(f"""
                <div style="background-color: #1e3a8a; color: white; padding: 15px; border-radius: 8px; margin-bottom: 15px;">
                    <div style="font-size: 13px; color: #93c5fd;">[진행 중: {cur_idx + 1} / {queue_len} 번째 경기]</div>
                    <div style="font-size: 18px; font-weight: bold; margin-top: 4px;">👉 {cur_match['home']} vs {cur_match['away']} ({cur_match['league']})</div>
                    <div style="font-size: 13px; margin-top: 4px;">배트맨 배당: {cur_match['batman_odds'][0]} / {cur_match['batman_odds'][1]} / {cur_match['batman_odds'][2]} | 날짜: {cur_match['date']}</div>
                </div>
                """, unsafe_allow_html=True)

                if next_match:
                    st.caption(f"⏭️ **다음 대기 경기:** [{next_match['home']} vs {next_match['away']}] ({next_match['league']})")
                else:
                    st.caption("🏁 이번 경기가 대기열의 마지막 경기입니다.")

                st.markdown("##### 🏢 해외 배당 입력")
                q_odds_inputs = {"배트맨": cur_match["batman_odds"]}
                target_bms = cur_match["target_bms"]

                if target_bms:
                    q_odds_key_fn = lambda bm: (f"q_{cur_idx}_{bm}_h", f"q_{cur_idx}_{bm}_d", f"q_{cur_idx}_{bm}_a")
                    render_overseas_odds_ai_box(
                        f"q_{cur_idx}", spreadsheet_id, cur_match["home"], cur_match["away"], target_bms, q_odds_key_fn
                    )

                    for i in range(0, len(target_bms), 2):
                        cols_obm = st.columns(2)
                        for j in range(2):
                            idx = i + j
                            if idx < len(target_bms):
                                bm = target_bms[idx]
                                kh, kd, ka = q_odds_key_fn(bm)
                                st.session_state.setdefault(kh, 0.0)
                                st.session_state.setdefault(kd, 0.0)
                                st.session_state.setdefault(ka, 0.0)
                                with cols_obm[j]:
                                    with st.container(border=True):
                                        st.markdown(f"**🏢 {bm.upper()}**")
                                        oh, od, oa = st.columns(3)
                                        h_val = oh.number_input("홈", step=0.01, min_value=0.0, key=kh)
                                        d_val = od.number_input("무", step=0.01, min_value=0.0, key=kd)
                                        a_val = oa.number_input("원정", step=0.01, min_value=0.0, key=ka)
                                        q_odds_inputs[bm] = (h_val, d_val, a_val)

                st.markdown("##### ⚽ 인게임 스탯 ('경기내용' 탭용)")
                q_key_map = {
                    "home_1h": f"q_{cur_idx}_home_1h", "home_2h": f"q_{cur_idx}_home_2h",
                    "away_1h": f"q_{cur_idx}_away_1h", "away_2h": f"q_{cur_idx}_away_2h",
                    "home_tac": f"q_{cur_idx}_home_tac", "away_tac": f"q_{cur_idx}_away_tac",
                    "home_shots": f"q_{cur_idx}_home_shots", "away_shots": f"q_{cur_idx}_away_shots",
                    "home_sot": f"q_{cur_idx}_home_sot", "away_sot": f"q_{cur_idx}_away_sot",
                    "home_poss": f"q_{cur_idx}_home_poss", "away_poss": f"q_{cur_idx}_away_poss",
                    "home_pass": f"q_{cur_idx}_home_pass", "away_pass": f"q_{cur_idx}_away_pass",
                    "home_yc": f"q_{cur_idx}_home_yc", "away_yc": f"q_{cur_idx}_away_yc",
                    "home_rc": f"q_{cur_idx}_home_rc", "away_rc": f"q_{cur_idx}_away_rc",
                    "home_xg": f"q_{cur_idx}_home_xg", "away_xg": f"q_{cur_idx}_away_xg",
                }
                render_fotmob_ai_box(f"q_{cur_idx}", q_key_map, cur_match["home"], cur_match["away"])

                q_defaults = {
                    "home_1h": 0, "home_2h": 0, "away_1h": 0, "away_2h": 0,
                    "home_tac": "4-2-3-1", "away_tac": "4-3-3",
                    "home_shots": 0, "away_shots": 0, "home_sot": 0, "away_sot": 0,
                    "home_poss": 50.0, "away_poss": 50.0, "home_pass": 80.0, "away_pass": 80.0,
                    "home_yc": 0, "away_yc": 0, "home_rc": 0, "away_rc": 0,
                    "home_xg": 0.0, "away_xg": 0.0,
                }
                for f_name, d_val in q_defaults.items():
                    st.session_state.setdefault(q_key_map[f_name], d_val)

                with st.expander("⚽ 득점 & 포메이션 & 세부 스탯", expanded=True):
                    c_g1, c_g2, c_g3, c_g4 = st.columns(4)
                    q_home_1h = c_g1.number_input("홈 전반 득점", min_value=0, step=1, key=q_key_map["home_1h"])
                    q_home_2h = c_g2.number_input("홈 후반 득점", min_value=0, step=1, key=q_key_map["home_2h"])
                    q_away_1h = c_g3.number_input("원정 전반 득점", min_value=0, step=1, key=q_key_map["away_1h"])
                    q_away_2h = c_g4.number_input("원정 후반 득점", min_value=0, step=1, key=q_key_map["away_2h"])

                    c_tac1, c_tac2 = st.columns(2)
                    q_home_tac = c_tac1.text_input("홈팀 전술(포메이션)", key=q_key_map["home_tac"])
                    q_away_tac = c_tac2.text_input("원정팀 전술(포메이션)", key=q_key_map["away_tac"])

                    c_st1, c_st2, c_st3, c_st4 = st.columns(4)
                    q_home_shots = c_st1.number_input("홈 슈팅", min_value=0, step=1, key=q_key_map["home_shots"])
                    q_away_shots = c_st2.number_input("원정 슈팅", min_value=0, step=1, key=q_key_map["away_shots"])
                    q_home_sot = c_st3.number_input("홈 유효슈팅", min_value=0, step=1, key=q_key_map["home_sot"])
                    q_away_sot = c_st4.number_input("원정 유효슈팅", min_value=0, step=1, key=q_key_map["away_sot"])

                    c_ps1, c_ps2, c_ps3, c_ps4 = st.columns(4)
                    q_home_poss = c_ps1.number_input("홈 점유율 (%)", min_value=0.0, max_value=100.0, step=0.1, key=q_key_map["home_poss"])
                    q_away_poss = c_ps2.number_input("원정 점유율 (%)", min_value=0.0, max_value=100.0, step=0.1, key=q_key_map["away_poss"])
                    q_home_pass = c_ps3.number_input("홈 패스성공률 (%)", min_value=0.0, max_value=100.0, step=0.1, key=q_key_map["home_pass"])
                    q_away_pass = c_ps4.number_input("원정 패스성공률 (%)", min_value=0.0, max_value=100.0, step=0.1, key=q_key_map["away_pass"])

                    c_cd1, c_cd2, c_cd3, c_cd4, c_xg1, c_xg2 = st.columns(6)
                    q_home_yc = c_cd1.number_input("홈 경고", min_value=0, step=1, key=q_key_map["home_yc"])
                    q_away_yc = c_cd2.number_input("원정 경고", min_value=0, step=1, key=q_key_map["away_yc"])
                    q_home_rc = c_cd3.number_input("홈 퇴장", min_value=0, step=1, key=q_key_map["home_rc"])
                    q_away_rc = c_cd4.number_input("원정 퇴장", min_value=0, step=1, key=q_key_map["away_rc"])
                    q_home_xg = c_xg1.number_input("홈 xG", min_value=0.0, step=0.01, key=q_key_map["home_xg"])
                    q_away_xg = c_xg2.number_input("원정 xG", min_value=0.0, step=0.01, key=q_key_map["away_xg"])

                q_stats_dict = {
                    "home_1h": q_home_1h, "home_2h": q_home_2h, "away_1h": q_away_1h, "away_2h": q_away_2h,
                    "home_tac": q_home_tac, "away_tac": q_away_tac,
                    "home_shots": q_home_shots, "away_shots": q_away_shots,
                    "home_sot": q_home_sot, "away_sot": q_away_sot,
                    "home_poss": q_home_poss, "away_poss": q_away_poss,
                    "home_pass": q_home_pass, "away_pass": q_away_pass,
                    "home_yc": q_home_yc, "away_yc": q_away_yc,
                    "home_rc": q_home_rc, "away_rc": q_away_rc,
                    "home_xg": q_home_xg, "away_xg": q_away_xg
                }

                if st.button("💾 구글 시트 저장 및 다음 경기로 넘어가기 ➔", type="primary", use_container_width=True):
                    save_match = dict(cur_match)
                    save_match["date"] = normalize_match_date(
                        save_match.get("date", ""), save_match.get("season", "26-27")
                    )
                    with st.spinner("구글 시트에 저장 중..."):
                        success, msg = save_match_data_to_sheets(
                            spreadsheet_id, bookmakers, "경기내용", save_match, q_odds_inputs, q_stats_dict
                        )
                        if success:
                            st.session_state.current_queue_idx += 1
                            st.cache_data.clear()
                            st.success(f"🎉 [{cur_match['home']} vs {cur_match['away']}] 저장 완료!")
                            time.sleep(0.5)
                            st.rerun()
                        else:
                            st.error(f"저장 실패: {msg}")

    else:
        st.subheader("1️⃣ 경기 기본 정보 & 팀명")
        c_m1, c_m2, c_m3 = st.columns(3)
        season = autocomplete_input(c_m1, "시즌", ac_seasons, default_val="26-27", key="in_season", placeholder="예: 26-27")
        league = autocomplete_input(c_m2, "리그명", ac_leagues, default_val="PL", key="in_league", placeholder="예: PL")
        match_date = c_m3.text_input("경기 날짜", value=today_kst_str, key="in_match_date")

        c_t1, c_t2 = st.columns(2)
        home_team = autocomplete_input(c_t1, "홈팀", ac_teams, default_val="", key="in_home_team", placeholder="팀명 검색 또는 신규 입력 후 Enter")
        away_team = autocomplete_input(c_t2, "원정팀", ac_teams, default_val="", key="in_away_team", placeholder="팀명 검색 또는 신규 입력 후 Enter")

        st.markdown("---")
        st.subheader(f"2️⃣ {len(bookmakers)}대 북메이커 최종 배당 입력 (미제공 시 0으로 설정)")

        overseas_bms_single = [b for b in bookmakers if b != "배트맨"]
        single_odds_key_fn = lambda bm: (f"t1_{bm}_h", f"t1_{bm}_d", f"t1_{bm}_a")
        render_overseas_odds_ai_box(
            "single", spreadsheet_id, home_team, away_team, overseas_bms_single, single_odds_key_fn
        )

        odds_inputs_t1 = {}
        for i in range(0, len(bookmakers), 3):
            cols = st.columns(3)
            for j in range(3):
                idx = i + j
                if idx < len(bookmakers):
                    bm = bookmakers[idx]
                    kh, kd, ka = single_odds_key_fn(bm)
                    st.session_state.setdefault(kh, 0.0)
                    st.session_state.setdefault(kd, 0.0)
                    st.session_state.setdefault(ka, 0.0)
                    with cols[j]:
                        with st.container(border=True):
                            st.markdown(f"**🏢 [{idx+1}] {bm.upper()}**")
                            oh, od, oa = st.columns(3)
                            h_val = oh.number_input("홈", step=0.01, min_value=0.0, key=kh)
                            d_val = od.number_input("무", step=0.01, min_value=0.0, key=kd)
                            a_val = oa.number_input("원정", step=0.01, min_value=0.0, key=ka)
                            odds_inputs_t1[bm] = (h_val, d_val, a_val)

        st.markdown("---")
        st.subheader("3️⃣ 인게임 세부 경기내용 스탯 입력 ('경기내용' 탭용)")

        single_key_map = {
            "home_1h": "in_home_1h", "home_2h": "in_home_2h",
            "away_1h": "in_away_1h", "away_2h": "in_away_2h",
            "home_tac": "in_home_tac", "away_tac": "in_away_tac",
            "home_shots": "in_home_shots", "away_shots": "in_home_shots_single",
            "home_sot": "in_home_sot", "away_sot": "in_home_sot_single",
            "home_poss": "in_home_poss", "away_poss": "in_home_poss_single",
            "home_pass": "in_home_pass", "away_pass": "in_home_pass_single",
            "home_yc": "in_home_yc", "away_yc": "in_home_yc_single",
            "home_rc": "in_home_rc", "away_rc": "in_home_rc_single",
            "home_xg": "in_home_xg", "away_xg": "in_home_xg_single",
        }
        render_fotmob_ai_box("single", single_key_map, home_team, away_team)

        single_defaults = {
            "home_1h": 0, "home_2h": 0, "away_1h": 0, "away_2h": 0,
            "home_tac": "4-2-3-1", "away_tac": "4-3-3",
            "home_shots": 0, "away_shots": 0, "home_sot": 0, "away_sot": 0,
            "home_poss": 50.0, "away_poss": 50.0, "home_pass": 80.0, "away_pass": 80.0,
            "home_yc": 0, "away_yc": 0, "home_rc": 0, "away_rc": 0,
            "home_xg": 0.0, "away_xg": 0.0,
        }
        for f_name, d_val in single_defaults.items():
            st.session_state.setdefault(single_key_map[f_name], d_val)

        with st.expander("⚽ 전/후반 득점 및 포메이션(전술)", expanded=True):
            c_g1, c_g2, c_g3, c_g4 = st.columns(4)
            home_1h = c_g1.number_input("홈 전반 득점", min_value=0, step=1, key=single_key_map["home_1h"])
            home_2h = c_g2.number_input("홈 후반 득점", min_value=0, step=1, key=single_key_map["home_2h"])
            away_1h = c_g3.number_input("원정 전반 득점", min_value=0, step=1, key=single_key_map["away_1h"])
            away_2h = c_g4.number_input("원정 후반 득점", min_value=0, step=1, key=single_key_map["away_2h"])

            c_tac1, c_tac2 = st.columns(2)
            home_tac = c_tac1.text_input("홈팀 전술(포메이션)", key=single_key_map["home_tac"])
            away_tac = c_tac2.text_input("원정팀 전술(포메이션)", key=single_key_map["away_tac"])

        with st.expander("📊 슈팅 / 점유율 / 패스 / 파울 / xG 세부 스탯", expanded=True):
            c_st1, c_st2, c_st3, c_st4 = st.columns(4)
            home_shots = c_st1.number_input("홈 슈팅", min_value=0, step=1, key=single_key_map["home_shots"])
            away_shots = c_st2.number_input("원정 슈팅", min_value=0, step=1, key=single_key_map["away_shots"])
            home_sot = c_st3.number_input("홈 유효슈팅", min_value=0, step=1, key=single_key_map["home_sot"])
            away_sot = c_st4.number_input("원정 유효슈팅", min_value=0, step=1, key=single_key_map["away_sot"])

            c_ps1, c_ps2, c_ps3, c_ps4 = st.columns(4)
            home_poss = c_ps1.number_input("홈 점유율 (%)", min_value=0.0, max_value=100.0, step=0.1, key=single_key_map["home_poss"])
            away_poss = c_ps2.number_input("원정 점유율 (%)", min_value=0.0, max_value=100.0, step=0.1, key=single_key_map["away_poss"])
            home_pass = c_ps3.number_input("홈 패스성공률 (%)", min_value=0.0, max_value=100.0, step=0.1, key=single_key_map["home_pass"])
            away_pass = c_ps4.number_input("원정 패스성공률 (%)", min_value=0.0, max_value=100.0, step=0.1, key=single_key_map["away_pass"])

            c_cd1, c_cd2, c_cd3, c_cd4, c_xg1, c_xg2 = st.columns(6)
            home_yc = c_cd1.number_input("홈 경고(옐로)", min_value=0, step=1, key=single_key_map["home_yc"])
            away_yc = c_cd2.number_input("원정 경고(옐로)", min_value=0, step=1, key=single_key_map["away_yc"])
            home_rc = c_cd3.number_input("홈 퇴장(레드)", min_value=0, step=1, key=single_key_map["home_rc"])
            away_rc = c_cd4.number_input("원정 퇴장(레드)", min_value=0, step=1, key=single_key_map["away_rc"])
            home_xg = c_xg1.number_input("홈 xG", min_value=0.0, step=0.01, key=single_key_map["home_xg"])
            away_xg = c_xg2.number_input("원정 xG", min_value=0.0, step=0.01, key=single_key_map["away_xg"])

        st.markdown("---")
        if st.button(f"💾 구글 시트 1~{len(bookmakers)}번 배당 탭 & 경기내용 탭 일괄 저장 실행", type="primary", use_container_width=True):
            match_info_single = {
                "season": season,
                "league": league,
                "date": normalize_match_date(match_date, season),
                "home": home_team,
                "away": away_team,
            }
            stats_dict_single = {
                "home_1h": home_1h, "home_2h": home_2h, "away_1h": away_1h, "away_2h": away_2h,
                "home_tac": home_tac, "away_tac": away_tac,
                "home_shots": home_shots, "away_shots": away_shots,
                "home_sot": home_sot, "away_sot": away_sot,
                "home_poss": home_poss, "away_poss": away_poss,
                "home_pass": home_pass, "away_pass": away_pass,
                "home_yc": home_yc, "away_yc": away_yc,
                "home_rc": home_rc, "away_rc": away_rc,
                "home_xg": home_xg, "away_xg": away_xg
            }
            with st.spinner("구글 스프레드시트에 저장 중..."):
                success, msg = save_match_data_to_sheets(
                    spreadsheet_id, bookmakers, "경기내용", match_info_single, odds_inputs_t1, stats_dict_single
                )
                if success:
                    st.cache_data.clear()
                    st.success(f"🎉 성공: {msg}")
                else:
                    st.error(f"저장 중 오류 발생: {msg}")
# ==================== PART 2 끝 ====================
