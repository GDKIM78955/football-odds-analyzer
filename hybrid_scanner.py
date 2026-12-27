# ==================== PART 1 시작 ====================
import json
import re
import time
from datetime import datetime, timedelta, timezone
import requests
import streamlit as st
import pandas as pd
from database import get_gspread_client, load_sheet_data, clear_sheet_cache
from auto_scanner import (
    get_existing_sheet_teams,
    translate_team,
    check_team_status,
    save_df_to_scan_sheet,
    render_gemini_model_tester,
    get_ordered_gemini_models,
    _encode_image_fast,
    _parse_json_array_robust,
    _norm_team,
)

KST = timezone(timedelta(hours=9))
AUTO_7_BMS = ["pinnacle", "1xbet", "william hill", "betway", "bwin", "unibet", "ladbrokes"]
AI_3_BMS = ["10x10", "stake", "bet365"]
DEFAULT_EXCLUDED_LEAGUES = ["포르투갈1부", "벨기에1부", "튀르키예1부"]
AI3_SHEET_HEADERS = [
    "리그명", "경기날짜", "홈팀", "원정팀",
    "10x10_홈", "10x10_무", "10x10_원",
    "stake_홈", "stake_무", "stake_원",
    "bet365_홈", "bet365_무", "bet365_원",
]


def _safe_odd(val):
    try:
        s = str(val).strip().replace(",", "")
        if not s:
            return 0.0
        v = float(s)
        return round(v, 2) if v >= 1.01 else 0.0
    except Exception:
        return 0.0


def _parse_date_safe(val):
    s = str(val).strip()
    if not s:
        return None
    for fmt in ("%y.%m.%d", "%Y.%m.%d", "%Y-%m-%d", "%y-%m-%d", "%Y/%m/%d", "%y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            continue
    return None


def _load_team_map_dict(spreadsheet_id):
    exact_map, fb_map = {}, {}
    df_map = load_sheet_data("팀명매핑", spreadsheet_id)
    if df_map is None or df_map.empty:
        return exact_map, fb_map
    for _, r in df_map.iterrows():
        en = str(r.get("영문팀명", "")).strip().lower()
        kr = str(r.get("시트한글팀명", "")).strip()
        lg = str(r.get("리그명", "")).strip()
        if en and kr:
            if lg:
                exact_map[(en, lg)] = kr
            if en not in fb_map:
                fb_map[en] = kr
    return exact_map, fb_map


def _resolve_team_name(raw_name, league, exact_map, fb_map, custom_map):
    clean = str(raw_name).strip()
    if not clean:
        return ""
    if custom_map and clean in custom_map:
        return custom_map[clean]
    low = clean.lower()
    if (low, str(league).strip()) in exact_map:
        return exact_map[(low, str(league).strip())]
    if low in fb_map:
        return fb_map[low]
    return translate_team(clean, custom_map)


def _is_mapped_team(en_name, league, kr_sheet, exact_map, fb_map, existing_teams):
    """영문팀이 팀명매핑 시트에 등록돼 있거나 시트 한글팀명이 기존 DB 팀명과 일치하는지 확인"""
    if kr_sheet and existing_teams and kr_sheet in existing_teams:
        return True
    low = str(en_name or "").strip().lower()
    if not low:
        return True
    return ((low, str(league).strip()) in exact_map) or (low in fb_map)


def _make_base_row(season, league, date_str, home, away, overseas_bookmakers, existing_teams, default_save=False):
    row = {
        "저장": bool(default_save),
        "팀명체크": check_team_status(home, away, existing_teams),
        "시즌": season,
        "리그명": league or "기타",
        "경기날짜": date_str,
        "홈팀": home,
        "원정팀": away,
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
    return row


def _find_match_idx(df, home, away):
    if df is None or df.empty:
        return None
    nh, na = _norm_team(home), _norm_team(away)
    if not nh or not na:
        return None
    for r_i, r in df.iterrows():
        rh = _norm_team(r.get("홈팀", ""))
        ra = _norm_team(r.get("원정팀", ""))
        if not rh or not ra:
            continue
        if (nh == rh or nh in rh or rh in nh) and (na == ra or na in ra or ra in na):
            return r_i
    return None


def _apply_pending_editor_edits(editor_key):
    """data_editor에서 사용자가 직접 수정한 값(배당·기준선·체크)을 버튼 실행 전 df에 동기화"""
    ed_state = st.session_state.get(editor_key)
    df = st.session_state.get("hybrid_scan_df")
    if not isinstance(ed_state, dict) or df is None or df.empty:
        return
    edited_rows = ed_state.get("edited_rows") or {}
    deleted_rows = ed_state.get("deleted_rows") or []
    added_rows = ed_state.get("added_rows") or []
    if not edited_rows and not deleted_rows and not added_rows:
        return

    df_new = df.copy().reset_index(drop=True)
    for r_idx, changes in edited_rows.items():
        try:
            r_i = int(r_idx)
        except Exception:
            continue
        if 0 <= r_i < len(df_new):
            for col_k, val in changes.items():
                if col_k in df_new.columns:
                    df_new.at[r_i, col_k] = val
    if deleted_rows:
        drop_idxs = [int(i) for i in deleted_rows if 0 <= int(i) < len(df_new)]
        if drop_idxs:
            df_new = df_new.drop(index=drop_idxs).reset_index(drop=True)
    if added_rows:
        df_new = pd.concat([df_new, pd.DataFrame(added_rows)], ignore_index=True)
    st.session_state.hybrid_scan_df = df_new


def _save_team_mappings_and_sync_18(spreadsheet_id, new_mappings):
    """사용자가 직접 지정한 팀명매핑을 시트에 저장 + 18시고정배당 한글팀명 즉시 동기화"""
    client = get_gspread_client()
    if not client:
        return False, "구글 시트 연결 실패"
    try:
        ss = client.open_by_key(spreadsheet_id)
        ws_map = ss.worksheet("팀명매핑")
        vals = ws_map.get_all_values()
        if not vals:
            ws_map.append_row(["영문팀명", "시트한글팀명", "리그명"], value_input_option="USER_ENTERED")
            vals = [["영문팀명", "시트한글팀명", "리그명"]]

        existing_keys = {
            (str(r[0]).strip().lower(), str(r[2]).strip() if len(r) >= 3 else "")
            for r in vals[1:] if len(r) >= 2 and str(r[0]).strip()
        }

        added = 0
        lookup_exact, lookup_fb = {}, {}
        for item in new_mappings:
            en_c = str(item.get("en", "")).strip()
            kr_c = str(item.get("kr", "")).strip()
            lg_c = str(item.get("lg", "")).strip()
            if not en_c or not kr_c:
                continue
            lookup_exact[(en_c.lower(), lg_c)] = kr_c
            lookup_fb[en_c.lower()] = kr_c
            if (en_c.lower(), lg_c) not in existing_keys:
                ws_map.append_row([en_c, kr_c, lg_c], value_input_option="USER_ENTERED")
                existing_keys.add((en_c.lower(), lg_c))
                added += 1

        synced = 0
        try:
            ws_18 = ss.worksheet("18시고정배당")
            f_vals = ws_18.get_all_values()
            batch_reqs = []
            for row_num, r in enumerate(f_vals[1:], start=2):
                if len(r) < 7:
                    continue
                lg = str(r[1]).strip()
                en_h = str(r[5]).strip()
                en_a = str(r[6]).strip()
                cur_kh = str(r[7]).strip() if len(r) > 7 else ""
                cur_ka = str(r[8]).strip() if len(r) > 8 else ""
                new_kh = cur_kh or lookup_exact.get((en_h.lower(), lg)) or lookup_fb.get(en_h.lower(), "")
                new_ka = cur_ka or lookup_exact.get((en_a.lower(), lg)) or lookup_fb.get(en_a.lower(), "")
                if new_kh != cur_kh or new_ka != cur_ka:
                    batch_reqs.append({"range": f"H{row_num}:I{row_num}", "values": [[new_kh, new_ka]]})
                    synced += 1
            if batch_reqs:
                ws_18.batch_update(batch_reqs, value_input_option="USER_ENTERED")
        except Exception:
            pass

        clear_sheet_cache()
        return True, f"팀명매핑 +{added}건 저장 완료 (18시고정배당 {synced}경기 한글팀명 반영)"
    except Exception as e:
        return False, f"팀명매핑 저장 오류: {e}"


def _load_fixed7_into_df(
    df_cur, spreadsheet_id, source_sheet, start_dt, end_dt,
    season, overseas_bookmakers, existing_teams, exact_map, fb_map, custom_map,
    only_match_existing=True, excluded_leagues=None
):
    """18시고정배당(또는 피나클자동) 시트에서 7개사 배당만 크레딧 0으로 불러와 병합
    - 검토표에 경기가 있고 only_match_existing=True이면 기존 경기(배트맨 배당·기준선 유지)에만 배당 채움
    - 미매핑 영문팀 때문에 적용되지 못한 경기는 unmapped_games 목록으로 반환해 사용자 직접 매핑 유도
    """
    df_src = load_sheet_data(source_sheet, spreadsheet_id)
    if df_src is None or df_src.empty:
        return df_cur, 0, 0, [], f"'{source_sheet}' 시트에 저장된 경기가 없습니다."

    excluded_set = set(excluded_leagues or [])
    df_work = df_cur.copy().reset_index(drop=True) if (df_cur is not None and not df_cur.empty) else pd.DataFrame()
    has_existing = not df_work.empty
    strict_merge_only = has_existing and bool(only_match_existing)

    matched_cnt = 0
    added_cnt = 0
    new_rows = []
    unmapped_games = []

    for _, sr in df_src.iterrows():
        dt_str = str(sr.get("경기날짜", "")).strip()
        dt_obj = _parse_date_safe(dt_str)
        if dt_obj and not (start_dt <= dt_obj <= end_dt):
            continue

        lg = str(sr.get("리그명", "")).strip() or "기타"
        if lg in excluded_set:
            continue

        en_h = str(sr.get("홈팀(영문)", "")).strip()
        en_a = str(sr.get("원정팀(영문)", "")).strip()
        kr_h_sheet = str(sr.get("홈팀(한글)", "")).strip()
        kr_a_sheet = str(sr.get("원정팀(한글)", "")).strip()

        kr_h = kr_h_sheet or _resolve_team_name(en_h, lg, exact_map, fb_map, custom_map)
        kr_a = kr_a_sheet or _resolve_team_name(en_a, lg, exact_map, fb_map, custom_map)
        if not kr_h or not kr_a:
            continue

        odds_7 = {}
        for bm in AUTO_7_BMS:
            if bm not in overseas_bookmakers:
                continue
            oh = _safe_odd(sr.get(f"{bm}_홈", ""))
            od = _safe_odd(sr.get(f"{bm}_무", ""))
            oa = _safe_odd(sr.get(f"{bm}_원", ""))
            if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                odds_7[bm] = (oh, od, oa)
        if not odds_7:
            continue

        found_idx = _find_match_idx(df_work, kr_h, kr_a)
        if found_idx is None and en_h and en_a:
            found_idx = _find_match_idx(df_work, en_h, en_a)

        h_mapped = _is_mapped_team(en_h, lg, kr_h_sheet, exact_map, fb_map, existing_teams)
        a_mapped = _is_mapped_team(en_a, lg, kr_a_sheet, exact_map, fb_map, existing_teams)

        if found_idx is not None:
            for bm, (oh, od, oa) in odds_7.items():
                df_work.at[found_idx, f"{bm}_홈"] = oh
                df_work.at[found_idx, f"{bm}_무"] = od
                df_work.at[found_idx, f"{bm}_원"] = oa
            if dt_str and not str(df_work.at[found_idx, "경기날짜"]).strip():
                df_work.at[found_idx, "경기날짜"] = dt_str
            matched_cnt += 1
        else:
            if (not h_mapped) or (not a_mapped):
                unmapped_games.append({
                    "league": lg, "date": dt_str,
                    "en_h": en_h, "en_a": en_a,
                    "kr_h": kr_h, "kr_a": kr_a,
                    "h_mapped": h_mapped, "a_mapped": a_mapped,
                })
            if not strict_merge_only:
                row = _make_base_row(
                    season, lg, dt_str, kr_h, kr_a,
                    overseas_bookmakers, existing_teams, default_save=False
                )
                for bm, (oh, od, oa) in odds_7.items():
                    row[f"{bm}_홈"] = oh
                    row[f"{bm}_무"] = od
                    row[f"{bm}_원"] = oa
                new_rows.append(row)
                added_cnt += 1

    if new_rows:
        df_work = pd.concat([df_work, pd.DataFrame(new_rows)], ignore_index=True)

    return df_work, matched_cnt, added_cnt, unmapped_games, None


def _call_gemini_rest(gemini_api_key, parts, max_tokens=16384):
    """auto_scanner.py와 동일한 우선순위 모델로 Gemini REST 호출"""
    payload_fast = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": max_tokens,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingBudget": 0},
        },
    }
    payload_json = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": min(max_tokens, 16384),
            "responseMimeType": "application/json",
        },
    }
    payload_plain = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 8192},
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
                cands = resp.json().get("candidates") or []
                if cands:
                    resp_parts = (cands[0].get("content") or {}).get("parts", [])
                    chunks = [p.get("text", "") for p in resp_parts if p.get("text") and not p.get("thought")]
                    if not chunks:
                        chunks = [p.get("text", "") for p in resp_parts if p.get("text")]
                    raw_text = "\n".join(chunks).strip()
                    if raw_text:
                        parsed, was_trunc = _parse_json_array_robust(raw_text)
                        if parsed and not was_trunc:
                            return parsed
                        if parsed and was_trunc:
                            if best_partial is None or len(parsed) > len(best_partial):
                                best_partial = parsed
                            errors.append(f"[{m_name}] 부분복구({len(parsed)}경기)")
                            continue
                        errors.append(f"[{m_name}] JSON 파싱실패")
                        continue
                errors.append(f"[{m_name}] 빈 응답")
            else:
                errors.append(f"[{m_name}] HTTP {resp.status_code}")
        except Exception as e:
            errors.append(f"[{m_name}] {e}")

    if best_partial:
        return best_partial
    raise RuntimeError(" / ".join(errors))


def _extract_batman_only_from_images(gemini_api_key, uploaded_files, ref_teams):
    """배트맨 스샷 전용: 일반 승/무/패 배당 + 핸디캡/언오버 기준선만 추출 (핸디·언오버 배당 무시)"""
    team_hint = ", ".join(sorted(ref_teams)[:150]) if ref_teams else ""
    prompt = f"""
너는 대한민국 프로토 승부식(와이즈토토/배트맨) 축구 배당표 스크린샷 전문 분석기야.
첨부된 이미지에서 경기별로 아래 항목만 추출해 공백 없는 JSON 배열로 출력해줘.

[필수 규칙]
1. 같은 경기(홈팀 vs 원정팀)가 여러 줄로 나열되어 있어.
2. '일반' 줄(H/U/SUM 표시가 없는 줄)의 **승/무/패 3개 배당만** batman 배열 [홈, 무, 원정]에 넣어줘.
3. 핸디캡 줄('H -1.0', 'H +1.0', 'H -2.0' 등)이 있으면 **기준선 숫자만** handicap 필드에 쉼표로 묶어 넣어줘 (예: "-1.0, -2.0"). **핸디캡 배당 숫자는 완전히 무시해.**
4. 언더오버 줄('U 2.5', 'U 3.5' 등)이 있으면 **기준선 숫자만** ou 필드에 넣어줘 (예: 2.5). **언더/오버 배당 숫자는 완전히 무시해.**
5. 'SUM' 줄은 무시해.
6. 팀명은 가능하면 아래 기존 시트 팀명 표기를 우선 사용해줘:
{team_hint}

출력 JSON 형식(설명 없이 배열만):
[{{"league":"PL","date":"26.12.23","home":"아스널","away":"첼시","batman":[1.85,3.40,3.80],"handicap":"-1.0","ou":2.5}}]
"""
    parts = [{"text": prompt}]
    for f in uploaded_files:
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": _encode_image_fast(f)}})
    return _call_gemini_rest(gemini_api_key, parts, max_tokens=32768)


def _parse_ai3_from_text(raw_text, gemini_api_key, ref_teams):
    """스마트폰 AI가 작성한 3개사(10x10, stake, bet365) 텍스트/표/JSON 파싱"""
    txt = str(raw_text or "").strip()
    if not txt:
        return [], "붙여넣은 스마트폰 AI 배당 내용이 비어 있습니다."

    if txt.startswith("[") or txt.startswith("{") or ("\x60\x60\x60json" in txt.lower()):
        parsed, _ = _parse_json_array_robust(txt)
        if parsed:
            return parsed, None

    if not gemini_api_key:
        return [], "일반 텍스트 파싱을 위해 Secrets에 `GEMINI_API_KEY`가 필요합니다."

    team_hint = ", ".join(sorted(ref_teams)[:150]) if ref_teams else ""
    prompt = f"""
아래는 스마트폰 AI가 오즈포탈·오즈피디아 등에서 정리해 준 축구 승/무/패(1X2) 배당 텍스트야.
오직 3개 업체(`10x10`, `stake`, `bet365`)의 승/무/패 배당만 추출해서 JSON 배열로만 출력해줘.
- 다른 업체(pinnacle, 1xbet, bwin, betway, william hill, unibet, ladbrokes, 배트맨)나 핸디캡·언오버 배당은 무시해.
- 없는 업체는 odds에서 생략해.
- 팀명은 가능하면 아래 기존 시트 표기를 우선 맞춰줘: {team_hint}

출력 형식(설명 없이 JSON 배열만):
[{{"league":"PL","date":"26.12.23","home":"아스널","away":"첼시","odds":{{"10x10":[1.88,3.50,4.00],"stake":[1.90,3.55,3.95],"bet365":[1.85,3.50,4.10]}}}}]

[입력 텍스트]
{txt}
"""
    try:
        items = _call_gemini_rest(gemini_api_key, [{"text": prompt}], max_tokens=16384)
        return items or [], None
    except Exception as e:
        return [], f"스마트폰 AI 텍스트 파싱 오류: {e}"


def _parse_ai3_from_sheet(spreadsheet_id, sheet_name, start_dt=None, end_dt=None, excluded_leagues=None):
    """구글 시트(기본: 18시고정배당)에서 스마트폰 AI 3개사 배당 로드 (한글팀 비면 영문팀 폴백 + 날짜 필터)"""
    df_s = load_sheet_data(sheet_name, spreadsheet_id)
    if df_s is None or df_s.empty:
        return [], f"'{sheet_name}' 시트에 데이터가 없거나 시트가 존재하지 않습니다."

    excluded_set = set(excluded_leagues or [])
    col_lower = {c.lower().replace(" ", ""): c for c in df_s.columns}

    def _get_col(candidates):
        for cand in candidates:
            key = cand.lower().replace(" ", "")
            if key in col_lower:
                return col_lower[key]
        return None

    c_lg = _get_col(["리그명", "리그", "league"])
    c_dt = _get_col(["경기날짜", "날짜", "date"])
    c_hm_kr = _get_col(["홈팀(한글)", "홈팀"])
    c_hm_en = _get_col(["홈팀(영문)", "home"])
    c_aw_kr = _get_col(["원정팀(한글)", "원정팀"])
    c_aw_en = _get_col(["원정팀(영문)", "away"])

    items = []
    for _, r in df_s.iterrows():
        lg_val = str(r.get(c_lg, "")).strip() if c_lg else ""
        if lg_val in excluded_set:
            continue

        dt_str = str(r.get(c_dt, "")).strip() if c_dt else ""
        dt_obj = _parse_date_safe(dt_str)
        if start_dt and end_dt and dt_obj and not (start_dt <= dt_obj <= end_dt):
            continue

        hm = (str(r.get(c_hm_kr, "")).strip() if c_hm_kr else "") or (str(r.get(c_hm_en, "")).strip() if c_hm_en else "")
        aw = (str(r.get(c_aw_kr, "")).strip() if c_aw_kr else "") or (str(r.get(c_aw_en, "")).strip() if c_aw_en else "")
        if not hm or not aw:
            continue

        odds = {}
        for bm in AI_3_BMS:
            ch = _get_col([f"{bm}_홈", f"{bm}홈", f"{bm}_h"])
            cd = _get_col([f"{bm}_무", f"{bm}무", f"{bm}_d"])
            ca = _get_col([f"{bm}_원", f"{bm}원", f"{bm}_a"])
            oh = _safe_odd(r.get(ch, "")) if ch else 0.0
            od = _safe_odd(r.get(cd, "")) if cd else 0.0
            oa = _safe_odd(r.get(ca, "")) if ca else 0.0
            if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                odds[bm] = [oh, od, oa]

        if odds:
            items.append({
                "league": lg_val,
                "date": dt_str,
                "home": hm,
                "away": aw,
                "odds": odds,
            })
    return items, None


def _merge_ai3_items_into_df(
    df_cur, items, season, overseas_bookmakers, existing_teams, exact_map, fb_map, custom_map,
    only_match_existing=True
):
    """파싱된 AI 3개사(10x10, stake, bet365)만 검토표에 병합 (배트맨·7개사·기준선 보존)"""
    df_work = df_cur.copy().reset_index(drop=True) if (df_cur is not None and not df_cur.empty) else pd.DataFrame()
    strict_merge_only = (not df_work.empty) and bool(only_match_existing)
    matched_cnt, added_cnt = 0, 0
    new_rows = []

    for item in items:
        lg = str(item.get("league", "")).strip()
        if lg.upper() == "EPL":
            lg = "PL"
        dt_str = str(item.get("date", "")).strip()
        hm = _resolve_team_name(item.get("home", ""), lg, exact_map, fb_map, custom_map)
        aw = _resolve_team_name(item.get("away", ""), lg, exact_map, fb_map, custom_map)
        if not hm or not aw:
            continue

        odds_map = {}
        raw_odds = item.get("odds") or {}
        for k, vals in raw_odds.items():
            k_low = str(k).strip().lower()
            if k_low in AI_3_BMS and k_low in overseas_bookmakers and isinstance(vals, list) and len(vals) == 3:
                oh, od, oa = _safe_odd(vals[0]), _safe_odd(vals[1]), _safe_odd(vals[2])
                if oh >= 1.01 and od >= 1.01 and oa >= 1.01:
                    odds_map[k_low] = (oh, od, oa)
        if not odds_map:
            continue

        found_idx = _find_match_idx(df_work, hm, aw)
        if found_idx is not None:
            for bm, (oh, od, oa) in odds_map.items():
                df_work.at[found_idx, f"{bm}_홈"] = oh
                df_work.at[found_idx, f"{bm}_무"] = od
                df_work.at[found_idx, f"{bm}_원"] = oa
            matched_cnt += 1
        elif not strict_merge_only:
            row = _make_base_row(
                season, lg or "기타", dt_str, hm, aw,
                overseas_bookmakers, existing_teams, default_save=False
            )
            for bm, (oh, od, oa) in odds_map.items():
                row[f"{bm}_홈"] = oh
                row[f"{bm}_무"] = od
                row[f"{bm}_원"] = oa
            new_rows.append(row)
            added_cnt += 1

    if new_rows:
        df_work = pd.concat([df_work, pd.DataFrame(new_rows)], ignore_index=True)
    return df_work, matched_cnt, added_cnt


def _create_ai3_template_sheet(spreadsheet_id, sheet_name):
    if sheet_name == "18시고정배당":
        return True, "'18시고정배당'은 자동 업데이터가 AJ~AR열(10x10·stake·bet365)을 자동으로 관리합니다."
    client = get_gspread_client()
    if not client:
        return False, "구글 시트 연결 실패"
    try:
        ss = client.open_by_key(spreadsheet_id)
        try:
            ws = ss.worksheet(sheet_name)
        except Exception:
            ws = ss.add_worksheet(title=sheet_name, rows=200, cols=len(AI3_SHEET_HEADERS))
        vals = ws.get_all_values()
        if not vals:
            ws.update("A1:M1", [AI3_SHEET_HEADERS], value_input_option="USER_ENTERED")
        clear_sheet_cache()
        return True, f"'{sheet_name}' 시트 준비 완료! (A1:M1 헤더 생성)"
    except Exception as e:
        return False, f"시트 생성 오류: {e}"


def _save_single_team_mapping(spreadsheet_id, old_name, new_name, league=""):
    client = get_gspread_client()
    if not client:
        return False
    try:
        ss = client.open_by_key(spreadsheet_id)
        ws = ss.worksheet("팀명매핑")
        vals = ws.get_all_values()
        if not vals:
            ws.append_row(["영문팀명", "시트한글팀명", "리그명"], value_input_option="USER_ENTERED")
        ws.append_row([old_name, new_name, league], value_input_option="USER_ENTERED")
        clear_sheet_cache()
        return True
    except Exception:
        return False
# ==================== PART 1 끝 (엔터 1번 후 PART 2 붙여넣기) ====================
# ==================== PART 2 시작 ====================

def render_hybrid_scanner(spreadsheet_id, overseas_bookmakers):
    gemini_api_key = st.secrets.get("GEMINI_API_KEY", "")
    existing_teams = get_existing_sheet_teams(spreadsheet_id)
    exact_map, fb_map = _load_team_map_dict(spreadsheet_id)

    if "hybrid_scan_df" not in st.session_state:
        st.session_state.hybrid_scan_df = pd.DataFrame()
    if "hybrid_custom_map" not in st.session_state:
        st.session_state.hybrid_custom_map = {}
    if "hybrid_unmapped_games" not in st.session_state:
        st.session_state.hybrid_unmapped_games = []

    st.info(
        "💡 **하이브리드 입력 (크레딧 0 소모):** 먼저 배트맨 스샷을 올리면 해당 경기의 **배트맨 배당·핸디/언오버 기준선은 그대로 보존**한 채 "
        "일치하는 경기의 18시 7개사 + AI 3개사 배당만 옆 칸에 병합합니다. 미매핑 영문팀은 위에서 직접 연결하면 즉시 자동 적용됩니다."
    )

    render_gemini_model_tester(key_prefix="hybrid_scan")

    # 1) 조회 조건 + 병합/제외 옵션 + 3개 메인 불러오기 버튼
    with st.container(border=True):
        st.markdown("##### 1️⃣ 배당 불러오기 기준 & 3종 원클릭 버튼")
        today_kst = datetime.now(timezone.utc).astimezone(KST).date()
        c_cfg1, c_cfg2, c_cfg3, c_cfg4 = st.columns([1.4, 1.0, 1.0, 0.8])
        src_sheet = c_cfg1.selectbox(
            "7개사 불러올 시트",
            ["18시고정배당", "피나클자동"],
            index=0,
            key="hyb_src_sheet",
        )
        start_dt = c_cfg2.date_input("시작 날짜", value=today_kst, key="hyb_start_dt")
        end_dt = c_cfg3.date_input("종료 날짜", value=today_kst + timedelta(days=3), key="hyb_end_dt")
        hyb_season = c_cfg4.text_input("시즌", value="26-27", key="hyb_season")

        c_opt1, c_opt2 = st.columns([1.4, 1.6])
        only_match_existing = c_opt1.checkbox(
            "🎯 검토표에 배트맨 경기가 있으면 일치 경기만 배당 채우기 (불필요한 경기 추가 안 함)",
            value=True,
            key="hyb_only_match_existing",
        )
        excluded_lgs = c_opt2.multiselect(
            "📦 불러오기 제외 리그 (수집전용)",
            options=sorted(set(DEFAULT_EXCLUDED_LEAGUES + ["PL", "챔피언십", "라리가", "분데스리가", "세리에A", "에레디비시", "UCL", "UEL", "UECL"])),
            default=DEFAULT_EXCLUDED_LEAGUES,
            key="hyb_excluded_leagues",
        )

        b1, b2, b3 = st.columns(3)
        click_all = b1.button("🚀 ① 전체 다 불러오기 (7개사 + AI 3개사)", type="primary", use_container_width=True, key="btn_hyb_all")
        click_7 = b2.button("📊 ② 18시 고정 7개사만 불러오기", use_container_width=True, key="btn_hyb_7")
        click_3 = b3.button("📱 ③ 스마트폰 AI 3개사만 불러오기", use_container_width=True, key="btn_hyb_3")

    # 2) 좌: 배트맨 스샷 AI / 우: 스마트폰 AI 3개사 소스 입력
    c_left, c_right = st.columns(2, gap="large")

    with c_left:
        with st.container(border=True):
            st.markdown("##### 2️⃣ 배트맨 스샷 AI 입력 (승무패 + 핸디/언오버 기준선만)")
            st.caption("배트맨 스샷으로 먼저 경기를 올려두면, 이후 18시 불러오기 시 배트맨 배당·기준선이 절대 초기화되지 않고 해외 배당만 병합됩니다.")

            up_batman = st.file_uploader(
                "배트맨(프로토/와이즈토토) 스크린샷 업로드",
                type=["png", "jpg", "jpeg", "webp"],
                accept_multiple_files=True,
                key="hyb_batman_uploader",
            )
            if st.button("📸 배트맨 스샷 읽어서 검토표에 반영", type="primary", use_container_width=True, key="btn_hyb_batman_ocr"):
                if not gemini_api_key:
                    st.error("Secrets에 `GEMINI_API_KEY`가 등록되어 있지 않습니다.")
                elif not up_batman:
                    st.warning("배트맨 스크린샷을 먼저 올려주세요.")
                else:
                    _apply_pending_editor_edits("hybrid_scan_editor")
                    with st.spinner("Gemini AI가 배트맨 승무패 배당과 핸디/언오버 기준선을 읽고 있습니다..."):
                        try:
                            extracted = _extract_batman_only_from_images(gemini_api_key, up_batman, existing_teams)
                            df_work = st.session_state.hybrid_scan_df.copy().reset_index(drop=True)
                            new_rows = []
                            upd_cnt = 0
                            for item in extracted:
                                lg = str(item.get("league", "")).strip()
                                if lg.upper() == "EPL":
                                    lg = "PL"
                                dt_s = str(item.get("date", "")).strip()
                                hm = _resolve_team_name(item.get("home", ""), lg, exact_map, fb_map, st.session_state.hybrid_custom_map)
                                aw = _resolve_team_name(item.get("away", ""), lg, exact_map, fb_map, st.session_state.hybrid_custom_map)
                                if not hm or not aw:
                                    continue

                                bm_vals = item.get("batman") or (item.get("odds") or {}).get("배트맨") or [0, 0, 0]
                                bh = _safe_odd(bm_vals[0]) if len(bm_vals) > 0 else 0.0
                                bd = _safe_odd(bm_vals[1]) if len(bm_vals) > 1 else 0.0
                                ba = _safe_odd(bm_vals[2]) if len(bm_vals) > 2 else 0.0
                                hc_s = str(item.get("handicap") or "").strip()
                                try:
                                    ou_v = float(item.get("ou")) if item.get("ou") is not None else None
                                except Exception:
                                    ou_v = None

                                found_idx = _find_match_idx(df_work, hm, aw)
                                if found_idx is not None:
                                    df_work.at[found_idx, "저장"] = True
                                    if bh >= 1.01 and bd >= 1.01 and ba >= 1.01:
                                        df_work.at[found_idx, "배트맨_홈"] = bh
                                        df_work.at[found_idx, "배트맨_무"] = bd
                                        df_work.at[found_idx, "배트맨_원"] = ba
                                    if hc_s:
                                        df_work.at[found_idx, "핸디캡기준"] = hc_s
                                    if ou_v:
                                        df_work.at[found_idx, "언오버기준"] = ou_v
                                    upd_cnt += 1
                                else:
                                    row = _make_base_row(
                                        hyb_season, lg or "기타", dt_s, hm, aw,
                                        overseas_bookmakers, existing_teams, default_save=True
                                    )
                                    row["배트맨_홈"], row["배트맨_무"], row["배트맨_원"] = bh, bd, ba
                                    if hc_s:
                                        row["핸디캡기준"] = hc_s
                                    if ou_v:
                                        row["언오버기준"] = ou_v
                                    new_rows.append(row)
                                    upd_cnt += 1

                            if new_rows:
                                df_work = pd.concat([df_work, pd.DataFrame(new_rows)], ignore_index=True)
                            st.session_state.hybrid_scan_df = df_work
                            st.success(f"🎉 배트맨 스샷 반영 완료! ({upd_cnt}경기 인식 — 이제 위 ①/② 버튼으로 해외 배당만 병합하세요)")
                            st.rerun()
                        except Exception as e:
                            st.error(f"배트맨 스샷 분석 오류: {e}")

    with c_right:
        with st.container(border=True):
            st.markdown("##### 3️⃣ 스마트폰 AI 3개사(`10x10`, `stake`, `bet365`) 소스")
            ai3_mode = st.radio(
                "3개사 입력 방식",
                ["📄 구글 시트 탭", "📋 텍스트/표 복붙"],
                horizontal=True,
                key="hyb_ai3_mode",
            )
            if ai3_mode == "📄 구글 시트 탭":
                cs1, cs2 = st.columns([2, 1.3])
                ai3_sheet = cs1.text_input("AI 3개사 시트 탭명", value="18시고정배당", key="hyb_ai3_sheet")
                cs2.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
                if cs2.button("📄 별도 시트 생성", use_container_width=True, key="btn_hyb_create_ai3_sheet"):
                    ok, msg = _create_ai3_template_sheet(spreadsheet_id, ai3_sheet.strip() or "18시고정배당")
                    if ok:
                        st.info(msg)
                    else:
                        st.error(msg)
                st.caption("기본값 **`18시고정배당`** 시트의 AJ~AR열(`10x10`, `stake`, `bet365`)을 위 날짜 범위로 자동 조회합니다.")
            else:
                st.text_area(
                    "스마트폰 AI가 정리해 준 3개사 배당 붙여넣기",
                    height=135,
                    placeholder="예)\n아스널 vs 첼시 | 10x10 1.88/3.50/4.00 | stake 1.90/3.55/3.95 | bet365 1.85/3.50/4.10\n(표, JSON, 일반 텍스트 모두 가능 — 위 ① 또는 ③ 버튼 클릭)",
                    key="hyb_ai3_text",
                )

    # AI 3개사 로드 공용 함수
    def _run_ai3_load(df_in, cur_exact, cur_fb):
        mode = st.session_state.get("hyb_ai3_mode", "📄 구글 시트 탭")
        if mode == "📋 텍스트/표 복붙":
            raw_t = st.session_state.get("hyb_ai3_text", "")
            items, err = _parse_ai3_from_text(raw_t, gemini_api_key, existing_teams)
        else:
            s_nm = str(st.session_state.get("hyb_ai3_sheet", "18시고정배당")).strip() or "18시고정배당"
            items, err = _parse_ai3_from_sheet(
                spreadsheet_id, s_nm, start_dt=start_dt, end_dt=end_dt, excluded_leagues=excluded_lgs
            )
        if err:
            return df_in, 0, 0, err
        df_out, m_cnt, a_cnt = _merge_ai3_items_into_df(
            df_in, items, hyb_season, overseas_bookmakers, existing_teams,
            cur_exact, cur_fb, st.session_state.hybrid_custom_map,
            only_match_existing=only_match_existing,
        )
        return df_out, m_cnt, a_cnt, None

    # 상단 3개 버튼 실제 동작 처리 (검토표 수동 수정값 선동기화)
    if click_7:
        _apply_pending_editor_edits("hybrid_scan_editor")
        with st.spinner(f"'{src_sheet}' 시트에서 7개사 배당 불러오는 중..."):
            df_out, m7, a7, unmapped_g, err7 = _load_fixed7_into_df(
                st.session_state.hybrid_scan_df, spreadsheet_id, src_sheet,
                start_dt, end_dt, hyb_season, overseas_bookmakers,
                existing_teams, exact_map, fb_map, st.session_state.hybrid_custom_map,
                only_match_existing=only_match_existing,
                excluded_leagues=excluded_lgs,
            )
        st.session_state.hybrid_unmapped_games = unmapped_g
        if err7:
            st.warning(err7)
        elif m7 + a7 == 0 and not unmapped_g:
            st.warning("선택한 날짜 범위에 해당하는 7개사 경기가 없습니다.")
        else:
            st.session_state.hybrid_scan_df = df_out
            extra = f" | ⚠️ 미매핑 대기 {len(unmapped_g)}경기" if unmapped_g else ""
            st.success(f"✅ 7개사 불러오기 완료! (기존 경기 매칭 {m7}건 / 신규 추가 {a7}건{extra})")
            st.rerun()

    if click_3:
        _apply_pending_editor_edits("hybrid_scan_editor")
        with st.spinner("스마트폰 AI 3개사(10x10, stake, bet365) 배당 불러오는 중..."):
            df_out, m_cnt, a_cnt, err3 = _run_ai3_load(st.session_state.hybrid_scan_df, exact_map, fb_map)
        if err3:
            st.warning(err3)
        elif m_cnt + a_cnt == 0:
            st.warning("선택한 날짜 범위(또는 검토표 일치 경기)에서 채워진 3개사 배당이 아직 없습니다.")
        else:
            st.session_state.hybrid_scan_df = df_out
            st.success(f"✅ 스마트폰 AI 3개사 반영 완료! (기존 경기 매칭 {m_cnt}건 / 신규 추가 {a_cnt}건)")
            st.rerun()

    if click_all:
        _apply_pending_editor_edits("hybrid_scan_editor")
        msgs = []
        df_tmp = st.session_state.hybrid_scan_df.copy()
        with st.spinner("18시 7개사 + 스마트폰 AI 3개사 전체 불러오는 중..."):
            df_tmp, m7, a7, unmapped_g, err7 = _load_fixed7_into_df(
                df_tmp, spreadsheet_id, src_sheet,
                start_dt, end_dt, hyb_season, overseas_bookmakers,
                existing_teams, exact_map, fb_map, st.session_state.hybrid_custom_map,
                only_match_existing=only_match_existing,
                excluded_leagues=excluded_lgs,
            )
            st.session_state.hybrid_unmapped_games = unmapped_g
            if m7 + a7 > 0:
                msgs.append(f"7개사 매칭 {m7}건/신규 {a7}건")
            elif err7:
                msgs.append(f"7개사 안내({err7})")
            if unmapped_g:
                msgs.append(f"⚠️ 미매핑 대기 {len(unmapped_g)}경기")

            has_ai3_input = (
                (st.session_state.get("hyb_ai3_mode") == "📋 텍스트/표 복붙" and str(st.session_state.get("hyb_ai3_text", "")).strip())
                or st.session_state.get("hyb_ai3_mode", "📄 구글 시트 탭") == "📄 구글 시트 탭"
            )
            if has_ai3_input:
                df_tmp, m_cnt, a_cnt, err3 = _run_ai3_load(df_tmp, exact_map, fb_map)
                if m_cnt + a_cnt > 0:
                    msgs.append(f"AI 3개사 매칭 {m_cnt}건/신규 {a_cnt}건")
                elif err3:
                    msgs.append(f"AI 3개사({err3})")
                else:
                    msgs.append("AI 3개사 미입력(0건)")

        st.session_state.hybrid_scan_df = df_tmp
        if df_tmp.empty and not unmapped_g:
            st.warning("불러온 경기가 없습니다. " + " / ".join(msgs))
        else:
            st.success("✅ 전체 불러오기 완료: " + " | ".join(msgs))
            st.rerun()

    # 3) 미매핑 영문팀 때문에 적용 안 된 18시 경기 안내 + 사용자 직접 팀명매핑 후 즉시 자동 적용
    unmapped_games = st.session_state.get("hybrid_unmapped_games") or []
    if unmapped_games:
        with st.expander(
            f"⚠️ 팀명 미매핑으로 아직 적용되지 않은 18시 경기 ({len(unmapped_games)}경기) — 직접 연결 시 즉시 자동 적용",
            expanded=True,
        ):
            st.caption(
                "아래 영문팀을 내 구글 시트 한글팀명에 맞게 연결해 저장하면 `팀명매핑`과 `18시고정배당`에 저장되고, "
                "해당 경기의 18시 배당이 아래 검토표에 즉시 자동 반영됩니다."
            )
            preview_unm = [
                {
                    "리그": g["league"],
                    "날짜": g["date"],
                    "홈팀(영문)": g["en_h"] or g["kr_h"],
                    "원정팀(영문)": g["en_a"] or g["kr_a"],
                    "현재 인식": f"{g['kr_h']} vs {g['kr_a']}",
                }
                for g in unmapped_games
            ]
            st.dataframe(pd.DataFrame(preview_unm), use_container_width=True, hide_index=True)

            unmapped_team_pairs = {}
            for g in unmapped_games:
                if (not g["h_mapped"]) and g["en_h"]:
                    unmapped_team_pairs[(g["en_h"], g["league"])] = True
                if (not g["a_mapped"]) and g["en_a"]:
                    unmapped_team_pairs[(g["en_a"], g["league"])] = True

            sorted_unm_teams = sorted(unmapped_team_pairs.keys(), key=lambda x: (x[1], x[0]))
            sorted_existing = sorted(existing_teams)
            mapping_inputs = []

            for idx_u, (en_nm, lg_nm) in enumerate(sorted_unm_teams):
                cu1, cu2, cu3 = st.columns([2.0, 2.4, 2.0])
                cu1.markdown(f"**[{lg_nm}]** `{en_nm}`")
                sel_kr = cu2.selectbox(
                    "시트 기존 팀명 선택",
                    options=["(선택 안 함)"] + sorted_existing,
                    index=0,
                    key=f"hyb_unm_sel_{idx_u}_{en_nm}_{lg_nm}",
                    label_visibility="collapsed",
                )
                txt_kr = cu3.text_input(
                    "직접 입력",
                    value="",
                    placeholder="목록에 없으면 직접 입력",
                    key=f"hyb_unm_txt_{idx_u}_{en_nm}_{lg_nm}",
                    label_visibility="collapsed",
                )
                final_kr = txt_kr.strip() or ("" if sel_kr == "(선택 안 함)" else sel_kr)
                if final_kr:
                    mapping_inputs.append({"en": en_nm, "kr": final_kr, "lg": lg_nm})

            if st.button(
                "💾 팀명매핑 저장 & 미적용 경기 배당 검토표에 즉시 자동 적용",
                type="primary",
                use_container_width=True,
                key="btn_hyb_save_unmapped_and_apply",
            ):
                if not mapping_inputs:
                    st.warning("연결할 한글 팀명을 1개 이상 선택하거나 입력해 주세요.")
                else:
                    _apply_pending_editor_edits("hybrid_scan_editor")
                    with st.spinner("팀명매핑 저장 및 검토표 배당 자동 적용 중..."):
                        ok_m, msg_m = _save_team_mappings_and_sync_18(spreadsheet_id, mapping_inputs)
                        if not ok_m:
                            st.error(msg_m)
                        else:
                            new_exact, new_fb = _load_team_map_dict(spreadsheet_id)
                            df_re, m7_r, a7_r, unm_r, _ = _load_fixed7_into_df(
                                st.session_state.hybrid_scan_df, spreadsheet_id, src_sheet,
                                start_dt, end_dt, hyb_season, overseas_bookmakers,
                                existing_teams, new_exact, new_fb, st.session_state.hybrid_custom_map,
                                only_match_existing=only_match_existing,
                                excluded_leagues=excluded_lgs,
                            )
                            if st.session_state.get("hyb_ai3_mode", "📄 구글 시트 탭") == "📄 구글 시트 탭":
                                df_re, _, _, _ = _run_ai3_load(df_re, new_exact, new_fb)

                            if not df_re.empty:
                                df_re["팀명체크"] = [
                                    check_team_status(r["홈팀"], r["원정팀"], existing_teams)
                                    for _, r in df_re.iterrows()
                                ]
                            st.session_state.hybrid_scan_df = df_re
                            st.session_state.hybrid_unmapped_games = unm_r
                            st.success(f"🎉 {msg_m} ➔ 검토표 자동 적용 완료! (매칭 {m7_r}건 / 신규 {a7_r}건)")
                            st.rerun()

    # 4) 팀명 수정 + 빠른 체크 버튼 + 최종 검토표 + 라운드스캔 저장
    if not st.session_state.hybrid_scan_df.empty:
        st.markdown("##### 4️⃣ 최종 검토표 (팀명·배당·기준선 직접 수정 후 체크한 경기만 저장)")
        st.caption("셀을 더블클릭해 팀명·배당·핸디캡/언오버 기준선을 바로 수정할 수 있습니다. 단독 불러오기 시 기본값은 체크 해제(⬜)입니다.")

        qc1, qc2, qc3, qc4 = st.columns(4)
        if qc1.button("✅ 전체 선택", use_container_width=True, key="btn_hyb_chk_all"):
            _apply_pending_editor_edits("hybrid_scan_editor")
            df_c = st.session_state.hybrid_scan_df.copy()
            df_c["저장"] = True
            st.session_state.hybrid_scan_df = df_c
            st.rerun()
        if qc2.button("⬜ 전체 해제", use_container_width=True, key="btn_hyb_chk_none"):
            _apply_pending_editor_edits("hybrid_scan_editor")
            df_c = st.session_state.hybrid_scan_df.copy()
            df_c["저장"] = False
            st.session_state.hybrid_scan_df = df_c
            st.rerun()
        if qc3.button("🎯 배트맨 있는 경기만 선택", use_container_width=True, key="btn_hyb_chk_bm"):
            _apply_pending_editor_edits("hybrid_scan_editor")
            df_c = st.session_state.hybrid_scan_df.copy()
            df_c["저장"] = (
                pd.to_numeric(df_c["배트맨_홈"], errors="coerce").fillna(0.0) >= 1.01
            )
            st.session_state.hybrid_scan_df = df_c
            st.rerun()
        if qc4.button("🧹 미체크 경기 목록 제거", use_container_width=True, key="btn_hyb_drop_unck"):
            _apply_pending_editor_edits("hybrid_scan_editor")
            df_c = st.session_state.hybrid_scan_df.copy()
            st.session_state.hybrid_scan_df = df_c[df_c["저장"] == True].reset_index(drop=True)
            st.rerun()

        with st.expander("✏️ 팀명 일괄 수정 & `팀명매핑` 영구 저장", expanded=False):
            cur_teams = sorted(
                set(st.session_state.hybrid_scan_df["홈팀"].astype(str).str.strip())
                | set(st.session_state.hybrid_scan_df["원정팀"].astype(str).str.strip())
            )
            ct1, ct2, ct3, ct4 = st.columns([1.4, 1.6, 1.0, 1.0])
            old_tm = ct1.selectbox("바꿀 팀명", cur_teams, key="hyb_fix_old_tm")
            new_tm_sel = ct2.selectbox(
                "내 시트 기존 팀명 (또는 직접 입력)",
                options=sorted(existing_teams),
                index=None,
                placeholder="팀명 검색 또는 직접 입력",
                accept_new_options=True,
                key="hyb_fix_new_tm",
            )
            save_perm = ct3.checkbox("팀명매핑 영구저장", value=True, key="hyb_fix_perm")
            if ct4.button("🔄 일괄 변경", use_container_width=True, key="btn_hyb_rename"):
                if new_tm_sel and str(new_tm_sel).strip():
                    _apply_pending_editor_edits("hybrid_scan_editor")
                    new_nm = str(new_tm_sel).strip()
                    df_fix = st.session_state.hybrid_scan_df.copy()
                    df_fix["홈팀"] = df_fix["홈팀"].replace(old_tm, new_nm)
                    df_fix["원정팀"] = df_fix["원정팀"].replace(old_tm, new_nm)
                    df_fix["팀명체크"] = [
                        check_team_status(r["홈팀"], r["원정팀"], existing_teams)
                        for _, r in df_fix.iterrows()
                    ]
                    st.session_state.hybrid_scan_df = df_fix
                    st.session_state.hybrid_custom_map[old_tm] = new_nm
                    if save_perm:
                        _save_single_team_mapping(spreadsheet_id, old_tm, new_nm)
                    st.success(f"✅ `{old_tm}` ➔ `{new_nm}` 변경 완료!")
                    st.rerun()

        edited_df = st.data_editor(
            st.session_state.hybrid_scan_df,
            use_container_width=True,
            num_rows="dynamic",
            key="hybrid_scan_editor",
        )

        cs1, cs2 = st.columns([3, 1])
        with cs1:
            if st.button("💾 체크한 경기만 '라운드스캔' 시트에 일괄 저장", type="primary", use_container_width=True, key="btn_hyb_save_scan"):
                df_checked = edited_df[edited_df["저장"] == True]
                if df_checked.empty:
                    st.warning("저장할 경기를 1개 이상 체크해 주세요.")
                else:
                    with st.spinner(f"체크한 {len(df_checked)}경기를 '라운드스캔' 시트에 저장 중..."):
                        upd, app, err = save_df_to_scan_sheet(spreadsheet_id, df_checked, overseas_bookmakers)
                    if err:
                        st.error(err)
                    else:
                        st.success(f"🎉 저장 완료! (신규 {app}경기 / 기존 덮어쓰기 {upd}경기)")
                        time.sleep(0.5)
                        st.rerun()
        with cs2:
            if st.button("🗑️ 검토표 비우기", use_container_width=True, key="btn_hyb_clear"):
                st.session_state.hybrid_scan_df = pd.DataFrame()
                st.session_state.hybrid_unmapped_games = []
                st.rerun()
# ==================== PART 2 끝 ====================
