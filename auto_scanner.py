import streamlit as st
import pandas as pd
import requests
import json
import re
import time
from datetime import datetime, timedelta
from PIL import Image
from database import get_gspread_client, clear_sheet_cache

# The Odds API 지원 주요 축구 리그 목록 (화면 표시명: (API 키, 시트 리그명))
ODDS_API_LEAGUES = {
    "🏴󠁧󠁢󠁥󠁮󠁧󠁿 프리미어리그 (PL)": ("soccer_epl", "PL"),
    "🇪🇸 라리가 (라리가)": ("soccer_spain_la_liga", "라리가"),
    "🇮🇹 세리에A (세리에A)": ("soccer_italy_serie_a", "세리에A"),
    "🇩🇪 분데스리가 (분데스리가)": ("soccer_germany_bundesliga", "분데스리가"),
    "🇫🇷 리그1 (리그1)": ("soccer_france_ligue_one", "리그1"),
    "🏆 챔피언스리그 (UCL)": ("soccer_uefa_champs_league", "UCL"),
    "🏆 유로파리그 (UEL)": ("soccer_uefa_europa_league", "UEL"),
    "🇳🇱 에레디비시 (에레디비시)": ("soccer_netherlands_eredivisie", "에레디비시"),
    "🇰🇷 K리그1 (K리그1)": ("soccer_korea_kleague1", "K리그1"),
}

# The Odds API 북메이커 키 -> 구글 시트 업체명 매핑 (7개사)
API_TO_SHEET_BM = {
    "pinnacle": "pinnacle",
    "onexbet": "1xbet",
    "williamhill": "william hill",
    "betway": "betway",
    "bwin": "bwin",
    "bwin_de": "bwin",
    "unibet": "unibet",
    "unibet_eu": "unibet",
    "unibet_uk": "unibet",
    "ladbrokes_uk": "ladbrokes",
    "ladbrokes_au": "ladbrokes",
    "ladbrokes": "ladbrokes",
}


def col_num_to_letter(n):
    """열 번호(1-based)를 엑셀/구글시트 열 문자(A, Z, AA, AN 등)로 변환"""
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def fetch_odds_api_matches(api_key, sport_key, league_label, season, overseas_bookmakers):
    """The Odds API에서 예정 경기 및 7개사 승무패 배당 수집"""
    url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
    params = {
        "apiKey": api_key,
        "regions": "eu,uk",
        "markets": "h2h",
        "oddsFormat": "decimal",
    }
    resp = requests.get(url, params=params, timeout=15)
    remaining = resp.headers.get("x-requests-remaining", "?")
    if resp.status_code != 200:
        return None, remaining, f"API 오류 ({resp.status_code}): {resp.text[:200]}"

    events = resp.json()
    rows = []
    for ev in events:
        home_team = ev.get("home_team", "").strip()
        away_team = ev.get("away_team", "").strip()
        commence = ev.get("commence_time", "")
        try:
            dt_utc = datetime.strptime(commence, "%Y-%m-%dT%H:%M:%SZ")
            dt_kst = dt_utc + timedelta(hours=9)
            date_str = dt_kst.strftime("%y.%m.%d")
        except Exception:
            date_str = ""

        row = {
            "저장": True,
            "시즌": season,
            "리그명": league_label,
            "경기날짜": date_str,
            "홈팀": home_team,
            "원정팀": away_team,
            "배트맨_홈": 0.0,
            "배트맨_무": 0.0,
            "배트맨_원": 0.0,
            "핸디캡기준": "-1.0",
            "언오버기준": 2.5,
        }
        for obm in overseas_bookmakers:
            row[f"{obm}_홈"] = 0.0
            row[f"{obm}_무"] = 0.0
            row[f"{obm}_원"] = 0.0

        for bm in ev.get("bookmakers", []):
            bm_key = bm.get("key", "").lower()
            sheet_bm = API_TO_SHEET_BM.get(bm_key)
            if not sheet_bm or sheet_bm not in overseas_bookmakers:
                continue
            # 이미 값이 채워진 경우(예: unibet_eu와 unibet_uk 중복) 건너뜀
            if row[f"{sheet_bm}_홈"] > 0:
                continue
            for mkt in bm.get("markets", []):
                if mkt.get("key") != "h2h":
                    continue
                h_odd, d_odd, a_odd = 0.0, 0.0, 0.0
                for out in mkt.get("outcomes", []):
                    name = out.get("name", "")
                    price = float(out.get("price", 0.0))
                    if name == home_team:
                        h_odd = price
                    elif name == away_team:
                        a_odd = price
                    elif name.lower() == "draw":
                        d_odd = price
                if h_odd > 0 and d_odd > 0 and a_odd > 0:
                    row[f"{sheet_bm}_홈"] = h_odd
                    row[f"{sheet_bm}_무"] = d_odd
                    row[f"{sheet_bm}_원"] = a_odd

        rows.append(row)

    return pd.DataFrame(rows), remaining, None


def extract_odds_from_images(gemini_api_key, uploaded_files, overseas_bookmakers):
    """Gemini Vision으로 배당 스크린샷에서 업체별 승무패 배당 추출"""
    from google import genai

    client = genai.Client(api_key=gemini_api_key)
    images = [Image.open(f) for f in uploaded_files]

    bm_list_str = ", ".join(["배트맨"] + overseas_bookmakers)
    prompt = f"""
너는 축구 배당표 스크린샷 분석 전문가야.
첨부된 이미지(와이즈토토/배트맨, 오즈포탈, 오즈피디아 등)에서 경기 정보와 업체별 승/무/패(1/X/2) 배당을 모두 추출해줘.

대상 업체명(정확히 이 이름 사용): {bm_list_str}

반드시 아래 JSON 배열 형식으로만 응답해줘 (설명 문구 없이 순수 JSON만 출력):
[
  {{
    "home": "홈팀명",
    "away": "원정팀명",
    "date": "YY.MM.DD (없으면 빈 문자열)",
    "handicap": "-1.0 (없으면 빈 문자열)",
    "ou": 2.5,
    "odds": {{
      "배트맨": [홈배당, 무배당, 원정배당],
      "bet365": [홈배당, 무배당, 원정배당],
      "stake": [홈배당, 무배당, 원정배당],
      "10x10": [홈배당, 무배당, 원정배당]
    }}
  }}
]
주의:
- 이미지에 없는 업체는 odds에 넣지 마.
- 배당 숫자는 소수점 숫자(float)로 적어줘.
- 와이즈토토/배트맨 화면이면 업체명을 "배트맨"으로 넣어줘.
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=[prompt] + images,
    )
    raw_text = response.text.strip()
    # 코드블록(```json ... ```) 제거
    match = re.search(r"\[.*\]", raw_text, re.DOTALL)
    if not match:
        raise ValueError("AI 응답에서 JSON 데이터를 찾지 못했습니다.")
    return json.loads(match.group(0))


def save_df_to_scan_sheet(spreadsheet_id, df_checked, overseas_bookmakers):
    """체크된 검토표 행들을 '라운드스캔' 시트 1행 헤더에 맞춰 안전하게 저장/덮어쓰기"""
    client = get_gspread_client()
    if not client:
        return 0, 0, "구글 시트 연결 실패"

    spreadsheet = client.open_by_key(spreadsheet_id)
    ws_scan = spreadsheet.worksheet("라운드스캔")
    all_data = ws_scan.get_all_values()
    if not all_data:
        return 0, 0, "'라운드스캔' 시트에 1행 헤더가 없습니다."

    header_row = [str(h).strip() for h in all_data[0]]
    end_col_letter = col_num_to_letter(len(header_row))

    # 기존 (홈팀, 원정팀) -> 행 번호 매핑
    existing_map = {}
    for r_i, r_vals in enumerate(all_data[1:], start=2):
        if len(r_vals) >= 5:
            existing_map[(str(r_vals[3]).strip(), str(r_vals[4]).strip())] = r_i

    updated_cnt, appended_cnt = 0, 0

    for _, row in df_checked.iterrows():
        home = str(row.get("홈팀", "")).strip()
        away = str(row.get("원정팀", "")).strip()
        if not home or not away:
            continue

        # 시트 1행 헤더 순서에 맞춰 1:1 매핑
        out_row = []
        for h in header_row:
            if h == "핸디캡기준":
                hc_val = str(row.get("핸디캡기준", "-1.0")).strip()
                out_row.append(f"'{hc_val}" if hc_val else "")
            elif h in row.index:
                val = row[h]
                if isinstance(val, (int, float)) and val == 0:
                    out_row.append("")
                else:
                    out_row.append(val)
            else:
                out_row.append("")

        key = (home, away)
        if key in existing_map:
            r_idx = existing_map[key]
            ws_scan.update(f"A{r_idx}:{end_col_letter}{r_idx}", [out_row], value_input_option="USER_ENTERED")
            updated_cnt += 1
        else:
            ws_scan.append_row(out_row, value_input_option="USER_ENTERED", table_range="A1")
            appended_cnt += 1
        time.sleep(0.1)

    clear_sheet_cache()
    st.cache_data.clear()
    return updated_cnt, appended_cnt, None


def render_auto_scanner(spreadsheet_id, overseas_bookmakers):
    """2번 탭 상단에 들어갈 API + 스샷 AI + 임시 검토표 UI"""
    odds_api_key = st.secrets.get("ODDS_API_KEY", "")
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")

    if "auto_scan_df" not in st.session_state:
        st.session_state.auto_scan_df = pd.DataFrame()

    c_api, c_ai = st.columns(2, gap="large")

    # 1) The Odds API 7개사 일괄 수집
    with c_api:
        with st.container(border=True):
            st.markdown("##### 1️⃣ The Odds API 해외 7개사 1클릭 수집")
            st.caption("피나클 · 1xBet · 윌리엄힐 · 벳웨이 · Bwin · 유니벳 · 래드브록스 자동 수집")
            c_l1, c_l2 = st.columns([2, 1])
            sel_lg_name = c_l1.selectbox("수집할 리그 선택", list(ODDS_API_LEAGUES.keys()), key="auto_api_league")
            auto_season = c_l2.text_input("시즌", value="25-26", key="auto_api_season")

            if st.button("📡 해외 7개사 배당 불러오기", type="primary", use_container_width=True, key="btn_fetch_odds_api"):
                if not odds_api_key:
                    st.error("Secrets에 `ODDS_API_KEY`가 등록되어 있지 않습니다.")
                else:
                    sport_key, lg_label = ODDS_API_LEAGUES[sel_lg_name]
                    with st.spinner(f"{sel_lg_name} 배당 불러오는 중..."):
                        df_new, rem, err = fetch_odds_api_matches(
                            odds_api_key, sport_key, lg_label, auto_season, overseas_bookmakers
                        )
                    if err:
                        st.error(err)
                    elif df_new is None or df_new.empty:
                        st.warning("현재 예정된 경기 배당이 없습니다.")
                    else:
                        st.session_state.auto_scan_df = df_new
                        st.success(f"✅ {len(df_new)}경기 불러오기 완료! (남은 무료 API 횟수: {rem}회)")

    # 2) AI 스크린샷 업로드 (배트맨 + 미지원 3개사 빈칸 채우기)
    with c_ai:
        with st.container(border=True):
            st.markdown("##### 2️⃣ 스샷 AI 자동 입력 (배트맨 + Bet365/Stake/10x10)")
            st.caption("배당 화면을 캡처해 올리면 AI가 숫자를 읽어 아래 검토표의 빈칸을 채워줍니다.")

            df_cur = st.session_state.auto_scan_df
            target_options = ["➕ 신규 행으로 추가 / 팀명 자동 매칭"]
            if not df_cur.empty:
                for idx, r in df_cur.iterrows():
                    target_options.append(f"#{idx + 1} {r['홈팀']} vs {r['원정팀']}")

            sel_target = st.selectbox("스샷 배당을 채워 넣을 경기 선택", target_options, key="auto_ai_target")
            up_files = st.file_uploader(
                "배당 스크린샷 업로드 (여러 장 가능)",
                type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                key="auto_ai_uploader",
            )

            if st.button("🤖 AI로 스샷 배당 읽어서 검토표에 채우기", type="primary", use_container_width=True, key="btn_run_ai_ocr"):
                if not gemini_api_key:
                    st.error("Secrets에 `GEMINI_API_KEY`가 등록되어 있지 않습니다.")
                elif not up_files:
                    st.warning("먼저 배당 스크린샷 이미지를 올려주세요.")
                else:
                    with st.spinner("Gemini AI가 스크린샷에서 배당을 읽고 있습니다..."):
                        try:
                            extracted = extract_odds_from_images(gemini_api_key, up_files, overseas_bookmakers)
                            df_work = st.session_state.auto_scan_df.copy()

                            if sel_target.startswith("#") and not df_work.empty:
                                # 특정 행 지정 채우기
                                target_idx = int(sel_target.split(" ")[0].replace("#", "")) - 1
                                for item in extracted:
                                    for bm_name, vals in item.get("odds", {}).items():
                                        if isinstance(vals, list) and len(vals) == 3:
                                            col_h, col_d, col_a = f"{bm_name}_홈", f"{bm_name}_무", f"{bm_name}_원"
                                            if col_h in df_work.columns:
                                                df_work.at[target_idx, col_h] = float(vals[0])
                                                df_work.at[target_idx, col_d] = float(vals[1])
                                                df_work.at[target_idx, col_a] = float(vals[2])
                                    if item.get("handicap"):
                                        df_work.at[target_idx, "핸디캡기준"] = str(item["handicap"])
                                    if item.get("ou"):
                                        df_work.at[target_idx, "언오버기준"] = float(item["ou"])
                            else:
                                # 신규 행으로 추가
                                new_rows = []
                                for item in extracted:
                                    r_dict = {
                                        "저장": True,
                                        "시즌": auto_season,
                                        "리그명": ODDS_API_LEAGUES[sel_lg_name][1],
                                        "경기날짜": item.get("date", ""),
                                        "홈팀": item.get("home", ""),
                                        "원정팀": item.get("away", ""),
                                        "배트맨_홈": 0.0, "배트맨_무": 0.0, "배트맨_원": 0.0,
                                        "핸디캡기준": str(item.get("handicap", "-1.0") or "-1.0"),
                                        "언오버기준": float(item.get("ou", 2.5) or 2.5),
                                    }
                                    for obm in overseas_bookmakers:
                                        r_dict[f"{obm}_홈"] = 0.0
                                        r_dict[f"{obm}_무"] = 0.0
                                        r_dict[f"{obm}_원"] = 0.0
                                    for bm_name, vals in item.get("odds", {}).items():
                                        if isinstance(vals, list) and len(vals) == 3 and f"{bm_name}_홈" in r_dict:
                                            r_dict[f"{bm_name}_홈"] = float(vals[0])
                                            r_dict[f"{bm_name}_무"] = float(vals[1])
                                            r_dict[f"{bm_name}_원"] = float(vals[2])
                                    new_rows.append(r_dict)
                                if new_rows:
                                    df_work = pd.concat([df_work, pd.DataFrame(new_rows)], ignore_index=True)

                            st.session_state.auto_scan_df = df_work
                            st.success(f"🎉 스샷 분석 완료! ({len(extracted)}건 반영됨) 아래 검토표에서 확인해 주세요.")
                            st.rerun()
                        except Exception as e:
                            st.error(f"AI 분석 오류: {e}")

    # 3) 임시 검토표 (확인·수정 후 체크한 경기만 구글 시트 저장)
    if not st.session_state.auto_scan_df.empty:
        st.markdown("##### 3️⃣ 임시 검토표 (팀명 한글 수정 및 배당 확인 후 체크한 경기만 저장)")
        st.caption("💡 셀을 더블클릭해 팀명(영문➔한글)이나 배당을 바로 고칠 수 있습니다. 저장할 경기만 맨 앞 `저장` 체크박스를 켜두세요.")

        edited_df = st.data_editor(
            st.session_state.auto_scan_df,
            use_container_width=True,
            num_rows="dynamic",
            key="auto_scan_editor",
        )

        c_save, c_clear = st.columns([3, 1])
        with c_save:
            if st.button("💾 체크한 경기만 '라운드스캔' 시트에 일괄 저장", type="primary", use_container_width=True, key="btn_save_auto_checked"):
                df_checked = edited_df[edited_df["저장"] == True]
                if df_checked.empty:
                    st.warning("저장할 경기를 1개 이상 체크해 주세요.")
                else:
                    with st.spinner(f"체크한 {len(df_checked)}경기를 구글 시트에 저장 중..."):
                        upd, app, err = save_df_to_scan_sheet(spreadsheet_id, df_checked, overseas_bookmakers)
                    if err:
                        st.error(err)
                    else:
                        st.success(f"🎉 저장 완료! (신규 등록 {app}경기 / 기존 덮어쓰기 {upd}경기)")
                        time.sleep(0.5)
                        st.rerun()
        with c_clear:
            if st.button("🗑️ 검토표 비우기", use_container_width=True, key="btn_clear_auto_df"):
                st.session_state.auto_scan_df = pd.DataFrame()
                st.rerun()
