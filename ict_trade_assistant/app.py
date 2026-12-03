from pathlib import Path
import os
import re
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from desk.i18n import zh, table, TEXT
from desk.clock import now_et, session, bounds
from desk.store import Store
from desk.provider import Provider
from desk.analytics import key_levels, aggregate_rth, observe, STAGES

ROOT = Path(__file__).resolve().parent
st.set_page_config(page_title='ICT 交易工作台', page_icon='◈', layout='wide', initial_sidebar_state='collapsed')
from desk.diagnostics import initialize, panel, SafeStore
initialize(ROOT)

@st.cache_resource
def database():
    return SafeStore(Store(ROOT / 'data' / 'v04' / 'desk.sqlite3'))

try:
    store = database()
except Exception:
    import logging
    logging.getLogger('ict.stability').exception('数据库初始化失败')
    st.error('本地数据库暂时不可用。原始数据未被删除，请查看 data/stability.log；暂不允许写入备注或计划。')
    st.stop()
settings = store.settings()
st.markdown('''<style>.block-container{padding-top:2rem} h1{letter-spacing:-1px}
[data-testid="stMetric"]{background:#142036;padding:18px;border-radius:12px}
.stCaption{color:#a3b4cb}</style>''', unsafe_allow_html=True)
st.sidebar.title(TEXT['文案1'])
st.sidebar.caption('v0.4.6 · 历史1H与15只重点观察')
page = st.sidebar.radio(TEXT['文案3'], ['交易工作台', '事件与备注', '设置与审计', 'SOP 与进度', '其他策略', '交易记录', '期权'], key='desk_page')
symbol = (st.sidebar.selectbox(TEXT['文案4'], settings['watchlist'])
          if settings['watchlist'] and page != '交易工作台' else st.session_state.get('desk_symbol'))
st.sidebar.caption('Futu OpenD · 127.0.0.1:11111\n无账户查询 · 无订单接口')


@st.cache_resource
def provider():
    return Provider()


@st.cache_resource
def loader():
    from desk.market_loader import MarketLoader
    source=provider()
    return MarketLoader(source.fetch)


def market_data(code, tick):
    return loader().get(code,tick,wait=0)


def clear_market_data():
    loader().clear()


market_data.clear=clear_market_data
market_data.loading=lambda: bool(loader().diagnostics()['pending'])
market_data.diagnostics=lambda: loader().diagnostics()


@st.fragment(run_every=15)
def daily_revision_watch():
    path=Path(st.session_state['_daily_update_root'])/'latest.json'
    token=path.stat().st_mtime_ns if path.exists() else None
    old=st.session_state.get('_daily_update_seen',token)
    st.session_state['_daily_update_seen']=token
    if token!=old:
        clear_market_data();st.rerun()


@st.fragment(run_every=15)
def futu_revision_watch():
    from desk.futu_update import FutuVersions
    from desk.workspace import chart_data, historical_ict
    versions = FutuVersions(os.environ['ICT_FUTU_DAILY_ARCHIVE'],
                            os.environ.get('ICT_FUTU_DAILY_ROOT'))
    token = versions.pointer.stat().st_mtime_ns if versions.pointer.exists() else None
    old = st.session_state.get('_futu_version_seen', token)
    st.session_state['_futu_version_seen'] = token
    if token != old:
        clear_market_data();chart_data.clear();historical_ict.clear();st.rerun()


def events_table():
    channel=st.radio('事件类别',['市场观察与人工记录','系统健康诊断'],horizontal=True)
    st.dataframe(table(store.table('market_events' if channel=='市场观察与人工记录' else 'system_events')), width='stretch', hide_index=True)


if page == '交易工作台':
    if os.environ.get('ICT_FUTU_DAILY_ARCHIVE'):
        futu_revision_watch()
    if '_daily_update_root' in st.session_state:
        daily_revision_watch()
        from desk.daily_update_ui import read_json
        update=read_json(Path(st.session_state['_daily_update_root'])/'latest.json')
        st.session_state['_daily_update_status'] = update.get('status')
    from desk.workspace import render
    render(store, settings, market_data)
elif page == '设置与审计':
    st.title(TEXT['文案5'])
    from desk.watchlist_ui import render_watchlist
    render_watchlist(store)
    if os.environ.get('ICT_FUTU_DAILY_ARCHIVE'):
        from desk.futu_update_ui import render_futu_update
        render_futu_update(os.environ['ICT_FUTU_DAILY_ARCHIVE'], clear_market_data,
                           os.environ.get('ICT_FUTU_DAILY_ROOT'))
    if '_history_archive_path' in st.session_state:
        from desk.history_import import DailyArchive
        from desk.history_ui import render_history
        render_history(DailyArchive(st.session_state['_history_archive_path']),settings,st.session_state['_legacy_history'],clear_market_data)
        from desk.daily_update_ui import render_update
        with st.expander('旧版 Alpaca 更新入口', expanded=False):
            render_update(st.session_state['_daily_update_root'],settings,st.session_state['_legacy_history'],DailyArchive(st.session_state['_history_archive_path']),clear_market_data)
    with st.form('parameters'):
        distance = st.number_input(TEXT['文案9'], min_value=0.1, max_value=1000.0, value=float(settings['distance_bps']))
        candidate_atr = st.number_input('候选最大关键价距离（ATR倍数）', min_value=0.01, max_value=5.0, value=float(settings['candidate_atr']), step=0.05)
        refresh = st.number_input(TEXT['文案10'], min_value=30, max_value=3600, value=int(settings['refresh_seconds']))
        layers = st.checkbox(TEXT['文案11'], value=settings['layers'])
        if st.form_submit_button(TEXT['文案12']):
            for k,v in dict(distance_bps=distance, candidate_atr=candidate_atr, refresh_seconds=refresh, layers=layers).items():
                store.save(k,v)
            st.rerun()
    st.subheader(TEXT['文案6'])
    if symbol:
        z = settings['zones'].get(symbol, {})
        with st.form('zone'):
            low = st.number_input(TEXT['文案14'], min_value=0.0, value=float(z.get('low', 0)))
            high = st.number_input(TEXT['文案15'], min_value=0.0, value=float(z.get('high', 0)))
            direction = st.selectbox(TEXT['文案16'], ['LONG', 'SHORT'], index=1 if z.get('direction') == 'SHORT' else 0, format_func=zh)
            invalid = st.number_input(TEXT['文案17'], min_value=0.0, value=float(z.get('invalid', 0)))
            stage = st.selectbox(TEXT['文案18'], STAGES[1:4], index=STAGES[1:4].index(z.get('stage', '等待 Sweep')), format_func=zh)
            save = st.form_submit_button(TEXT['文案19'])
            delete = st.form_submit_button(TEXT['文案20'])
            if save or delete:
                zones = dict(settings['zones'])
                if delete:
                    zones.pop(symbol, None)
                elif low <= 0 or high < low or (invalid and ((direction == 'LONG' and invalid >= low) or (direction == 'SHORT' and invalid <= high))):
                    st.error(TEXT['文案29'])
                    st.stop()
                else:
                    zones[symbol] = dict(low=low, high=high, direction=direction, invalid=invalid, stage=stage)
                store.save('zones', zones)
                st.rerun()
    st.subheader(TEXT['文案7'])
    st.dataframe(table(store.table('audit')), width='stretch', hide_index=True)
elif page == '事件与备注':
    st.title(TEXT['文案13'])
    with st.form('note', clear_on_submit=True):
        note = st.text_area(TEXT['文案21'], max_chars=4000)
        if st.form_submit_button(TEXT['文案27']) and note.strip():
            store.event('NOTE', symbol or '', note.strip())
            st.success(TEXT['文案28'])
    events_table()
elif page == 'SOP 与进度':
    st.title(TEXT['文案22'])
    st.markdown(zh('1. 核对权限、时间戳和 Session。\n2. 复核前日 RTH、PRE、NIGHT 和 OR 的完整性。\n3. 设置人工区域与失效价。\n4. 人工核对已完成 K 线，记录 Sweep/MSS/FVG 阶段。\n5. 记录触价原因与备注。'))
    st.info(TEXT['文案23'])
    st.markdown((ROOT/'PROGRESS.md').read_text(encoding='utf-8'))
elif page == '其他策略':
    from desk.v23c_ui import render as render_v23c
    render_v23c()
else:
    st.title(page)
    st.warning(TEXT['文案24'])
    st.write(TEXT['文案25'])
