import pandas as pd
import pytest

from desk import dashboard_cards
from desk.clock import CAL, ET
from desk.history_status import period_status
from desk.market_brief import daily_brief
from desk.market_state import market_state


ASOF = pd.Timestamp('2026-12-02 16:02', tz=ET)
COVERAGE = dict(status='PASS', source='FUTU_OPEND', contract='FUTU_OPEND/K_DAY/RTH/QFQ',
                adjustment='QFQ', valuation_date='2026-12-03')


@pytest.fixture
def prices():
    labels = CAL.sessions_in_range('2026-08-24', '2026-12-03')
    close = [105 + i / 100 for i in range(len(labels))]
    close[-7], close[-3], close[-2], close[-1] = 96, 101, 100, 999
    return pd.DataFrame(dict(ts=labels.tz_localize(None).tz_localize(ET).tz_convert('UTC'), close=close,
                             eligible=True, source=COVERAGE['contract'])).assign(
                                 open=lambda f: f.close, high=lambda f: f.close + 1,
                                 low=lambda f: f.close - 1)


def describe(prices, asof=ASOF, peer=None, peer_coverage=None):
    state, prefix = market_state(prices, '1D', asof, COVERAGE['contract'])
    status = period_status(state, COVERAGE, asof, '日K', COVERAGE['contract'])
    return daily_brief(prefix, status, asof, COVERAGE, peer, peer_coverage)


def test_daily_scenarios_are_conditional_and_render_with_execution_gate(monkeypatch, prices):
    brief = describe(prices)
    assert '近几天上涨，最后一天回落' in brief['headline']
    assert '还没收复跌幅' in brief['headline']
    assert '100.00 美元 · 当日 -0.99% · 近5日 +4.17%' in brief['evidence']
    assert brief['scenarios'][0] == ('收盘站上 102.00', '复核做多计划；如果之后收回 102.00 下方，取消突破判断。')
    assert brief['scenarios'][1][0] == '收盘跌破 100.00'
    assert brief['scenarios'][2][0] == '收盘仍在 100.00–102.00'
    assert '12月01日' in brief['reference']
    rendered = []
    monkeypatch.setattr(dashboard_cards.st, 'markdown', lambda html, **kw: rendered.append(html))
    dashboard_cards.summary('QQQ', brief, True)
    assert '历史回放 · 日K' in rendered[0] and '实时交易资格关闭' in rendered[0]
    assert '收盘站上 102.00' in rendered[0] and '目标价' not in rendered[0]


def test_replay_conditions_ignore_future_and_unconfirmed_bars(prices):
    before_final = ASOF - pd.Timedelta(seconds=1)
    assert describe(prices, before_final) == describe(prices.iloc[:-2], before_final)
    assert '101.00 美元' in describe(prices, before_final)['evidence']
    assert describe(prices) == describe(prices.iloc[:-1])
    assert not describe(prices.iloc[:-2])['scenarios']


def test_benchmark_requires_same_sessions_and_basis(prices):
    spy = prices.assign(close=100, open=100, high=101, low=99)
    assert '领先 SPY 4.17 个百分点' in describe(prices, peer=spy, peer_coverage=COVERAGE)['evidence']
    shifted_basis = dict(COVERAGE, valuation_date='2026-12-02')
    assert 'SPY' not in describe(prices, peer=spy, peer_coverage=shifted_basis)['evidence']
    assert 'SPY' not in describe(prices, peer=spy.iloc[:-2], peer_coverage=COVERAGE)['evidence']
