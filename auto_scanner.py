# ==================== PART 1 시작 ====================
import concurrent.futures
import streamlit as st
import pandas as pd
import requests
import base64
import io
import json
import re
import time
from datetime import datetime, timedelta, date
from PIL import Image
from database import get_gspread_client, load_sheet_data, clear_sheet_cache

# 사용 중인 13개 리그 전용 목록 (화면 표시명: (API 키, 시트 리그명))
ODDS_API_LEAGUES = {
    "🏴󠁧󠁢󠁥󠁮󠁧󠁿 잉글랜드 1부 (PL)": ("soccer_epl", "PL"),
    "🏴󠁧󠁢󠁥󠁮󠁧󠁿 잉글랜드 2부 (챔피언십)": ("soccer_efl_champ", "챔피언십"),
    "🇪🇸 스페인 1부 (라리가)": ("soccer_spain_la_liga", "라리가"),
    "🇩🇪 독일 1부 (분데스리가)": ("soccer_germany_bundesliga", "분데스리가"),
    "🇮🇹 이탈리아 1부 (세리에A)": ("soccer_italy_serie_a", "세리에A"),
    "🇫🇷 프랑스 1부 (리그앙)": ("soccer_france_ligue_one", "리그앙"),
    "🇳🇱 네덜란드 1부 (에레디비시)": ("soccer_netherlands_eredivisie", "에레디비시"),
    "🇵🇹 포르투갈 1부 (포르투갈1부)": ("soccer_portugal_primeira_liga", "포르투갈1부"),
    "🇹🇷 튀르키예 1부 (튀르키예1부)": ("soccer_turkey_super_league", "튀르키예1부"),
    "🇧🇪 벨기에 1부 (벨기에1부)": ("soccer_belgium_first_div", "벨기에1부"),
    "🏆 챔피언스리그 (UCL)": ("soccer_uefa_champs_league", "UCL"),
    "🏆 유로파리그 (UEL)": ("soccer_uefa_europa_league", "UEL"),
    "🏆 컨퍼런스리그 (UECL)": ("soccer_uefa_europa_conference_league", "UECL"),
}

# API 1회 호출용 10개 키 (10개 이하 = 1크레딧, 앞쪽 우선순위)
TARGET_API_BOOKMAKERS = [
    "pinnacle",
    "onexbet",
    "williamhill",
    "betway",
    "bwin",
    "bwin_de",
    "unibet_eu",
    "unibet_uk",
    "ladbrokes_uk",
    "ladbrokes_au",
]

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

BM_PRIORITY = {k: i for i, k in enumerate(TARGET_API_BOOKMAKERS)}

# 기본 영문 -> 한글 팀명 자동 변환 사전 (앱 화면에서 직접 수정 가능)
TEAM_EN_TO_KR = {
    # EPL
    "Arsenal": "아스널", "Aston Villa": "A빌라", "Bournemouth": "본머스",
    "AFC Bournemouth": "본머스", "Brentford": "브렌트퍼드", "Brighton and Hove Albion": "브라이튼",
    "Brighton": "브라이튼", "Burnley": "번리", "Chelsea": "첼시",
    "Crystal Palace": "크리스탈팰리스", "Everton": "에버턴", "Fulham": "풀럼",
    "Ipswich Town": "입스위치", "Leeds United": "리즈", "Leicester City": "레스터",
    "Liverpool": "리버풀", "Luton Town": "루턴", "Manchester City": "맨시티",
    "Manchester United": "맨유", "Newcastle United": "뉴캐슬", "Nottingham Forest": "노팅엄",
    "Sheffield United": "셰필드U", "Southampton": "사우샘프턴", "Sunderland": "선덜랜드",
    "Tottenham Hotspur": "토트넘", "West Ham United": "웨스트햄", "Wolverhampton Wanderers": "울버햄튼",
    # 라리가
    "Alaves": "알라베스", "Deportivo Alaves": "알라베스", "Athletic Bilbao": "A빌바오",
    "Athletic Club": "A빌바오", "Atletico Madrid": "AT마드리드", "Barcelona": "바르셀로나",
    "Celta Vigo": "셀타비고", "Espanyol": "에스파뇰", "Getafe": "헤타페",
    "Girona": "지로나", "Las Palmas": "라스팔마스", "Leganes": "레가네스",
    "Mallorca": "마요르카", "Osasuna": "오사수나", "Rayo Vallecano": "라요",
    "Real Betis": "베티스", "Real Madrid": "레알마드리드", "Real Sociedad": "소시에다드",
    "Real Valladolid": "바야돌리드", "Sevilla": "세비야", "Valencia": "발렌시아",
    "Villarreal": "비야레알",
    # 세리에A
    "AC Milan": "AC밀란", "AS Roma": "AS로마", "Atalanta": "아탈란타",
    "Bologna": "볼로냐", "Cagliari": "칼리아리", "Como": "코모",
    "Empoli": "엠폴리", "Fiorentina": "피오렌티나", "Genoa": "제노아",
    "Hellas Verona": "베로나", "Inter Milan": "인테르", "Internazionale": "인테르",
    "Juventus": "유벤투스", "Lazio": "라치오", "Lecce": "레체",
    "Monza": "몬차", "Napoli": "나폴리", "Parma": "파르마",
    "Torino": "토리노", "Udinese": "우디네세", "Venezia": "베네치아",
    # 분데스리가
    "Augsburg": "아우크스부르크", "FC Augsburg": "아우크스부르크", "Bayer Leverkusen": "레버쿠젠",
    "Bayern Munich": "바이에른뮌헨", "Borussia Dortmund": "도르트문트",
    "Borussia Monchengladbach": "묀헨글라트바흐", "Eintracht Frankfurt": "프랑크푸르트",
    "SC Freiburg": "프라이부르크", "Freiburg": "프라이부르크", "FC Heidenheim": "하이덴하임",
    "TSG Hoffenheim": "호펜하임", "Hoffenheim": "호펜하임", "Holstein Kiel": "홀슈타인킬",
    "FSV Mainz 05": "마인츠", "Mainz 05": "마인츠", "RB Leipzig": "라이프치히",
    "FC St. Pauli": "장크트파울리", "VfB Stuttgart": "슈투트가르트", "Stuttgart": "슈투트가르트",
    "Union Berlin": "우니온베를린", "VfL Bochum": "보훔", "VfL Wolfsburg": "볼프스부르크",
    "Wolfsburg": "볼프스부르크", "Werder Bremen": "베르더브레멘",
    # 프랑스 리그앙
    "Paris Saint Germain": "PSG", "Paris Saint-Germain": "PSG",
    "Marseille": "마르세유", "Olympique de Marseille": "마르세유",
    "AS Monaco": "모나코", "Monaco": "모나코",
    "Lille": "릴", "LOSC Lille": "릴",
    "Lyon": "리옹", "Olympique Lyonnais": "리옹",
    "Nice": "니스", "OGC Nice": "니스",
    "RC Lens": "랑스", "Lens": "랑스",
    "Rennes": "렌", "Stade Rennais": "렌",
    "Brest": "브레스트", "Stade Brestois 29": "브레스트",
    "Strasbourg": "스트라스부르", "RC Strasbourg": "스트라스부르",
    "Toulouse": "툴루즈", "Toulouse FC": "툴루즈",
    "Nantes": "낭트", "FC Nantes": "낭트",
    "Reims": "랭스", "Stade de Reims": "랭스",
    "Montpellier": "몽펠리에", "Montpellier HSC": "몽펠리에",
    "Auxerre": "오세르", "AJ Auxerre": "오세르",
    "Angers": "앙제", "Angers SCO": "앙제",
    "Le Havre": "르아브르", "Le Havre AC": "르아브르",
    "Saint-Etienne": "생테티엔", "AS Saint-Etienne": "생테티엔",
    "Lorient": "로리앙", "FC Lorient": "로리앙",
    "Metz": "메스", "FC Metz": "메스",
    "Paris FC": "파리FC",
    # 에레디비시
    "Ajax": "아약스", "PSV Eindhoven": "PSV", "Feyenoord": "페예노르트",
    "AZ Alkmaar": "AZ알크마르", "FC Twente": "트벤테", "FC Utrecht": "위트레흐트",
}


@st.cache_data(ttl=300, show_spinner=False)
def get_existing_sheet_teams(spreadsheet_id):
    """구글 시트(경기내용·배트맨·라운드스캔)에 이미 저장된 기존 팀명 집합 반환"""
    teams = set()
    for s_name in ["경기내용", "배트맨", "라운드스캔"]:
        try:
            df = load_sheet_data(s_name, spreadsheet_id)
            if df is not None and not df.empty:
                for col in ["홈팀", "원정팀"]:
                    if col in df.columns:
                        teams.update(v for v in df[col].dropna().astype(str).str.strip() if v and v != "-")
        except Exception:
            pass
    return teams


def translate_team(en_name, custom_map=None):
    clean = str(en_name).strip()
    merged = dict(TEAM_EN_TO_KR)
    if custom_map:
        merged.update(custom_map)
    if clean in merged:
        return merged[clean]
    for k, v in merged.items():
        if k.lower() == clean.lower():
            return v
    return clean


def check_team_status(home, away, existing_teams):
    if not existing_teams:
        return "-"
    h_ok = str(home).strip() in existing_teams
    a_ok = str(away).strip() in existing_teams
    if h_ok and a_ok:
        return "✅ 일치"
    missing = []
    if not h_ok:
        missing.append("홈")
    if not a_ok:
        missing.append("원정")
    return f"⚠️ {'/'.join(missing)} 확인"


def col_num_to_letter(n):
    result = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def fetch_odds_api_multi(api_key, selected_league_names, start_dt, end_dt, season, overseas_bookmakers, existing_teams, custom_map=None):
    all_rows = []
    remaining = "?"
    errors = []
    bm_param = ",".join(TARGET_API_BOOKMAKERS)

    for lg_display in selected_league_names:
        sport_key, lg_label = ODDS_API_LEAGUES[lg_display]
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        params = {
            "apiKey": api_key,
            "bookmakers": bm_param,
            "markets": "h2h",
            "oddsFormat": "decimal",
        }
        try:
            resp = requests.get(url, params=params, timeout=15)
            remaining = resp.headers.get("x-requests-remaining", remaining)
            if resp.status_code != 200:
                errors.append(f"{lg_label}: API 오류({resp.status_code})")
                continue
            events = resp.json()
        except Exception as e:
            errors.append(f"{lg_label}: {e}")
            continue

        for ev in events:
            commence = ev.get("commence_time", "")
            try:
                dt_utc = datetime.strptime(commence, "%Y-%m-%dT%H:%M:%SZ")
                dt_kst = dt_utc + timedelta(hours=9)
                match_date_obj = dt_kst.date()
                if not (start_dt <= match_date_obj <= end_dt):
                    continue
                date_str = dt_kst.strftime("%y.%m.%d")
                sort_ts = dt_kst.strftime("%Y%m%d%H%M")
            except Exception:
                date_str = ""
                sort_ts = "999999999999"

            en_home = ev.get("home_team", "").strip()
            en_away = ev.get("away_team", "").strip()
            kr_home = translate_team(en_home, custom_map)
            kr_away = translate_team(en_away, custom_map)

            row = {
                "_sort": sort_ts,
                "저장": True,
                "팀명체크": check_team_status(kr_home, kr_away, existing_teams),
                "시즌": season,
                "리그명": lg_label,
                "경기날짜": date_str,
                "홈팀": kr_home,
                "원정팀": kr_away,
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

            bms_sorted = sorted(
                ev.get("bookmakers", []),
                key=lambda x: BM_PRIORITY.get(str(x.get("key", "")).lower(), 999),
            )
            for bm in bms_sorted:
                bm_key = str(bm.get("key", "")).lower()
                sheet_bm = API_TO_SHEET_BM.get(bm_key)
                if not sheet_bm or sheet_bm not in overseas_bookmakers:
                    continue
                if row[f"{sheet_bm}_홈"] > 0:
                    continue
                for mkt in bm.get("markets", []):
                    if mkt.get("key") != "h2h":
                        continue
                    h_odd, d_odd, a_odd = 0.0, 0.0, 0.0
                    for out in mkt.get("outcomes", []):
                        name = out.get("name", "")
                        price = float(out.get("price", 0.0))
                        if name == en_home:
                            h_odd = price
                        elif name == en_away:
                            a_odd = price
                        elif name.lower() == "draw":
                            d_odd = price
                    if h_odd > 0 and d_odd > 0 and a_odd > 0:
                        row[f"{sheet_bm}_홈"] = h_odd
                        row[f"{sheet_bm}_무"] = d_odd
                        row[f"{sheet_bm}_원"] = a_odd

            all_rows.append(row)

    if not all_rows:
        return pd.DataFrame(), remaining, " / ".join(errors) if errors else None

    df = pd.DataFrame(all_rows).sort_values("_sort").drop(columns=["_sort"]).reset_index(drop=True)
    return df, remaining, " / ".join(errors) if errors else None


def _encode_image_fast(uploaded_file):
    """이미지를 가로 최대 1280px JPEG로 압축해 base64 인코딩"""
    try:
        uploaded_file.seek(0)
    except Exception:
        pass
    img = Image.open(uploaded_file)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    max_w = 1280
    if img.width > max_w:
        ratio = max_w / float(img.width)
        img = img.resize((max_w, int(img.height * ratio)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode("utf-8")


@st.cache_data(ttl=600, show_spinner=False)
def _get_available_gemini_models(gemini_api_key):
    """현재 API 키에서 실제 호출 가능한 전체 Gemini 모델 조회 (음성/임베딩 등 제외)"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={gemini_api_key}"
    models = []
    try:
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            for m in resp.json().get("models", []):
                name = m.get("name", "").replace("models/", "")
                methods = m.get("supportedGenerationMethods", [])
                if "generateContent" not in methods:
                    continue
                low = name.lower()
                if "gemini" in low and not any(
                    x in low for x in [
                        "tts", "image", "audio", "embedding",
                        "live", "aqa", "robotics", "computer", "veo", "lyria"
                    ]
                ):
                    models.append(name)
    except Exception:
        pass

    preferred = [
        "gemini-2.5-flash",
        "gemini-flash-latest",
        "gemini-2.5-flash-lite",
        "gemini-flash-lite-latest",
        "gemini-3-flash-preview",
        "gemini-2.0-flash",
        "gemini-2.5-pro",
    ]
    result = [m for m in preferred if m in models]

    rest_non_omni = sorted(
        [m for m in models if m not in result and "omni" not in m.lower() and "flash" in m.lower()],
        reverse=True,
    )
    rest_pro = sorted(
        [m for m in models if m not in result and m not in rest_non_omni and "omni" not in m.lower()],
        reverse=True,
    )
    rest_omni = sorted(
        [m for m in models if m not in result and "omni" in m.lower()],
        reverse=True,
    )
    result.extend(rest_non_omni + rest_pro + rest_omni)

    for fb in preferred:
        if fb not in result:
            result.append(fb)
    return result


def get_ordered_gemini_models(gemini_api_key):
    """테스트로 선택된 모델(및 통과한 빠른 모델)을 최우선 배치한 호출 순서 반환"""
    base = [m for m in _get_available_gemini_models(gemini_api_key) if "omni" not in m.lower()]
    ordered = []

    sel = str(st.session_state.get("selected_gemini_model", "") or "").strip()
    if sel:
        ordered.append(sel)

    test_res = st.session_state.get("gemini_test_results") or []
    for r in test_res:
        if r.get("사용가능") and r.get("모델명") not in ordered:
            ordered.append(r["모델명"])

    for m in base:
        if m not in ordered:
            ordered.append(m)
    return ordered


def _probe_single_gemini_model(gemini_api_key, model_name, timeout=10):
    """단일 Gemini 모델에 짧은 테스트 신호를 보내 응답 가능 여부와 속도(초) 측정"""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={gemini_api_key}"
    payload = {
        "contents": [{"parts": [{"text": "OK"}]}],
        "generationConfig": {"maxOutputTokens": 4, "temperature": 0.0},
    }
    t0 = time.perf_counter()
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        elapsed = round(time.perf_counter() - t0, 2)
        if resp.status_code == 200:
            cands = resp.json().get("candidates") or []
            if cands:
                return {"모델명": model_name, "상태": "✅ 사용가능", "응답속도(초)": elapsed, "사용가능": True, "비고": "정상 응답"}
            return {"모델명": model_name, "상태": "⚠️ 빈 응답", "응답속도(초)": elapsed, "사용가능": False, "비고": "응답 비어 있음"}
        elif resp.status_code == 429:
            return {"모델명": model_name, "상태": "❌ 429 한도초과", "응답속도(초)": elapsed, "사용가능": False, "비고": "무료/일일 할당량 초과"}
        elif resp.status_code == 503:
            return {"모델명": model_name, "상태": "⏳ 503 혼잡", "응답속도(초)": elapsed, "사용가능": False, "비고": "서버 일시 혼잡"}
        elif resp.status_code == 404:
            return {"모델명": model_name, "상태": "❌ 404 미지원", "응답속도(초)": elapsed, "사용가능": False, "비고": "지원 종료/없음"}
        else:
            return {"모델명": model_name, "상태": f"❌ 오류({resp.status_code})", "응답속도(초)": elapsed, "사용가능": False, "비고": resp.text[:60]}
    except requests.exceptions.Timeout:
        return {"모델명": model_name, "상태": "⏳ 시간초과", "응답속도(초)": round(time.perf_counter() - t0, 2), "사용가능": False, "비고": f"{timeout}초 초과"}
    except Exception as e:
        return {"모델명": model_name, "상태": "❌ 연결오류", "응답속도(초)": round(time.perf_counter() - t0, 2), "사용가능": False, "비고": str(e)[:60]}


def render_gemini_model_tester(key_prefix="main"):
    """접이식 AI 모델 속도 테스트 & 자동 선택 바 (최대 20개 모델 병렬 테스트, 앱 전체 공용)"""
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
    cur_model = str(st.session_state.get("selected_gemini_model", "") or "").strip()
    exp_label = (
        f"🤖 AI 모델 연결 테스트 & 자동 선택 (현재 적용: {cur_model})"
        if cur_model
        else "🤖 AI 모델 연결 테스트 & 자동 선택 (현재: 자동 우선순위)"
    )
    open_flag = bool(st.session_state.pop(f"{key_prefix}_gemini_tester_open", False))
    msg_key = f"{key_prefix}_gemini_tester_msg"

    with st.expander(exp_label, expanded=open_flag):
        st.caption("스샷 AI 사용 전에 1번만 눌러두면, 현재 API 키에서 사용 가능한 모든 Gemini 모델(최대 20개) 속도를 동시 측정해 가장 빠른 모델로 자동 지정합니다.")

        if not gemini_api_key:
            st.error("Secrets에 `GEMINI_API_KEY`가 등록되어 있지 않습니다.")
            return

        c_t1, c_t2 = st.columns([1.4, 1.6])
        with c_t1:
            if st.button("⚡ 사용 가능한 AI 모델 전체 테스트 & 자동 선택", type="primary", use_container_width=True, key=f"{key_prefix}_btn_test_gemini"):
                candidates = _get_available_gemini_models(gemini_api_key)[:20]
                with st.spinner(f"AI 모델 {len(candidates)}개 응답 속도 병렬 테스트 중..."):
                    results = []
                    with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, max(1, len(candidates)))) as ex:
                        futs = {ex.submit(_probe_single_gemini_model, gemini_api_key, m, 10): m for m in candidates}
                        for fut in concurrent.futures.as_completed(futs):
                            results.append(fut.result())

                    results.sort(key=lambda r: (0 if r["사용가능"] else 1, r["응답속도(초)"]))
                    st.session_state["gemini_test_results"] = results
                    ok_list = [r for r in results if r["사용가능"]]

                    for k in list(st.session_state.keys()):
                        if k.endswith("_sel_gemini_model"):
                            st.session_state.pop(k, None)

                    if ok_list:
                        fastest = ok_list[0]["모델명"]
                        fast_sec = ok_list[0]["응답속도(초)"]
                        st.session_state["selected_gemini_model"] = fastest
                        st.session_state[msg_key] = ("success", f"✅ {len(ok_list)}/{len(results)}개 모델 정상! 가장 빠른 `{fastest}` ({fast_sec}초) 자동 선택 완료.")
                    else:
                        st.session_state["selected_gemini_model"] = ""
                        st.session_state[msg_key] = ("error", "❌ 현재 응답 가능한 모델이 없습니다. 잠시 후 다시 테스트해 주세요.")

                    st.session_state[f"{key_prefix}_gemini_tester_open"] = True
                    st.rerun()

        with c_t2:
            all_cands = get_ordered_gemini_models(gemini_api_key)[:20]
            opts = ["자동 (우선순위 순차 시도)"] + all_cands
            cur_idx = opts.index(cur_model) if cur_model in opts else 0
            w_key = f"{key_prefix}_sel_gemini_model"

            def _on_pick_model():
                picked = st.session_state.get(w_key, "")
                st.session_state["selected_gemini_model"] = "" if picked == "자동 (우선순위 순차 시도)" else picked
                for k in list(st.session_state.keys()):
                    if k.endswith("_sel_gemini_model") and k != w_key:
                        st.session_state.pop(k, None)
                st.session_state[f"{key_prefix}_gemini_tester_open"] = True

            st.selectbox(
                "직접 모델 선택 (테스트 시 자동 선택됨)",
                options=opts,
                index=cur_idx,
                key=w_key,
                on_change=_on_pick_model,
                label_visibility="collapsed",
            )

        if msg_key in st.session_state:
            lv, txt = st.session_state.pop(msg_key)
            if lv == "success":
                st.success(txt)
            else:
                st.error(txt)

        test_res = st.session_state.get("gemini_test_results")
        if test_res:
            df_res = pd.DataFrame(test_res)[["모델명", "상태", "응답속도(초)", "비고"]]
            st.dataframe(df_res, use_container_width=True, hide_index=True)


def _parse_json_array_robust(raw_text):
    """완전한 JSON 배열 파싱 + 응답이 중간에 잘렸을 때도 완성된 경기 객체 복구"""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw_text).strip(), flags=re.IGNORECASE)

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            list_vals = [v for v in parsed.values() if isinstance(v, list)]
            return (list_vals[0] if list_vals else [parsed]), False
        if isinstance(parsed, list):
            return parsed, False
    except Exception:
        pass

    m_arr = re.search(r"\[.*\]", cleaned, re.DOTALL)
    if m_arr:
        try:
            parsed = json.loads(m_arr.group(0))
            if isinstance(parsed, list):
                return parsed, False
        except Exception:
            pass

    decoder = json.JSONDecoder()
    recovered = []
    pos = 0
    n = len(cleaned)
    while pos < n:
        idx = cleaned.find("{", pos)
        if idx == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(cleaned, idx)
            if isinstance(obj, dict) and ("home" in obj or "odds" in obj):
                recovered.append(obj)
            pos = end_idx
        except Exception:
            pos = idx + 1

    if recovered:
        return recovered, True
    return None, False


def extract_odds_from_images(gemini_api_key, uploaded_files, overseas_bookmakers):
    """Gemini REST API 직접 호출 (추론 최소화 + 32K 출력 한도 + 잘린 JSON 자동 복구)"""
    bm_list_str = ", ".join(["배트맨"] + overseas_bookmakers)
    prompt = f"""
너는 축구 배당표 스크린샷 분석 전문가야.
첨부된 이미지(와이즈토토/배트맨, 오즈포탈, 오즈피디아 등)에서 경기별로 배당을 정리해서 공백/줄바꿈 없는 압축 JSON 배열로만 출력해줘.

[와이즈토토(배트맨) 이미지 규칙]
- 같은 경기(홈팀 : 원정팀)가 여러 줄로 나열되어 있어.
- 핸디캡(H)이나 언오버(U), SUM 표시가 없는 첫 번째 줄이 '배트맨' 일반 승/무/패 배당이야.
- 'H -1.0', 'H -2.0' 같은 줄이 있으면 handicap 필드에 "-1.0, -2.0"처럼 쉼표로 묶어줘. 없으면 null.
- 'U 2.5', 'U 3.5' 같은 줄이 있으면 ou 필드에 숫자(2.5 또는 3.5)를 넣어줘. 없으면 null.
- 'SUM' 줄은 무시해.

[대상 업체명 (정확히 이 이름 사용)]
{bm_list_str}

반드시 아래 JSON 배열 형식으로만 응답해 (설명·줄바꿈 최소화):
[{{"league":"PL","date":"26.12.22","home":"홈팀명","away":"원정팀명","handicap":"-1.0","ou":2.5,"odds":{{"배트맨":[1.80,3.40,4.10]}}}}]
"""
    parts = [{"text": prompt}]
    for f in uploaded_files:
        b64_str = _encode_image_fast(f)
        parts.append({
            "inline_data": {
                "mime_type": "image/jpeg",
                "data": b64_str,
            }
        })

    payload_fast = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 32768,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    payload_json = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 16384,
            "responseMimeType": "application/json",
        },
    }
    payload_plain = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 8192,
        },
    }

    candidate_models = get_ordered_gemini_models(gemini_api_key)
    errors = []
    best_partial = None

    for m_name in candidate_models[:10]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={gemini_api_key}"
        try:
            resp = requests.post(url, json=payload_fast, timeout=50)
            if resp.status_code == 400:
                resp = requests.post(url, json=payload_json, timeout=50)
            if resp.status_code == 400:
                resp = requests.post(url, json=payload_plain, timeout=50)

            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates") or []
                if cands:
                    finish_reason = cands[0].get("finishReason", "")
                    resp_parts = (cands[0].get("content") or {}).get("parts", [])
                    chunks = [p.get("text", "") for p in resp_parts if p.get("text") and not p.get("thought")]
                    if not chunks:
                        chunks = [p.get("text", "") for p in resp_parts if p.get("text")]
                    raw_text = "\n".join(chunks).strip()
                    if raw_text:
                        parsed, was_truncated = _parse_json_array_robust(raw_text)
                        if parsed and not was_truncated:
                            return parsed
                        if parsed and was_truncated:
                            if best_partial is None or len(parsed) > len(best_partial):
                                best_partial = parsed
                            errors.append(f"[{m_name}] 응답 중간 잘림({finish_reason}, {len(parsed)}경기 부분복구)")
                            continue
                        errors.append(f"[{m_name}] JSON 파싱실패({finish_reason}): {raw_text[:120]}")
                        continue
                errors.append(f"[{m_name}] 빈 응답")
            else:
                errors.append(f"[{m_name}] HTTP {resp.status_code}: {resp.text[:120]}")
        except Exception as e:
            errors.append(f"[{m_name}] {e}")

    if best_partial:
        return best_partial

    raise RuntimeError(" / ".join(errors))
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================
def _norm_team(name):
    return re.sub(r"\s+", "", str(name)).lower()


def save_df_to_scan_sheet(spreadsheet_id, df_checked, overseas_bookmakers):
    client = get_gspread_client()
    if not client:
        return 0, 0, "구글 시트 연결 실패"

    ws_scan = None
    all_data = None
    last_err = None
    for attempt in range(3):
        try:
            spreadsheet = client.open_by_key(spreadsheet_id)
            ws_scan = spreadsheet.worksheet("라운드스캔")
            all_data = ws_scan.get_all_values()
            last_err = None
            break
        except Exception as e:
            last_err = e
            if attempt < 2:
                time.sleep(3.0 * (attempt + 1))

    if last_err is not None:
        return 0, 0, f"구글 시트 API 일시 지연(잠시 후 다시 눌러주세요): {last_err}"

    if not all_data:
        return 0, 0, "'라운드스캔' 시트에 1행 헤더가 없습니다."

    header_row = [str(h).strip() for h in all_data[0]]
    end_col_letter = col_num_to_letter(len(header_row))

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
        for attempt in range(3):
            try:
                if key in existing_map:
                    r_idx = existing_map[key]
                    ws_scan.update(f"A{r_idx}:{end_col_letter}{r_idx}", [out_row], value_input_option="USER_ENTERED")
                    updated_cnt += 1
                else:
                    ws_scan.append_row(out_row, value_input_option="USER_ENTERED", table_range="A1")
                    appended_cnt += 1
                break
            except Exception as e:
                if attempt < 2:
                    time.sleep(2.5 * (attempt + 1))
                else:
                    return updated_cnt, appended_cnt, f"저장 중 API 지연({home} vs {away}): {e}"
        time.sleep(0.15)

    clear_sheet_cache()
    st.cache_data.clear()
    return updated_cnt, appended_cnt, None


def render_auto_scanner(spreadsheet_id, overseas_bookmakers):
    odds_api_key = st.secrets.get("ODDS_API_KEY", "")
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
    existing_teams = get_existing_sheet_teams(spreadsheet_id)

    if "auto_scan_df" not in st.session_state:
        st.session_state.auto_scan_df = pd.DataFrame()
    if "custom_team_map" not in st.session_state:
        st.session_state.custom_team_map = {}

    render_gemini_model_tester(key_prefix="auto_scan")

    c_api, c_ai = st.columns(2, gap="large")

    # 1) The Odds API 다중 리그 + 날짜 필터 수집
    with c_api:
        with st.container(border=True):
            st.markdown("##### 1️⃣ The Odds API 해외 7개사 일괄 수집 (13개 리그 · 날짜 컷)")
            st.caption("원하는 리그를 여러 개 고르고 날짜 범위를 지정하면 한글 팀명으로 자동 변환해 불러옵니다.")

            sel_leagues = st.multiselect(
                "수집할 리그 선택 (복수 선택 가능)",
                list(ODDS_API_LEAGUES.keys()),
                default=["🏴󠁧󠁢󠁥󠁮󠁧󠁿 잉글랜드 1부 (PL)", "🇪🇸 스페인 1부 (라리가)"],
                key="auto_api_leagues_multi",
            )
            c_d1, c_d2, c_d3 = st.columns([1.2, 1.2, 0.8])
            today_d = date.today()
            start_dt = c_d1.date_input("시작 날짜", value=today_d, key="auto_api_start_dt")
            end_dt = c_d2.date_input("종료 날짜", value=today_d + timedelta(days=3), key="auto_api_end_dt")
            auto_season = c_d3.text_input("시즌", value="26-27", key="auto_api_season")

            if st.button("📡 선택한 리그·날짜 배당 불러오기", type="primary", use_container_width=True, key="btn_fetch_odds_api"):
                if not odds_api_key:
                    st.error("Secrets에 `ODDS_API_KEY`가 등록되어 있지 않습니다.")
                elif not sel_leagues:
                    st.warning("리그를 1개 이상 선택해 주세요.")
                else:
                    with st.spinner(f"{len(sel_leagues)}개 리그 배당 불러오는 중..."):
                        df_new, rem, err = fetch_odds_api_multi(
                            odds_api_key, sel_leagues, start_dt, end_dt, auto_season,
                            overseas_bookmakers, existing_teams, st.session_state.custom_team_map
                        )
                    if err:
                        st.warning(err)
                    if df_new.empty:
                        st.warning("선택한 날짜 범위에 예정된 경기 배당이 없습니다.")
                    else:
                        st.session_state.auto_scan_df = df_new
                        st.success(f"✅ {len(df_new)}경기 불러오기 완료! (남은 무료 API 횟수: {rem}회)")

    # 2) AI 스크린샷 업로드 (API 배당 우선 · 빈칸만 채우기 적용)
    with c_ai:
        with st.container(border=True):
            st.markdown("##### 2️⃣ 스샷 AI 자동 입력 (API 우선 · 빈칸만 채우기)")
            st.caption("이미 API로 채워진 해외 업체는 그대로 유지하고, 배트맨·Bet365·Stake·10x10 등 빈칸만 채워줍니다.")

            df_cur = st.session_state.auto_scan_df
            target_options = ["🔄 자동 매칭 (팀명으로 기존 표에 빈칸 채우기 / 없으면 신규 추가)"]
            if not df_cur.empty:
                for idx, r in df_cur.iterrows():
                    target_options.append(f"#{idx + 1} {r['홈팀']} vs {r['원정팀']}")

            sel_target = st.selectbox("스샷 배당 반영 방식", target_options, key="auto_ai_target")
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

                            def _fill_row_api_first(df_t, r_i, item):
                                for bm_name, vals in (item.get("odds") or {}).items():
                                    if isinstance(vals, list) and len(vals) == 3 and f"{bm_name}_홈" in df_t.columns:
                                        try:
                                            v0, v1, v2 = float(vals[0] or 0.0), float(vals[1] or 0.0), float(vals[2] or 0.0)
                                        except Exception:
                                            continue
                                        cur_h = float(df_t.at[r_i, f"{bm_name}_홈"] or 0.0)
                                        # 배트맨은 항상 반영, 해외 업체는 비어 있을 때만(API 우선) 반영
                                        if bm_name == "배트맨" or cur_h <= 0.0:
                                            df_t.at[r_i, f"{bm_name}_홈"] = v0
                                            df_t.at[r_i, f"{bm_name}_무"] = v1
                                            df_t.at[r_i, f"{bm_name}_원"] = v2
                                if item.get("handicap"):
                                    df_t.at[r_i, "핸디캡기준"] = str(item["handicap"])
                                if item.get("ou"):
                                    try:
                                        df_t.at[r_i, "언오버기준"] = float(item["ou"])
                                    except Exception:
                                        pass

                            if sel_target.startswith("#") and not df_work.empty:
                                target_idx = int(sel_target.split(" ")[0].replace("#", "")) - 1
                                for item in extracted:
                                    _fill_row_api_first(df_work, target_idx, item)
                            else:
                                new_rows = []
                                for item in extracted:
                                    ex_h = _norm_team(item.get("home", ""))
                                    ex_a = _norm_team(item.get("away", ""))
                                    found_idx = None
                                    if not df_work.empty and ex_h and ex_a:
                                        for r_i, r_row in df_work.iterrows():
                                            rh = _norm_team(r_row["홈팀"])
                                            ra = _norm_team(r_row["원정팀"])
                                            if (ex_h in rh or rh in ex_h) and (ex_a in ra or ra in ex_a):
                                                found_idx = r_i
                                                break

                                    if found_idx is not None:
                                        _fill_row_api_first(df_work, found_idx, item)
                                    else:
                                        lg_raw = str(item.get("league", "")).strip()
                                        if lg_raw.upper() == "EPL":
                                            lg_raw = "PL"
                                        h_name = str(item.get("home", "")).strip()
                                        a_name = str(item.get("away", "")).strip()
                                        try:
                                            ou_val = float(item.get("ou") or 2.5)
                                        except Exception:
                                            ou_val = 2.5
                                        r_dict = {
                                            "저장": True,
                                            "팀명체크": check_team_status(h_name, a_name, existing_teams),
                                            "시즌": auto_season,
                                            "리그명": lg_raw or "기타",
                                            "경기날짜": str(item.get("date") or "").strip(),
                                            "홈팀": h_name,
                                            "원정팀": a_name,
                                            "배트맨_홈": 0.0, "배트맨_무": 0.0, "배트맨_원": 0.0,
                                            "핸디캡기준": str(item.get("handicap") or "-1.0"),
                                            "언오버기준": ou_val,
                                        }
                                        for obm in overseas_bookmakers:
                                            r_dict[f"{obm}_홈"] = 0.0
                                            r_dict[f"{obm}_무"] = 0.0
                                            r_dict[f"{obm}_원"] = 0.0
                                        for bm_name, vals in (item.get("odds") or {}).items():
                                            if isinstance(vals, list) and len(vals) == 3 and f"{bm_name}_홈" in r_dict:
                                                try:
                                                    r_dict[f"{bm_name}_홈"] = float(vals[0] or 0.0)
                                                    r_dict[f"{bm_name}_무"] = float(vals[1] or 0.0)
                                                    r_dict[f"{bm_name}_원"] = float(vals[2] or 0.0)
                                                except Exception:
                                                    pass
                                        new_rows.append(r_dict)

                                if new_rows:
                                    df_work = pd.concat([df_work, pd.DataFrame(new_rows)], ignore_index=True)

                            st.session_state.auto_scan_df = df_work
                            st.success(f"🎉 스샷 분석 완료! (총 {len(extracted)}경기 인식) 아래 검토표에서 확인해 주세요.")
                            st.rerun()
                        except Exception as e:
                            st.error(f"AI 분석 오류: {e}")

    # 3) 임시 검토표 + 자동번역 팀명 일괄 수정
    if not st.session_state.auto_scan_df.empty:
        st.markdown("##### 3️⃣ 임시 검토표 (팀명·배당 확인 및 직접 수정 후 체크한 경기만 저장)")
        st.caption("💡 `팀명체크`에 `⚠️ 확인`이 뜬 팀은 내 구글 시트 기존 팀명과 다르다는 뜻입니다. 아래 표에서 `홈팀`/`원정팀` 셀을 더블클릭해 직접 고치거나, 바로 아래 일괄 수정창을 이용하세요.")

        with st.expander("✏️ 자동번역 팀명 내 시트 기준으로 일괄 수정하기 (선택)", expanded=False):
            cur_teams = sorted(
                set(st.session_state.auto_scan_df["홈팀"].astype(str).str.strip())
                | set(st.session_state.auto_scan_df["원정팀"].astype(str).str.strip())
            )
            c_tm1, c_tm2, c_tm3 = st.columns([1.5, 1.5, 1])
            old_tm = c_tm1.selectbox("바꿀 팀명 (현재 검토표)", cur_teams, key="auto_fix_old_tm")
            sheet_tm_list = sorted(existing_teams)
            new_tm_sel = c_tm2.selectbox(
                "내 시트 기존 팀명에서 선택 (또는 직접 입력)",
                options=sheet_tm_list,
                index=None,
                placeholder="기존 시트 팀명 검색 또는 직접 입력",
                accept_new_options=True,
                key="auto_fix_new_tm",
            )
            if c_tm3.button("🔄 팀명 일괄 변경", use_container_width=True, key="btn_apply_team_rename"):
                if new_tm_sel and str(new_tm_sel).strip():
                    new_name = str(new_tm_sel).strip()
                    df_fix = st.session_state.auto_scan_df.copy()
                    df_fix["홈팀"] = df_fix["홈팀"].replace(old_tm, new_name)
                    df_fix["원정팀"] = df_fix["원정팀"].replace(old_tm, new_name)
                    df_fix["팀명체크"] = [
                        check_team_status(r["홈팀"], r["원정팀"], existing_teams)
                        for _, r in df_fix.iterrows()
                    ]
                    st.session_state.auto_scan_df = df_fix
                    st.session_state.custom_team_map[old_tm] = new_name
                    st.success(f"✅ `{old_tm}` ➔ `{new_name}` 변경 완료!")
                    st.rerun()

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
# ==================== PART 2 끝 ====================
