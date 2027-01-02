import os
import json
import time
import requests
import gspread
from datetime import datetime, timedelta, timezone
from google.oauth2.service_account import Credentials

KST = timezone(timedelta(hours=9))

# 13개 리그 (시트 리그명: The Odds API 키)
LEAGUE_TO_API_KEY = {
    "PL": "soccer_epl",
    "챔피언십": "soccer_efl_champ",
    "라리가": "soccer_spain_la_liga",
    "분데스리가": "soccer_germany_bundesliga",
    "세리에A": "soccer_italy_serie_a",
    "리그앙": "soccer_france_ligue_one",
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
AI_3_BM_LIST = ["10x10", "stake", "bet365"]

# 1) 피나클자동 시트 헤더 (7일 지나면 자동 정리되는 실시간/마감용)
AUTO_HEADERS = [
    "event_id", "상태", "리그명", "경기날짜", "시작시간(KST)", "commence_utc",
    "홈팀(영문)", "원정팀(영문)", "마지막갱신(KST)",
]
for _bm in SHEET_BM_LIST:
    AUTO_HEADERS.extend([f"{_bm}_홈", f"{_bm}_무", f"{_bm}_원"])

# 2) 18시고정배당 시트 헤더 (영구 누적: 자동 7개사 + 피나클 마감 + 스마트폰AI 3개사 빈칸)
FIXED18_HEADERS = [
    "event_id", "리그명", "경기날짜", "시작시간(KST)", "commence_utc",
    "홈팀(영문)", "원정팀(영문)", "홈팀(한글)", "원정팀(한글)", "18시수집시각(KST)",
]
for _bm in SHEET_BM_LIST:
    FIXED18_HEADERS.extend([f"{_bm}_홈", f"{_bm}_무", f"{_bm}_원"])
FIXED18_HEADERS.extend(["마감수집시각(KST)", "피나클마감_홈", "피나클마감_무", "피나클마감_원"])
for _ai_bm in AI_3_BM_LIST:
    FIXED18_HEADERS.extend([f"{_ai_bm}_홈", f"{_ai_bm}_무", f"{_ai_bm}_원"])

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


def lookup_kr_team(en_name, league, exact_map, fallback_map):
    key_en = str(en_name).strip().lower()
    key_lg = str(league).strip()
    if not key_en:
        return ""
    return exact_map.get((key_en, key_lg)) or fallback_map.get(key_en, "")


def ensure_grid_size(ws, min_rows, min_cols):
    cur_r, cur_c = ws.row_count, ws.col_count
    if cur_r < min_rows or cur_c < min_cols:
        ws.resize(rows=max(cur_r, min_rows), cols=max(cur_c, min_cols))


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

    # 1) 팀명매핑 시트 로드
    ws_map = ss.worksheet("팀명매핑")
    map_vals = ws_map.get_all_values()
    if not map_vals:
        ws_map.update("A1:C1", [MAP_HEADERS], value_input_option="USER_ENTERED")
        map_vals = [MAP_HEADERS]

    exact_map = {}
    fallback_map = {}
    for row in map_vals[1:]:
        if len(row) >= 2 and row[0].strip() and row[1].strip():
            en_k = row[0].strip().lower()
            kr_v = row[1].strip()
            lg_k = row[2].strip() if len(row) >= 3 else ""
            if lg_k:
                exact_map[(en_k, lg_k)] = kr_v
            if en_k not in fallback_map:
                fallback_map[en_k] = kr_v

    # 2) 피나클자동 시트 로드 및 열/헤더 확인
    ws_auto = ss.worksheet("피나클자동")
    ensure_grid_size(ws_auto, 1000, len(AUTO_HEADERS))
    all_vals = ws_auto.get_all_values()
    end_col = col_num_to_letter(len(AUTO_HEADERS))
    if not all_vals or all_vals[0][:3] != AUTO_HEADERS[:3]:
        ws_auto.clear()
        ws_auto.update(f"A1:{end_col}1", [AUTO_HEADERS], value_input_option="USER_ENTERED")
        all_vals = [AUTO_HEADERS]

    # 3) 18시고정배당 시트 로드 (영구 누적, 44열 자동 확장 + AI 3개사 값 보존)
    try:
        ws_fixed18 = ss.worksheet("18시고정배당")
    except gspread.WorksheetNotFound:
        ws_fixed18 = ss.add_worksheet(title="18시고정배당", rows=1000, cols=len(FIXED18_HEADERS))

    ensure_grid_size(ws_fixed18, 1000, len(FIXED18_HEADERS))
    fixed_all_vals = ws_fixed18.get_all_values()
    fixed_end_col = col_num_to_letter(len(FIXED18_HEADERS))
    fixed18_dirty = False

    if not fixed_all_vals or fixed_all_vals[0][:3] != FIXED18_HEADERS[:3]:
        ws_fixed18.update(f"A1:{fixed_end_col}1", [FIXED18_HEADERS], value_input_option="USER_ENTERED")
        fixed_all_vals = [FIXED18_HEADERS]
    elif len(fixed_all_vals[0]) < len(FIXED18_HEADERS):
        ws_fixed18.update(f"A1:{fixed_end_col}1", [FIXED18_HEADERS], value_input_option="USER_ENTERED")
        fixed_all_vals[0] = FIXED18_HEADERS

    fixed18_rows = []
    for r in fixed_all_vals[1:]:
        if not r or not r[0].strip():
            continue
        padded = r + [""] * max(0, len(FIXED18_HEADERS) - len(r))
        padded = padded[:len(FIXED18_HEADERS)]
        # 기존 미매핑 팀이 팀명매핑 시트에 새로 등록됐다면 자동 채우기
        if not padded[7].strip():
            kr_h = lookup_kr_team(padded[5], padded[1], exact_map, fallback_map)
            if kr_h:
                padded[7] = kr_h
                fixed18_dirty = True
        if not padded[8].strip():
            kr_a = lookup_kr_team(padded[6], padded[1], exact_map, fallback_map)
            if kr_a:
                padded[8] = kr_a
                fixed18_dirty = True
        fixed18_rows.append(padded)

    fixed18_map = {r[0]: idx for idx, r in enumerate(fixed18_rows)}

    now_utc = datetime.now(timezone.utc)
    now_kst = now_utc.astimezone(KST)
    now_kst_str = now_kst.strftime("%y.%m.%d %H:%M")

    # 18시 고정 스냅샷 시간대 (17:55 ~ 18:59 KST, 18:00 실행 누락 시 18:30이 자동 보완)
    is_fixed18_window = (now_kst.hour == 18) or (now_kst.hour == 17 and now_kst.minute >= 55)
    base_18_kst = now_kst.replace(hour=18, minute=0, second=0, microsecond=0)
    fixed18_cutoff_utc = (base_18_kst + timedelta(hours=24)).astimezone(timezone.utc)

    # 4) 피나클자동 기존 데이터 로드 + 7일 지난 경기 자동 정리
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

    # 5) 무료 /events API로 13개 리그 향후 48시간 경기 일정 수집 (크레딧 0 소모)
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

            c_kst = c_utc.astimezone(KST)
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

    # 6) 배당 갱신 대상 리그 선별: [매일 18시 고정 1회] + [킥오프 35분 전 마감 1회]
    needed_leagues = set()
    fixed18_event_ids = set()
    closing_event_ids = set()

    for r in kept_rows:
        c_utc = parse_utc(r[5])
        if not c_utc:
            continue
        if now_utc >= c_utc:
            r[1] = "잠금"
            continue

        ev_id = r[0]
        status = str(r[1]).strip()
        mins_left = (c_utc - now_utc).total_seconds() / 60.0

        # (A) 마감 1회: 킥오프 35분 이내이며 아직 마감 수집 전인 경기
        if mins_left <= 35 and status != "마감완료":
            if r[2] in LEAGUE_TO_API_KEY:
                needed_leagues.add(r[2])
                closing_event_ids.add(ev_id)

        # (B) 매일 18시 고정 1회: 오늘 18시 ~ 내일 18시 시작 경기 중 아직 18시 수집 전인 경기
        if (
            is_fixed18_window
            and c_utc <= fixed18_cutoff_utc
            and ev_id not in fixed18_map
            and status not in ("18시완료", "마감완료", "잠금")
        ):
            if r[2] in LEAGUE_TO_API_KEY:
                needed_leagues.add(r[2])
                fixed18_event_ids.add(ev_id)

    # 7) 필요한 리그만 골라서 7개사(10개 키) 배당 1회 호출 (리그당 1크레딧)
    updated_cnt = 0
    fixed18_added_cnt = 0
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
                extracted_odds = {}

                bms_sorted = sorted(
                    ev.get("bookmakers", []),
                    key=lambda x: BM_PRIORITY.get(str(x.get("key", "")).lower(), 999),
                )
                for bm in bms_sorted:
                    sheet_bm = API_TO_SHEET_BM.get(str(bm.get("key", "")).lower())
                    if not sheet_bm or sheet_bm in extracted_odds:
                        continue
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
                            extracted_odds[sheet_bm] = (oh, od, oa)

                if not extracted_odds:
                    continue

                # (1) 피나클자동 시트 업데이트
                for sheet_bm, (oh, od, oa) in extracted_odds.items():
                    bm_idx = SHEET_BM_LIST.index(sheet_bm)
                    col_start = 9 + bm_idx * 3
                    r[col_start] = oh
                    r[col_start + 1] = od
                    r[col_start + 2] = oa

                r[8] = now_kst_str
                updated_cnt += 1
                if ev_id in closing_event_ids or mins_left <= 35:
                    r[1] = "마감완료"
                elif ev_id in fixed18_event_ids:
                    r[1] = "18시완료"

                # (2) 18시고정배당 시트 신규 추가 (자동 7개사 기입 + AI 3개사 9칸은 빈칸으로 확보)
                if ev_id in fixed18_event_ids and ev_id not in fixed18_map:
                    kr_h = lookup_kr_team(en_h, r[2], exact_map, fallback_map)
                    kr_a = lookup_kr_team(en_a, r[2], exact_map, fallback_map)
                    new_fixed = (
                        [
                            ev_id,
                            r[2],
                            r[3],
                            r[4],
                            r[5],
                            en_h,
                            en_a,
                            kr_h,
                            kr_a,
                            now_kst_str,
                        ]
                        + [""] * (len(SHEET_BM_LIST) * 3)
                        + ["", "", "", ""]
                        + [""] * (len(AI_3_BM_LIST) * 3)
                    )

                    for sheet_bm, (oh, od, oa) in extracted_odds.items():
                        bm_idx = SHEET_BM_LIST.index(sheet_bm)
                        col_start = 10 + bm_idx * 3
                        new_fixed[col_start] = oh
                        new_fixed[col_start + 1] = od
                        new_fixed[col_start + 2] = oa

                    fixed18_map[ev_id] = len(fixed18_rows)
                    fixed18_rows.append(new_fixed)
                    fixed18_added_cnt += 1
                    fixed18_dirty = True

                # (3) 18시고정배당 시트에 직전 피나클 마감 배당 보조 기록 (18시 배당 & AI 3개사는 유지)
                if (ev_id in closing_event_ids or mins_left <= 35) and ev_id in fixed18_map:
                    if "pinnacle" in extracted_odds:
                        fr = fixed18_rows[fixed18_map[ev_id]]
                        ph, pd, pa = extracted_odds["pinnacle"]
                        fr[31] = now_kst_str
                        fr[32] = ph
                        fr[33] = pd
                        fr[34] = pa
                        fixed18_dirty = True

            # 조회 대상이었던 경기에 배당이 미제공된 경우에도 무한 재호출 방지
            for r in kept_rows:
                if r[2] != lg_name:
                    continue
                if r[0] in closing_event_ids and str(r[1]).strip() not in ("잠금", "마감완료"):
                    r[1] = "마감완료"
                elif r[0] in fixed18_event_ids and str(r[1]).strip() not in ("잠금", "마감완료", "18시완료"):
                    r[1] = "18시완료"

            time.sleep(0.2)
    else:
        print("배당 갱신 대상 리그 없음 (API 0회 소모).")

    # 8) 피나클자동 시트 일괄 반영 (시작시간 순 정렬)
    kept_rows.sort(key=lambda x: x[5])
    out_all = [AUTO_HEADERS] + kept_rows
    ensure_grid_size(ws_auto, len(out_all) + 50, len(AUTO_HEADERS))
    ws_auto.clear()
    ws_auto.update(f"A1:{end_col}{len(out_all)}", out_all, value_input_option="USER_ENTERED")

    # 9) 18시고정배당 시트 반영 (AI 3개사 9칸까지 함께 정렬·보존)
    if fixed18_dirty:
        fixed18_rows.sort(key=lambda x: x[4])
        out_fixed = [FIXED18_HEADERS] + fixed18_rows
        ensure_grid_size(ws_fixed18, len(out_fixed) + 200, len(FIXED18_HEADERS))
        ws_fixed18.update(f"A1:{fixed_end_col}{len(out_fixed)}", out_fixed, value_input_option="USER_ENTERED")

    print(
        f"완료: 신규일정 +{new_events_cnt} / 7일초과 정리 -{removed_cnt} / "
        f"피나클자동 갱신 {updated_cnt}경기 / 18시고정 신규 +{fixed18_added_cnt}경기 | "
        f"Odds API 크레딧 남음: {last_rem} (사용: {last_used})"
    )


if __name__ == "__main__":
    main()
