import streamlit as st
import pandas as pd
from datetime import datetime
from database import get_gspread_client, load_sheet_data, clear_sheet_cache

AUTO_7_BOOKMAKERS = [
    "pinnacle", "1xbet", "william hill", "betway", "bwin", "unibet", "ladbrokes"
]
AI_3_BOOKMAKERS = ["10x10", "stake", "bet365"]
FIXED18_BOOKMAKERS = AUTO_7_BOOKMAKERS + AI_3_BOOKMAKERS

ODD_BUCKETS = [
    (1.30, "1.01 ~ 1.30"),
    (1.50, "1.31 ~ 1.50"),
    (1.70, "1.51 ~ 1.70"),
    (2.00, "1.71 ~ 2.00"),
    (2.50, "2.01 ~ 2.50"),
    (3.20, "2.51 ~ 3.20"),
    (4.50, "3.21 ~ 4.50"),
    (9999.0, "4.51 이상"),
]


def _safe_float(val):
    try:
        s = str(val).strip().replace(",", "")
        if not s:
            return None
        v = float(s)
        return v if v > 1.0 else None
    except Exception:
        return None


def _safe_goal(val):
    try:
        s = str(val).strip()
        if s == "":
            return None
        return int(float(s))
    except Exception:
        return None


def _parse_date(val):
    s = str(val).strip()
    if not s:
        return None
    for fmt in ("%y.%m.%d", "%Y.%m.%d", "%Y-%m-%d", "%y-%m-%d", "%Y/%m/%d", "%y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except Exception:
            continue
    return None


def _get_bucket_label(odd):
    for upper, label in ODD_BUCKETS:
        if odd <= upper:
            return label
    return "4.51 이상"


def _build_team_map(df_map):
    exact_map, fallback_map = {}, {}
    if df_map is None or df_map.empty:
        return exact_map, fallback_map
    for _, r in df_map.iterrows():
        en = str(r.get("영문팀명", "")).strip().lower()
        kr = str(r.get("시트한글팀명", "")).strip()
        lg = str(r.get("리그명", "")).strip()
        if en and kr:
            if lg:
                exact_map[(en, lg)] = kr
            if en not in fallback_map:
                fallback_map[en] = kr
    return exact_map, fallback_map


def _build_results_index(df_stats):
    """경기내용 시트를 (홈팀, 원정팀) 기준 결과 목록으로 색인"""
    idx_by_pair = {}
    kr_teams_by_league = {}
    all_kr_teams = set()

    if df_stats is None or df_stats.empty:
        return idx_by_pair, kr_teams_by_league, []

    for _, r in df_stats.iterrows():
        lg = str(r.get("리그명", "")).strip()
        hm = str(r.get("홈팀", "")).strip()
        aw = str(r.get("원정팀", "")).strip()
        if not hm or not aw:
            continue

        all_kr_teams.add(hm)
        all_kr_teams.add(aw)
        if lg:
            kr_teams_by_league.setdefault(lg, set()).update([hm, aw])

        h1 = _safe_goal(r.get("전반득점_홈", ""))
        h2 = _safe_goal(r.get("후반득점_홈", ""))
        a1 = _safe_goal(r.get("전반득점_원", ""))
        a2 = _safe_goal(r.get("후반득점_원", ""))
        if None in (h1, h2, a1, a2):
            continue

        hs, as_ = h1 + h2, a1 + a2
        res_code = "홈승" if hs > as_ else ("무승부" if hs == as_ else "원정승")
        dt = _parse_date(r.get("날짜", r.get("경기날짜", "")))

        idx_by_pair.setdefault((hm, aw), []).append({
            "league": lg,
            "date": dt,
            "home_score": hs,
            "away_score": as_,
            "score_str": f"{hs}:{as_}",
            "result": res_code,
        })

    return idx_by_pair, kr_teams_by_league, sorted(all_kr_teams)


def _match_result(league, dt_fixed, kr_h, kr_a, idx_by_pair):
    """리그+날짜(±1일 자정 오차 허용) 기준으로 경기내용 결과 매칭"""
    if not kr_h or not kr_a:
        return None
    candidates = idx_by_pair.get((kr_h, kr_a), [])
    if not candidates:
        return None

    for c in candidates:
        if c["league"] == league and dt_fixed and c["date"] == dt_fixed:
            return c
    for c in candidates:
        if c["league"] == league and dt_fixed and c["date"] and abs((c["date"] - dt_fixed).days) <= 1:
            return c
    for c in candidates:
        if dt_fixed and c["date"] and abs((c["date"] - dt_fixed).days) <= 1:
            return c
    return None


def _save_team_mappings_and_sync(spreadsheet_id, new_mappings):
    """팀명매핑 시트에 신규 저장 + 18시고정배당 시트 빈 한글팀명 즉시 동기화"""
    client = get_gspread_client()
    if not client:
        return False, "구글 시트 연동 실패: Secrets 설정을 확인하세요."

    try:
        ss = client.open_by_key(spreadsheet_id)
        ws_map = ss.worksheet("팀명매핑")
        existing_vals = ws_map.get_all_values()
        if not existing_vals:
            ws_map.append_row(["영문팀명", "시트한글팀명", "리그명"], value_input_option="USER_ENTERED")
            existing_vals = [["영문팀명", "시트한글팀명", "리그명"]]

        existing_keys = set()
        for r in existing_vals[1:]:
            if len(r) >= 2 and r[0].strip():
                existing_keys.add((r[0].strip().lower(), r[2].strip() if len(r) >= 3 else ""))

        added = 0
        lookup_exact, lookup_fb = {}, {}
        for item in new_mappings:
            en, kr, lg = item["en"].strip(), item["kr"].strip(), item["lg"].strip()
            if not en or not kr:
                continue
            lookup_exact[(en.lower(), lg)] = kr
            lookup_fb[en.lower()] = kr
            if (en.lower(), lg) not in existing_keys:
                ws_map.append_row([en, kr, lg], value_input_option="USER_ENTERED")
                existing_keys.add((en.lower(), lg))
                added += 1

        ws_fixed = ss.worksheet("18시고정배당")
        f_vals = ws_fixed.get_all_values()
        batch_reqs = []
        synced_rows = 0
        for row_num, r in enumerate(f_vals[1:], start=2):
            if len(r) < 7:
                continue
            lg = r[1].strip()
            en_h = r[5].strip()
            en_a = r[6].strip()
            cur_kh = r[7].strip() if len(r) > 7 else ""
            cur_ka = r[8].strip() if len(r) > 8 else ""

            new_kh = cur_kh or lookup_exact.get((en_h.lower(), lg)) or lookup_fb.get(en_h.lower(), "")
            new_ka = cur_ka or lookup_exact.get((en_a.lower(), lg)) or lookup_fb.get(en_a.lower(), "")
            if new_kh != cur_kh or new_ka != cur_ka:
                batch_reqs.append({"range": f"H{row_num}:I{row_num}", "values": [[new_kh, new_ka]]})
                synced_rows += 1

        if batch_reqs:
            ws_fixed.batch_update(batch_reqs, value_input_option="USER_ENTERED")

        clear_sheet_cache()
        return True, f"팀명매핑 +{added}건 저장, 18시고정배당 {synced_rows}경기 한글팀명 즉시 반영 완료!"
    except Exception as e:
        return False, f"저장 중 오류: {e}"


def _calc_fav_info(oh, od, oa):
    """승/무/패 배당에서 정배(최저배당), 중배, 역배와 마진제거 기대승률 반환"""
    if None in (oh, od, oa):
        return None
    triples = [("홈승", oh), ("무승부", od), ("원정승", oa)]
    sorted_t = sorted(triples, key=lambda x: x[1])
    inv_sum = (1.0 / oh) + (1.0 / od) + (1.0 / oa)
    fav_side, fav_odd = sorted_t[0]
    mid_side, mid_odd = sorted_t[1]
    dog_side, dog_odd = sorted_t[2]
    fav_fair_prob = ((1.0 / fav_odd) / inv_sum) * 100.0
    return {
        "fav_side": fav_side, "fav_odd": fav_odd, "fav_fair_prob": fav_fair_prob,
        "mid_side": mid_side, "mid_odd": mid_odd,
        "dog_side": dog_side, "dog_odd": dog_odd,
        "inv_sum": inv_sum,
    }


def render_tab10(spreadsheet_id):
    st.subheader("🎯 18시 고정 배당 적중률 판독기 (해외 10개사 · 배당구간 · 마감흐름 검증)")
    st.caption(
        "매일 18:00 자동 수집되는 7개사와 스마트폰 AI가 채운 3개사(`10x10`, `stake`, `bet365`)를 "
        "`경기내용` 최종 스코어와 연동해 업체별·배당구간별·리그별 적중률과 마감 배당 흐름을 검증합니다."
    )

    df_fixed = load_sheet_data("18시고정배당", spreadsheet_id)
    df_stats = load_sheet_data("경기내용", spreadsheet_id)
    df_map = load_sheet_data("팀명매핑", spreadsheet_id)

    if df_fixed is None or df_fixed.empty or "event_id" not in df_fixed.columns:
        st.info(
            "📭 아직 `18시고정배당` 시트에 누적된 경기가 없습니다.\n\n"
            "매일 한국시간 **오후 6시(18:00)**에 향후 24시간 경기가 자동으로 수집되며, "
            "경기가 쌓이고 `경기내용` 시트에 결과가 입력되면 이곳에서 10개사 적중률 통계가 자동으로 계산됩니다."
        )
        return

    exact_map, fallback_map = _build_team_map(df_map)
    idx_by_pair, kr_teams_by_league, all_kr_teams = _build_results_index(df_stats)

    # 1) 18시고정배당 레코드 정제 + 팀명매핑/경기내용 결과 매칭
    records = []
    unmapped_teams = {}

    for _, row in df_fixed.iterrows():
        ev_id = str(row.get("event_id", "")).strip()
        if not ev_id:
            continue
        lg = str(row.get("리그명", "")).strip()
        dt_str = str(row.get("경기날짜", "")).strip()
        dt_obj = _parse_date(dt_str)
        ko_str = str(row.get("시작시간(KST)", "")).strip()
        en_h = str(row.get("홈팀(영문)", "")).strip()
        en_a = str(row.get("원정팀(영문)", "")).strip()

        kr_h = str(row.get("홈팀(한글)", "")).strip()
        kr_a = str(row.get("원정팀(한글)", "")).strip()
        if not kr_h and en_h:
            kr_h = exact_map.get((en_h.lower(), lg)) or fallback_map.get(en_h.lower(), "")
        if not kr_a and en_a:
            kr_a = exact_map.get((en_a.lower(), lg)) or fallback_map.get(en_a.lower(), "")

        if en_h and not kr_h:
            unmapped_teams[(en_h, lg)] = unmapped_teams.get((en_h, lg), 0) + 1
        if en_a and not kr_a:
            unmapped_teams[(en_a, lg)] = unmapped_teams.get((en_a, lg), 0) + 1

        matched = _match_result(lg, dt_obj, kr_h, kr_a, idx_by_pair)
        if not kr_h or not kr_a:
            m_status = "팀명미매핑"
        elif matched:
            m_status = "결과매칭"
        else:
            m_status = "결과대기"

        bm_odds = {}
        for bm in FIXED18_BOOKMAKERS:
            oh = _safe_float(row.get(f"{bm}_홈", ""))
            od = _safe_float(row.get(f"{bm}_무", ""))
            oa = _safe_float(row.get(f"{bm}_원", ""))
            bm_odds[bm] = (oh, od, oa)

        pin_close = (
            _safe_float(row.get("피나클마감_홈", "")),
            _safe_float(row.get("피나클마감_무", "")),
            _safe_float(row.get("피나클마감_원", "")),
        )

        records.append({
            "event_id": ev_id,
            "league": lg,
            "date_str": dt_str,
            "kickoff": ko_str,
            "en_h": en_h, "en_a": en_a,
            "kr_h": kr_h, "kr_a": kr_a,
            "status": m_status,
            "score_str": matched["score_str"] if matched else "-",
            "result": matched["result"] if matched else None,
            "bm_odds": bm_odds,
            "pin_close": pin_close,
            "collected_18": str(row.get("18시수집시각(KST)", "")).strip(),
            "collected_close": str(row.get("마감수집시각(KST)", "")).strip(),
        })

    total_cnt = len(records)
    matched_recs = [r for r in records if r["status"] == "결과매칭"]
    matched_cnt = len(matched_recs)
    unmapped_cnt = len(unmapped_teams)

    # 상단 요약 KPI
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("18시 누적 경기", f"{total_cnt}경기")
    k2.metric("결과 매칭 완료", f"{matched_cnt}경기")
    k3.metric("미매핑 영문팀", f"{unmapped_cnt}팀")

    pin_fav_hits, pin_fav_tot = 0, 0
    for r in matched_recs:
        fi = _calc_fav_info(*r["bm_odds"]["pinnacle"])
        if fi:
            pin_fav_tot += 1
            if r["result"] == fi["fav_side"]:
                pin_fav_hits += 1
    pin_fav_rate = f"{(pin_fav_hits / pin_fav_tot * 100):.1f}%" if pin_fav_tot > 0 else "-"
    k4.metric("피나클 18시 정배 적중률", pin_fav_rate, f"{pin_fav_hits}/{pin_fav_tot}" if pin_fav_tot else None)

    # 2) 미매핑 영문팀 원클릭 정리
    with st.expander(f"🔗 미매핑 영문팀 원클릭 한글 연결 ({unmapped_cnt}팀 대기)", expanded=(unmapped_cnt > 0)):
        if unmapped_cnt == 0:
            st.success("✅ 현재 `18시고정배당`에 등록된 모든 팀의 한글 매핑이 완료되었습니다.")
        else:
            st.caption("기존 `경기내용` 시트의 한글팀명을 고르거나 직접 입력한 뒤 저장하면 `팀명매핑`과 `18시고정배당`에 즉시 반영됩니다.")
            sorted_unmapped = sorted(unmapped_teams.keys(), key=lambda x: (x[1], x[0]))
            mapping_inputs = []
            for idx_u, (en_nm, lg_nm) in enumerate(sorted_unmapped):
                lg_teams = sorted(kr_teams_by_league.get(lg_nm, set()))
                other_teams = [t for t in all_kr_teams if t not in lg_teams]
                options = ["(선택 안 함)"] + lg_teams + (["--- 타 리그 팀 ---"] + other_teams if other_teams else [])

                c_u1, c_u2, c_u3 = st.columns([2.2, 2.5, 2.0])
                c_u1.markdown(f"**[{lg_nm}]** `{en_nm}`")
                sel_kr = c_u2.selectbox(
                    "시트 기존 팀명 선택", options, index=0,
                    key=f"t10_sel_{idx_u}_{en_nm}_{lg_nm}", label_visibility="collapsed"
                )
                manual_kr = c_u3.text_input(
                    "직접 입력", value="", placeholder="목록에 없으면 직접 입력",
                    key=f"t10_txt_{idx_u}_{en_nm}_{lg_nm}", label_visibility="collapsed"
                )
                final_kr = manual_kr.strip() or ("" if sel_kr in ("(선택 안 함)", "--- 타 리그 팀 ---") else sel_kr)
                if final_kr:
                    mapping_inputs.append({"en": en_nm, "kr": final_kr, "lg": lg_nm})

            if st.button("💾 선택한 팀명매핑 저장 & 18시고정배당 즉시 반영", type="primary", use_container_width=True, key="btn_t10_save_map"):
                if not mapping_inputs:
                    st.warning("⚠️ 연결할 한글 팀명을 1개 이상 선택하거나 입력해 주세요.")
                else:
                    ok, msg = _save_team_mappings_and_sync(spreadsheet_id, mapping_inputs)
                    if ok:
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

    st.markdown("---")

    # 3) 분석 필터
    leagues_avail = ["전체"] + sorted({r["league"] for r in records if r["league"]})
    fc1, fc2 = st.columns(2)
    sel_league = fc1.selectbox("분석 대상 리그", leagues_avail, index=0, key="t10_filter_league")
    sel_bm = fc2.selectbox("상세 분석 기준 업체 (자동 7개사 + AI 3개사)", FIXED18_BOOKMAKERS, index=0, key="t10_filter_bm")

    filtered_recs = [r for r in records if sel_league == "전체" or r["league"] == sel_league]
    filtered_matched = [r for r in filtered_recs if r["status"] == "결과매칭"]

    if not filtered_matched:
        st.info(
            "💡 선택한 조건에서 `경기내용` 시트와 매칭된 종료 경기가 아직 없습니다. "
            "경기가 끝나고 `경기내용` 시트에 최종 스코어를 입력하면 아래 4가지 적중률 통계가 자동으로 채워집니다."
        )
    else:
        # [통계 1] 10개 업체별 18시 정배 적중률 & ROI 비교
        st.markdown("### 1️⃣ 해외 10개사별 18시 정배 적중률 & 수익률(ROI) 비교")
        bm_rows = []
        for bm in FIXED18_BOOKMAKERS:
            n_tot, fav_hit, mid_hit, dog_hit = 0, 0, 0, 0
            fav_ret, fav_prob_sum = 0.0, 0.0
            for r in filtered_matched:
                fi = _calc_fav_info(*r["bm_odds"][bm])
                if not fi:
                    continue
                n_tot += 1
                fav_prob_sum += fi["fav_fair_prob"]
                if r["result"] == fi["fav_side"]:
                    fav_hit += 1
                    fav_ret += fi["fav_odd"]
                elif r["result"] == fi["mid_side"]:
                    mid_hit += 1
                else:
                    dog_hit += 1
            if n_tot > 0:
                actual_fav_pct = (fav_hit / n_tot) * 100.0
                exp_fav_pct = fav_prob_sum / n_tot
                roi_pct = ((fav_ret - n_tot) / n_tot) * 100.0
                bm_rows.append({
                    "구분": "자동(7)" if bm in AUTO_7_BOOKMAKERS else "AI(3)",
                    "배당 업체": bm,
                    "표본(경기)": n_tot,
                    "정배 적중": f"{fav_hit}승 ({actual_fav_pct:.1f}%)",
                    "기대승률(마진제거)": f"{exp_fav_pct:.1f}%",
                    "기대 대비 차이": f"{actual_fav_pct - exp_fav_pct:+.1f}%p",
                    "정배 ROI": f"{roi_pct:+.1f}%",
                    "중배 비율": f"{(mid_hit / n_tot * 100):.1f}%",
                    "역배 비율": f"{(dog_hit / n_tot * 100):.1f}%",
                })
        if bm_rows:
            st.dataframe(pd.DataFrame(bm_rows), use_container_width=True, hide_index=True)

        st.markdown("---")

        # [통계 2] 선택 업체 배당 구간별 적중률 & ROI
        st.markdown(f"### 2️⃣ [{sel_bm}] 18시 배당 구간별 실제 승률 & ROI")
        bucket_mode = st.radio(
            "집계 기준",
            ["승/무/패 전체 선택지 기준 (표본 3배·구간 정밀 검증)", "18시 정배(최저배당)만 기준"],
            horizontal=True,
            key="t10_bucket_mode"
        )
        bucket_stats = {lbl: {"n": 0, "hit": 0, "ret": 0.0, "prob_sum": 0.0} for _, lbl in ODD_BUCKETS}
        side_stats = {s: {"n": 0, "hit": 0, "ret": 0.0} for s in ("홈승", "무승부", "원정승")}

        for r in filtered_matched:
            oh, od, oa = r["bm_odds"][sel_bm]
            fi = _calc_fav_info(oh, od, oa)
            if not fi:
                continue

            for s_name, s_odd in (("홈승", oh), ("무승부", od), ("원정승", oa)):
                side_stats[s_name]["n"] += 1
                if r["result"] == s_name:
                    side_stats[s_name]["hit"] += 1
                    side_stats[s_name]["ret"] += s_odd

            if bucket_mode.startswith("승/무/패"):
                items = [("홈승", oh), ("무승부", od), ("원정승", oa)]
            else:
                items = [(fi["fav_side"], fi["fav_odd"])]

            for s_name, s_odd in items:
                lbl = _get_bucket_label(s_odd)
                bucket_stats[lbl]["n"] += 1
                bucket_stats[lbl]["prob_sum"] += ((1.0 / s_odd) / fi["inv_sum"]) * 100.0
                if r["result"] == s_name:
                    bucket_stats[lbl]["hit"] += 1
                    bucket_stats[lbl]["ret"] += s_odd

        b_rows = []
        for _, lbl in ODD_BUCKETS:
            st_b = bucket_stats[lbl]
            if st_b["n"] == 0:
                continue
            act_p = (st_b["hit"] / st_b["n"]) * 100.0
            exp_p = st_b["prob_sum"] / st_b["n"]
            roi_p = ((st_b["ret"] - st_b["n"]) / st_b["n"]) * 100.0
            b_rows.append({
                "18시 배당 구간": lbl,
                "표본(건)": st_b["n"],
                "적중(건)": st_b["hit"],
                "실제 적중률": f"{act_p:.1f}%",
                "기대승률(마진제거)": f"{exp_p:.1f}%",
                "기대 대비": f"{act_p - exp_p:+.1f}%p",
                "균등베팅 ROI": f"{roi_p:+.1f}%",
            })
        if b_rows:
            st.dataframe(pd.DataFrame(b_rows), use_container_width=True, hide_index=True)
        else:
            st.caption(f"[{sel_bm}] 배당이 기록된 종료 경기가 아직 없습니다.")

        s_rows = []
        for s_name in ("홈승", "무승부", "원정승"):
            ss_i = side_stats[s_name]
            if ss_i["n"] > 0:
                s_rows.append({
                    "결과 구분": s_name,
                    "경기 수": ss_i["n"],
                    "적중 수": ss_i["hit"],
                    "실제 비율": f"{(ss_i['hit'] / ss_i['n'] * 100):.1f}%",
                    "균등베팅 ROI": f"{((ss_i['ret'] - ss_i['n']) / ss_i['n'] * 100):+.1f}%",
                })
        if s_rows:
            st.caption(f"[{sel_bm}] 홈승 / 무승부 / 원정승 전체 균등베팅 결과")
            st.dataframe(pd.DataFrame(s_rows), use_container_width=True, hide_index=True)

        st.markdown("---")

        # [통계 3] 리그별 18시 배당 신뢰도
        st.markdown(f"### 3️⃣ 리그별 [{sel_bm}] 18시 배당 신뢰도")
        lg_map = {}
        for r in filtered_matched:
            fi = _calc_fav_info(*r["bm_odds"][sel_bm])
            if not fi:
                continue
            d = lg_map.setdefault(r["league"], {"n": 0, "fav_hit": 0, "fav_ret": 0.0, "draw": 0, "dog": 0})
            d["n"] += 1
            if r["result"] == fi["fav_side"]:
                d["fav_hit"] += 1
                d["fav_ret"] += fi["fav_odd"]
            if r["result"] == "무승부":
                d["draw"] += 1
            if r["result"] == fi["dog_side"]:
                d["dog"] += 1

        lg_rows = []
        for lg_k, d in sorted(lg_map.items(), key=lambda x: x[1]["n"], reverse=True):
            lg_rows.append({
                "리그명": lg_k,
                "표본(경기)": d["n"],
                "정배 적중률": f"{(d['fav_hit'] / d['n'] * 100):.1f}% ({d['fav_hit']}승)",
                "정배 ROI": f"{((d['fav_ret'] - d['n']) / d['n'] * 100):+.1f}%",
                "무승부 비율": f"{(d['draw'] / d['n'] * 100):.1f}%",
                "역배 비율": f"{(d['dog'] / d['n'] * 100):.1f}%",
            })
        if lg_rows:
            st.dataframe(pd.DataFrame(lg_rows), use_container_width=True, hide_index=True)

        st.markdown("---")

        # [통계 4] 18시 배당 vs 킥오프 직전 피나클 마감 배당 흐름 검증
        st.markdown("### 4️⃣ 18시 배당 vs 킥오프 직전 마감 배당 흐름 검증 (피나클 기준)")
        st.caption("오후 6시 배당 대비 킥오프 35분 전 피나클 마감 배당이 하락(자금 유입)했는지, 상승(자금 이탈)했는지에 따른 실제 적중률 비교입니다.")
        flow_groups = {
            "📉 배당 하락 (-3% 이하 · 마감 자금 유입)": {"n": 0, "hit": 0, "ret18": 0.0},
            "➖ 보합 (-3% ~ +3% · 큰 변동 없음)": {"n": 0, "hit": 0, "ret18": 0.0},
            "📈 배당 상승 (+3% 이상 · 마감 자금 이탈)": {"n": 0, "hit": 0, "ret18": 0.0},
        }
        flow_fav_groups = {k: {"n": 0, "hit": 0, "ret18": 0.0} for k in flow_groups}

        for r in filtered_matched:
            oh18, od18, oa18 = r["bm_odds"]["pinnacle"]
            oh_c, od_c, oa_c = r["pin_close"]
            if None in (oh18, od18, oa18, oh_c, od_c, oa_c):
                continue
            fi18 = _calc_fav_info(oh18, od18, oa18)
            pairs = [("홈승", oh18, oh_c), ("무승부", od18, od_c), ("원정승", oa18, oa_c)]
            for s_name, o18, oc in pairs:
                chg_pct = ((oc - o18) / o18) * 100.0
                if chg_pct <= -3.0:
                    g_key = "📉 배당 하락 (-3% 이하 · 마감 자금 유입)"
                elif chg_pct >= 3.0:
                    g_key = "📈 배당 상승 (+3% 이상 · 마감 자금 이탈)"
                else:
                    g_key = "➖ 보합 (-3% ~ +3% · 큰 변동 없음)"

                flow_groups[g_key]["n"] += 1
                if r["result"] == s_name:
                    flow_groups[g_key]["hit"] += 1
                    flow_groups[g_key]["ret18"] += o18

                if fi18 and s_name == fi18["fav_side"]:
                    flow_fav_groups[g_key]["n"] += 1
                    if r["result"] == s_name:
                        flow_fav_groups[g_key]["hit"] += 1
                        flow_fav_groups[g_key]["ret18"] += o18

        c_fl1, c_fl2 = st.columns(2)
        with c_fl1:
            st.markdown("**① 18시 정배의 마감 배당 변동별 적중률**")
            ff_rows = []
            for gk, gv in flow_fav_groups.items():
                if gv["n"] > 0:
                    ff_rows.append({
                        "마감 흐름": gk,
                        "경기 수": gv["n"],
                        "적중률": f"{(gv['hit'] / gv['n'] * 100):.1f}%",
                        "18시배당 ROI": f"{((gv['ret18'] - gv['n']) / gv['n'] * 100):+.1f}%",
                    })
            if ff_rows:
                st.dataframe(pd.DataFrame(ff_rows), use_container_width=True, hide_index=True)
            else:
                st.caption("아직 마감 배당까지 함께 수집된 종료 경기가 없습니다.")

        with c_fl2:
            st.markdown("**② 승/무/패 전체 선택지 마감 변동별 적중률**")
            fa_rows = []
            for gk, gv in flow_groups.items():
                if gv["n"] > 0:
                    fa_rows.append({
                        "마감 흐름": gk,
                        "선택지 수": gv["n"],
                        "적중률": f"{(gv['hit'] / gv['n'] * 100):.1f}%",
                        "18시배당 ROI": f"{((gv['ret18'] - gv['n']) / gv['n'] * 100):+.1f}%",
                    })
            if fa_rows:
                st.dataframe(pd.DataFrame(fa_rows), use_container_width=True, hide_index=True)
            else:
                st.caption("아직 마감 배당까지 함께 수집된 종료 경기가 없습니다.")

    st.markdown("---")

    # 4) 경기별 상세 매칭 내역 테이블
    st.markdown("### 📋 18시 고정 배당 누적 & 결과 매칭 내역")
    st_filter = st.radio(
        "상태 필터", ["전체", "결과매칭", "결과대기", "팀명미매핑"],
        horizontal=True, key="t10_status_filter"
    )
    detail_rows = []
    for r in reversed(filtered_recs):
        if st_filter != "전체" and r["status"] != st_filter:
            continue
        oh, od, oa = r["bm_odds"][sel_bm]
        ch, cd, ca = r["pin_close"]
        odds_18_str = f"{oh:.2f} / {od:.2f} / {oa:.2f}" if None not in (oh, od, oa) else "-"
        pin_c_str = f"{ch:.2f} / {cd:.2f} / {ca:.2f}" if None not in (ch, cd, ca) else "-"
        detail_rows.append({
            "상태": r["status"],
            "리그": r["league"],
            "시작(KST)": r["kickoff"],
            "홈팀": r["kr_h"] if r["kr_h"] else f"(미매핑) {r['en_h']}",
            "원정팀": r["kr_a"] if r["kr_a"] else f"(미매핑) {r['en_a']}",
            f"18시 {sel_bm}": odds_18_str,
            "피나클 마감": pin_c_str,
            "스코어": r["score_str"],
            "결과": r["result"] if r["result"] else "-",
        })
    if detail_rows:
        st.dataframe(pd.DataFrame(detail_rows), use_container_width=True, hide_index=True)
    else:
        st.caption("표시할 경기가 없습니다.")
