import os
import json
import re
import time
import requests
import gspread
from datetime import datetime, timedelta, timezone
from google.oauth2.service_account import Credentials

# 시트 리그명 -> The Odds API 키 매핑 (9개 리그)
LEAGUE_TO_API_KEY = {
    "PL": "soccer_epl",
    "챔피언십": "soccer_efl_champ",
    "라리가": "soccer_spain_la_liga",
    "분데스리가": "soccer_germany_bundesliga",
    "세리에A": "soccer_italy_serie_a",
    "에레디비시": "soccer_netherlands_eredivisie",
    "UCL": "soccer_uefa_champs_league",
    "UEL": "soccer_uefa_europa_league",
    "UECL": "soccer_uefa_europa_conference_league",
}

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
    # 에레디비시
    "Ajax": "아약스", "PSV Eindhoven": "PSV", "Feyenoord": "페예노르트",
    "AZ Alkmaar": "AZ알크마르", "FC Twente": "트벤테", "FC Utrecht": "위트레흐트",
}


def norm(s):
    return re.sub(r"\s+", "", str(s)).lower()


def translate_team(en_name):
    clean = str(en_name).strip()
    if clean in TEAM_EN_TO_KR:
        return TEAM_EN_TO_KR[clean]
    for k, v in TEAM_EN_TO_KR.items():
        if k.lower() == clean.lower():
            return v
    return clean


def main():
    odds_api_key = os.environ["ODDS_API_KEY"]
    spreadsheet_id = os.environ["SPREADSHEET_ID"]
    gcp_json = json.loads(os.environ["GCP_SERVICE_ACCOUNT_JSON"])

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(gcp_json, scopes=scopes)
    client = gspread.authorize(creds)

    ws = client.open_by_key(spreadsheet_id).worksheet("라운드스캔")
    all_values = ws.get_all_values()
    if len(all_values) < 2:
        print("라운드스캔 시트에 데이터가 없습니다. 종료합니다.")
        return

    headers = [h.strip() for h in all_values[0]]
    try:
        idx_lg = headers.index("리그명")
        idx_dt = headers.index("경기날짜")
        idx_h = headers.index("홈팀")
        idx_a = headers.index("원정팀")
        idx_ph = headers.index("pinnacle_홈")
        idx_pd = headers.index("pinnacle_무")
        idx_pa = headers.index("pinnacle_원")
    except ValueError as e:
        print(f"필수 헤더 컬럼을 찾을 수 없습니다: {e}")
        return

    # KST 기준 오늘 ~ 내일 날짜에 해당하는 경기만 대상 (API 횟수 절약)
    now_utc = datetime.now(timezone.utc)
    now_kst = now_utc + timedelta(hours=9)
    valid_dates = {
        now_kst.strftime("%y.%m.%d"),
        (now_kst + timedelta(days=1)).strftime("%y.%m.%d"),
    }

    target_rows = []
    needed_leagues = set()
    for r_idx, row in enumerate(all_values[1:], start=2):
        if len(row) <= max(idx_lg, idx_dt, idx_h, idx_a):
            continue
        lg = row[idx_lg].strip()
        dt_str = row[idx_dt].strip()
        home = row[idx_h].strip()
        away = row[idx_a].strip()
        if lg in LEAGUE_TO_API_KEY and dt_str in valid_dates and home and away:
            needed_leagues.add(lg)
            target_rows.append((r_idx, lg, home, away))

    if not needed_leagues:
        print(f"오늘/내일({valid_dates}) 예정된 대상 경기가 없습니다. API 호출 0회로 종료합니다.")
        return

    print(f"업데이트 대상 리그: {sorted(needed_leagues)}")
    updated_count = 0

    for lg in sorted(needed_leagues):
        sport_key = LEAGUE_TO_API_KEY[lg]
        url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
        params = {
            "apiKey": odds_api_key,
            "regions": "eu",
            "bookmakers": "pinnacle",
            "markets": "h2h",
            "oddsFormat": "decimal",
        }
        resp = requests.get(url, params=params, timeout=15)
        rem = resp.headers.get("x-requests-remaining", "?")
        if resp.status_code != 200:
            print(f"[{lg}] API 오류: {resp.status_code}")
            continue

        events = resp.json()
        print(f"[{lg}] API 조회 완료 (남은 횟수: {rem})")

        for ev in events:
            commence_str = ev.get("commence_time", "")
            try:
                commence_utc = datetime.strptime(commence_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            except Exception:
                continue

            # 경기 시작 이후에는 절대 덮어쓰지 않음 (마감 배당 잠금)
            if now_utc >= commence_utc:
                continue

            en_h = ev.get("home_team", "").strip()
            en_a = ev.get("away_team", "").strip()
            kr_h = translate_team(en_h)
            kr_a = translate_team(en_a)

            # 피나클 배당 추출
            p_h, p_d, p_a = 0.0, 0.0, 0.0
            for bm in ev.get("bookmakers", []):
                if bm.get("key", "").lower() != "pinnacle":
                    continue
                for mkt in bm.get("markets", []):
                    if mkt.get("key") != "h2h":
                        continue
                    for out in mkt.get("outcomes", []):
                        name = out.get("name", "")
                        price = float(out.get("price", 0.0))
                        if name == en_h:
                            p_h = price
                        elif name == en_a:
                            p_a = price
                        elif name.lower() == "draw":
                            p_d = price

            if not (p_h > 0 and p_d > 0 and p_a > 0):
                continue

            # 라운드스캔 시트에서 일치하는 경기 행 찾아 피나클 3칸만 업데이트
            nh, na = norm(kr_h), norm(kr_a)
            for r_idx, r_lg, r_h, r_a in target_rows:
                if r_lg != lg:
                    continue
                rh, ra = norm(r_h), norm(r_a)
                if (nh in rh or rh in nh) and (na in ra or ra in na):
                    ws.update_cell(r_idx, idx_ph + 1, p_h)
                    ws.update_cell(r_idx, idx_pd + 1, p_d)
                    ws.update_cell(r_idx, idx_pa + 1, p_a)
                    updated_count += 1
                    print(f"  ✅ [{r_h} vs {r_a}] 피나클 갱신: {p_h} / {p_d} / {p_a}")
                    time.sleep(0.2)
                    break

    print(f"총 {updated_count}경기 피나클 배당 자동 갱신 완료.")


if __name__ == "__main__":
    main()
