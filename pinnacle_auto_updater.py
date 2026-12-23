import os
import json
import time
import requests
import gspread
from datetime import datetime, timedelta, timezone
from google.oauth2.service_account import Credentials

# 12개 리그 (시트 리그명: The Odds API 키)
LEAGUE_TO_API_KEY = {
    "PL": "soccer_epl",
    "챔피언십": "soccer_efl_champ",
    "라리가": "soccer_spain_la_liga",
    "분데스리가": "soccer_germany_bundesliga",
    "세리에A": "soccer_italy_serie_a",
    "에레디비시": "soccer_netherlands_eredivisie",
    "포르투갈1부": "soccer_portugal_primeira_liga",
    "튀르키예1부": "soccer_turkey_super_league",
    "벨기에1부": "soccer_belgium_first_div",
    "UCL": "soccer_uefa_champs_league",
    "UEL": "soccer_uefa_europa_league",
    "UECL": "soccer_uefa_europa_conference_league",
}

# API 1회 호출로 함께 가져올 10개 키 (10개 이하 = 피나클 단독과 동일한 1크레딧, 앞쪽이 우선순위)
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

API_TO_SHEET_BM = {
    "pinnacle": "pinnacle",
    "onexbet": "1xbet",
    "williamhill": "william hill",
    "betway": "betway",
    "bwin": "bwin",
    "bwin_de": "bwin",
    "unibet_eu": "unibet",
    "unibet_uk": "unibet",
    "ladbrokes_uk": "ladbrokes",
    "ladbrokes_au": "ladbrokes",
}

BM_PRIORITY = {k: i for i, k in enumerate(TARGET_API_BOOKMAKERS)}
SHEET_BM_LIST = ["pinnacle", "1xbet", "william hill", "betway", "bwin", "unibet", "ladbrokes"]

AUTO_HEADERS = [
    "event_id", "상태", "리그명", "경기날짜", "시작시간(KST)", "commence_utc",
    "홈팀(영문)", "원정팀(영문)", "마지막갱신(KST)",
]
for _bm in SHEET_BM_LIST:
    AUTO_HEADERS.extend([f"{_bm}_홈", f"{_bm}_무", f"{_bm}_원"])

MAP_HEADERS = ["영문팀명", "시트한글팀명", "리그명"]


def col_num_to_letter(n):
    res = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        res = chr(65 + rem) + res
    return res


def parse_utc(iso_str):
    try:
        return datetime.strptime(str(iso_str).strip(), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def main():
    odds_api_key = os.environ["ODDS_API_KEY"].strip()
    spreadsheet_id = os.environ["SPREADSHEET_ID"].strip()
    gcp_json = json.loads(os.environ["GCP_SERVICE_ACCOUNT_JSON"].strip())

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(gcp_json, scopes=scopes)
    client = gspread.authorize(creds)
    ss = client.open_by_key(spreadsheet_id)

    # 1) 팀명매핑 시트 헤더 초기화
    ws_map = ss.worksheet("팀명매핑")
    if not ws_map.get_all_values():
        ws_map.update("A1:C1", [MAP_HEADERS], value_input_option="USER_ENTERED")

    # 2) 피나클자동 시트 헤더 초기화
    ws_auto = ss.worksheet("피나클자동")
    all_vals = ws_auto.get_all_values()
    end_col = col_num_to_letter(len(AUTO_HEADERS))
    if not all_vals or all_vals[0][:3] != AUTO_HEADERS[:3]:
        ws_auto.clear()
        ws_auto.update(f"A1:{end_col}1", [AUTO_HEADERS], value_input_option="USER_ENTERED")
        all_vals = [AUTO_HEADERS]

    now_utc = datetime.now(timezone.utc)
    now_kst = now_utc + timedelta(hours=9)
    now_kst_str = now_kst.strftime("%y.%m.%d %H:%M")

    # 3) 기존 데이터 로드 + 7일 지난 경기 자동 정리
    kept_rows = []
    removed_cnt = 0
    for r in all_vals[1:]:
        if not r or not r[0].strip():
            continue
        padded = r + [""] * max(0, len(AUTO_HEADERS) - len(r))
        c_utc = parse_utc(padded[5])
        if c_utc and (now_utc - c_utc) > timedelta(days=7):
            removed_cnt += 1
            continue
        kept_rows.append(padded[:len(AUTO_HEADERS)])

    event_map = {r[0]: idx for idx, r in enumerate(kept_rows)}

    # 4) 무료 /events API로 12개 리그 향후 48시간 경기 일정 수집 (크레딧 0 소모)
    horizon_utc = now_utc + timedelta(hours=48)
    new_events_cnt = 0
    last_rem, last_used = "?", "?"

    for lg_name, sport_key in LEAGUE_TO_API_KEY.items():
        ev_url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/events"
        try:
            resp = requests.get(ev_url, params={"apiKey": odds_api_key}, timeout=15)
            last_rem = resp.headers.get("x-requests-remaining", last_rem)
            last_used = resp.headers.get("x-requests-used", last_used)
            if resp.status_code != 200:
                continue
            events = resp.json()
        except Exception:
            continue

        for ev in events:
            ev_id = str(ev.get("id", "")).strip()
            c_str = str(ev.get("commence_time", "")).strip()
            c_utc = parse_utc(c_str)
            if not ev_id or not c_utc:
                continue
            if not (now_utc < c_utc <= horizon_utc):
                continue
            if ev_id in event_map:
                continue

            c_kst = c_utc + timedelta(hours=9)
            new_row = [
                ev_id,
                "대기",
                lg_name,
                c_kst.strftime("%y.%m.%d"),
                c_kst.strftime("%m/%d %H:%M"),
                c_str,
                str(ev.get("home_team", "")).strip(),
                str(ev.get("away_team", "")).strip(),
                "",
            ] + [""] * (len(SHEET_BM_LIST) * 3)

            event_map[ev_id] = len(kept_rows)
            kept_rows.append(new_row)
            new_events_cnt += 1

    # 5) 경기 시작 여부 체크 + 초기 1회(24h 내) / 마감 1회(35분 내) 대상 리그만 선별
    needed_leagues = set()
    initial_event_ids = set()
    closing_event_ids = set()

    for r in kept_rows:
        c_utc = parse_utc(r[5])
        if not c_utc:
            continue
        if now_utc >= c_utc:
            r[1] = "잠금"
            continue

        status = str(r[1]).strip()
        mins_left = (c_utc - now_utc).total_seconds() / 60.0

        # 마감 1회: 킥오프 35분 이내이며 아직 마감 수집 전인 경기
        if mins_left <= 35 and status != "마감완료":
            if r[2] in LEAGUE_TO_API_KEY:
                needed_leagues.add(r[2])
                closing_event_ids.add(r[0])
        # 초기 1회: 킥오프 24시간 이내이며 아직 1번도 배당 조회 안 한 '대기' 경기
        elif mins_left <= 1440 and status == "대기":
            if r[2] in LEAGUE_TO_API_KEY:
                needed_leagues.add(r[2])
                initial_event_ids.add(r[0])

    # 6) 필요한 리그만 골라서 7개사(10개 키) 배당 1회 호출 (리그당 1크레딧)
    updated_cnt = 0
    if needed_leagues:
        bm_param = ",".join(TARGET_API_BOOKMAKERS)
        for lg_name in sorted(needed_leagues):
            sport_key = LEAGUE_TO_API_KEY[lg_name]
            odds_url = f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
            params = {
                "apiKey": odds_api_key,
                "bookmakers": bm_param,
                "markets": "h2h",
                "oddsFormat": "decimal",
            }
            try:
                resp = requests.get(odds_url, params=params, timeout=15)
                last_rem = resp.headers.get("x-requests-remaining", last_rem)
                last_used = resp.headers.get("x-requests-used", last_used)
                if resp.status_code != 200:
                    print(f"[{lg_name}] 배당 API 오류: {resp.status_code}")
                    continue
                data = resp.json()
                print(f"[{lg_name}] 7개사(10키) 배당 조회 완료 (남은 크레딧: {last_rem} / 사용: {last_used})")
            except Exception as e:
                print(f"[{lg_name}] 요청 실패: {e}")
                continue

            for ev in data:
                ev_id = str(ev.get("id", "")).strip()
                if ev_id not in event_map:
                    continue
                r = kept_rows[event_map[ev_id]]
                c_utc = parse_utc(r[5])
                if not c_utc or now_utc >= c_utc:
                    r[1] = "잠금"
                    continue

                mins_left = (c_utc - now_utc).total_seconds() / 60.0
                en_h, en_a = r[6], r[7]
                changed = False
                filled_this_ev = set()

                bms_sorted = sorted(
                    ev.get("bookmakers", []),
                    key=lambda x: BM_PRIORITY.get(str(x.get("key", "")).lower(), 999),
                )
                for bm in bms_sorted:
                    sheet_bm = API_TO_SHEET_BM.get(str(bm.get("key", "")).lower())
                    if not sheet_bm or sheet_bm in filled_this_ev:
                        continue
                    bm_idx = SHEET_BM_LIST.index(sheet_bm)
                    col_start = 9 + bm_idx * 3

                    for mkt in bm.get("markets", []):
                        if mkt.get("key") != "h2h":
                            continue
                        oh, od, oa = "", "", ""
                        for out in mkt.get("outcomes", []):
                            nm = out.get("name", "")
                            pr = out.get("price", "")
                            if nm == en_h:
                                oh = pr
                            elif nm == en_a:
                                oa = pr
                            elif nm.lower() == "draw":
                                od = pr
                        if oh and od and oa:
                            r[col_start] = oh
                            r[col_start + 1] = od
                            r[col_start + 2] = oa
                            filled_this_ev.add(sheet_bm)
                            changed = True

                if changed:
                    r[8] = now_kst_str
                    updated_cnt += 1
                    if mins_left <= 35:
                        r[1] = "마감완료"
                    elif str(r[1]).strip() != "마감완료":
                        r[1] = "초기완료"

            # 조회 대상이었던 경기에 배당이 미제공된 경우에도 무한 재호출 방지
            for r in kept_rows:
                if r[2] != lg_name:
                    continue
                if r[0] in closing_event_ids and str(r[1]).strip() not in ("잠금", "마감완료"):
                    r[1] = "마감완료"
                elif r[0] in initial_event_ids and str(r[1]).strip() == "대기":
                    r[1] = "초기완료"

            time.sleep(0.2)
    else:
        print("배당 갱신 대상 리그 없음 (API 0회 소모).")

    # 7) 시트에 일괄 반영 (시작시간 순 정렬)
    kept_rows.sort(key=lambda x: x[5])
    ws_auto.clear()
    out_all = [AUTO_HEADERS] + kept_rows
    ws_auto.update(f"A1:{end_col}{len(out_all)}", out_all, value_input_option="USER_ENTERED")

    print(
        f"완료: 신규일정 +{new_events_cnt} / 7일초과 정리 -{removed_cnt} / "
        f"배당갱신 {updated_cnt}경기 | Odds API 크레딧 남음: {last_rem} (사용: {last_used})"
    )


if __name__ == "__main__":
    main()
