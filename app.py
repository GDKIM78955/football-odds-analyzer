import os
import importlib
from datetime import datetime, timedelta, timezone
import requests
import streamlit as st
import tabs.tab1_input as t1
import tabs.tab2_scanner as t2
import tabs.tab3_analysis as t3
import tabs.tab4_team_stats as t4
import tabs.tab5_h2h as t5
import tabs.tab7_top20 as t7
import tabs.tab8_scouting as t8
import tabs.tab9_admin as t9
import tabs.tab10_fixed18 as t10

# 하위 폴더(tabs/) 파일이 수정되었을 때 서버 재부팅 없이 즉시 자동 반영되도록 감지
_TAB_MODULES = [
    ("tabs/tab1_input.py", t1),
    ("tabs/tab2_scanner.py", t2),
    ("tabs/tab3_analysis.py", t3),
    ("tabs/tab4_team_stats.py", t4),
    ("tabs/tab5_h2h.py", t5),
    ("tabs/tab7_top20.py", t7),
    ("tabs/tab8_scouting.py", t8),
    ("tabs/tab9_admin.py", t9),
    ("tabs/tab10_fixed18.py", t10),
]
if "_tab_mtimes" not in st.session_state:
    st.session_state._tab_mtimes = {}

for _path, _mod in _TAB_MODULES:
    try:
        _mtime = os.path.getmtime(_path)
        if st.session_state._tab_mtimes.get(_path) != _mtime:
            importlib.reload(_mod)
            st.session_state._tab_mtimes[_path] = _mtime
    except Exception:
        pass

# 1. 페이지 기본 설정
st.set_page_config(
    page_title="Football 11-Bookmakers & Stats Hub",
    page_icon="⚽",
    layout="wide"
)


@st.cache_data(ttl=300, show_spinner=False)
def fetch_odds_api_quota(api_key):
    """The Odds API 무료 /sports 엔드포인트로 남은 크레딧 실시간 조회 (크레딧 0 소모)"""
    if not api_key:
        return None
    try:
        resp = requests.get(
            "https://api.the-odds-api.com/v4/sports/",
            params={"apiKey": api_key},
            timeout=10,
        )
        if resp.status_code == 200:
            rem = resp.headers.get("x-requests-remaining")
            used = resp.headers.get("x-requests-used")
            checked_kst = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%m/%d %H:%M")
            return {"remaining": rem, "used": used, "checked_at": checked_kst}
    except Exception:
        pass
    return None


# 새 업체 순서 적용 (ladbrokes -> unibet 순서 변경, 총 11개사)
BOOKMAKERS = [
    "배트맨", "10x10", "1xbet", "bwin", "stake",
    "bet365", "william hill", "betway", "pinnacle",
    "ladbrokes", "unibet"
]
OVERSEAS_BOOKMAKERS = [
    "10x10", "1xbet", "bwin", "stake",
    "bet365", "william hill", "betway", "pinnacle",
    "ladbrokes", "unibet"
]
SPREADSHEET_ID = "1-b-QusmoSnsvMhToNFe1B1IK7dJUKjjANs89y5ZekAQ"

# 세션 상태 초기화
if "match_queue" not in st.session_state:
    st.session_state.match_queue = []
if "current_queue_idx" not in st.session_state:
    st.session_state.current_queue_idx = 0

if "scan_queue" not in st.session_state:
    st.session_state.scan_queue = []
if "current_scan_queue_idx" not in st.session_state:
    st.session_state.current_scan_queue_idx = 0

if "selected_scan_match" not in st.session_state:
    st.session_state.selected_scan_match = None

# 상단 탭 중앙 정렬 & 인쇄 스타일
st.markdown("""
<style>
.stTabs [data-baseweb="tab-list"] {
    justify-content: center !important;
    gap: 15px !important;
    margin-bottom: 20px !important;
}
.stTabs [data-baseweb="tab"] {
    font-size: 15px !important;
    font-weight: bold !important;
    padding: 10px 18px !important;
}
@media print {
    section[data-testid="stSidebar"] { display: none !important; }
    header[data-testid="stHeader"] { display: none !important; }
    .stTabs [data-baseweb="tab-list"] { display: none !important; }
    button { display: none !important; }
}
</style>
""", unsafe_allow_html=True)

st.markdown("<h2 style='text-align: center; margin-bottom: 25px;'>⚽ 축구 11대 배당 업체 & 경기 세부 스탯 통합 분석 허브</h2>", unsafe_allow_html=True)

# 사이드바 설정
with st.sidebar:
    st.header("⚙️ 시스템 설정")
    st.caption(f"연동 시트 ID: `{SPREADSHEET_ID}`")
    tol = st.number_input("배당 오차 허용치 (±)", value=0.03, step=0.01)
    if st.button("🔄 전체 시트 데이터 새로고침"):
        for _, _mod in _TAB_MODULES:
            try:
                importlib.reload(_mod)
            except Exception:
                pass
        st.cache_data.clear()
        st.rerun()

    st.markdown("---")
    st.subheader("📊 Odds API 크레딧")
    _odds_api_key = st.secrets.get("ODDS_API_KEY", "")
    _quota = fetch_odds_api_quota(_odds_api_key)
    if _quota and _quota["remaining"] is not None:
        try:
            rem_i = int(float(_quota["remaining"]))
            used_i = int(float(_quota["used"] or 0))
            total_i = max(rem_i + used_i, 1)
            c_q1, c_q2 = st.columns(2)
            c_q1.metric("남은 크레딧", f"{rem_i}")
            c_q2.metric("이번 달 사용", f"{used_i}")
            st.progress(min(1.0, max(0.0, rem_i / total_i)))
            st.caption(f"기준: {_quota['checked_at']} · 조회 시 0 소모 (매월 1일 초기화)")
            if rem_i <= 80:
                st.warning("⚠️ 남은 크레딧이 80 이하입니다.")
        except Exception:
            st.caption(f"남음: {_quota['remaining']} / 사용: {_quota['used']}")
    elif not _odds_api_key:
        st.caption("Secrets에 `ODDS_API_KEY`가 등록되어 있지 않습니다.")
    else:
        st.caption("크레딧 정보를 불러오지 못했습니다.")

# 9개 탭 구성 (18시 고정 배당 적중률 판독기 추가)
tab_input, tab_scanner, tab_analysis, tab_team_stats, tab_h2h, tab_top20, tab_scouting, tab_admin, tab_fixed18 = st.tabs([
    "📝 경기 데이터 입력 & 저장",
    "📡 라운드 경기 자동 스캐너 & 추천픽",
    "📊 11개사 동일 배당 분석",
    "📈 팀별 세부내용 평균계산기",
    "⚔️ 홈 vs 원정 맞대결 종합분석",
    "🏆 당일 최우선 TOP 20 픽",
    "📋 팀 종합 스카우팅 리포트",
    "🛠️ 시트 팀명 일괄 수정",
    "🎯 18시 배당 적중률 판독기"
])

with tab_input:
    t1.render_tab1(SPREADSHEET_ID, BOOKMAKERS)

with tab_scanner:
    t2.render_tab2(SPREADSHEET_ID, BOOKMAKERS, OVERSEAS_BOOKMAKERS, tol)

with tab_analysis:
    t3.render_tab3(SPREADSHEET_ID, BOOKMAKERS, OVERSEAS_BOOKMAKERS, tol)

with tab_team_stats:
    t4.render_tab4(SPREADSHEET_ID)

with tab_h2h:
    t5.render_tab5(SPREADSHEET_ID)

with tab_top20:
    t7.render_tab6_top20(SPREADSHEET_ID, BOOKMAKERS, OVERSEAS_BOOKMAKERS, tol)

with tab_scouting:
    t8.render_tab8_scouting(SPREADSHEET_ID, OVERSEAS_BOOKMAKERS)

with tab_admin:
    t9.render_tab9_admin(SPREADSHEET_ID, BOOKMAKERS)

with tab_fixed18:
    t10.render_tab10(SPREADSHEET_ID)
