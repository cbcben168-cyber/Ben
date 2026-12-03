"""Plain-language daily scenarios; inputs are completed historical bars."""
from .market_state import daily_prefix


def _return(close, days):
    return 100 * (close.iloc[-1] / close.iloc[-days-1] - 1)


def _spy_gap(sample, peer, asof, coverage, peer_coverage):
    # A relative return needs the same sessions and a confirmed common basis.
    basis = ('source', 'contract', 'adjustment', 'valuation_date')
    if (peer is None or any(coverage.get('status') != 'PASS' for coverage in (coverage, peer_coverage))
            or not all(coverage.get(k) and coverage[k] == peer_coverage.get(k) for k in basis)):
        return ''
    other = daily_prefix(peer, asof).tail(6)
    if (len(other) != len(sample) or list(sample.ts) != list(other.ts)
            or not other.close.gt(0).all() or not other.close.lt(float('inf')).all()):
        return ''
    gap = _return(sample.close, 5) - _return(other.close, 5)
    relation = '领先' if gap > 0 else '落后'
    return f'，{relation} SPY {abs(gap):.2f} 个百分点' if abs(gap) >= .005 else '，与 SPY 基本持平'


def daily_brief(completed, status, asof, coverage=None, peer=None, peer_coverage=None):
    if not status['qualified_history']:
        headline = ('日K数据太旧，先更新再复核交易条件。' if status['stale']
                    else '日K资料不足，暂无法给出交易复核区间。')
        return dict(headline=headline, evidence='', scenarios=[])

    close = completed.close
    one, five, twenty = (_return(close, days) for days in (1, 5, 20))
    if one < 0 < five:
        headline = '近几天上涨，最后一天回落。'
    elif one > 0 > five:
        headline = '近几天走弱，最后一天反弹。'
    elif one > 0 and five > 0:
        headline = '最后一天上涨，延续近几天的涨势。'
    elif one < 0 and five < 0:
        headline = '最后一天继续下跌，近几天整体走弱。'
    else:
        headline = '短线方向还不明确。'
    if five > 0 > twenty:
        headline += '近20个交易日仍下跌，这轮回升还没收复跌幅。'
    evidence = (f'收盘 {close.iloc[-1]:.2f} 美元 · 当日 {one:+.2f}% · 近5日 {five:+.2f}%'
                + _spy_gap(completed.tail(6), peer, asof, coverage or {}, peer_coverage or {})
                + f' · 近20日 {twenty:+.2f}%')

    previous = completed.iloc[-2]
    low, high = f'{previous.low:.2f}', f'{previous.high:.2f}'
    # With a flat or sub-cent range there are no distinct displayed boundaries.
    if float(low) >= float(high):
        return dict(headline=headline, evidence=evidence, scenarios=[])
    day = previous.closed_at.tz_convert('America/New_York').strftime('%m月%d日')
    last = close.iloc[-1]
    if last > float(high):
        headline += f'收盘已站上 {day} 的高点，接下来观察能否守住。'
    elif last < float(low):
        headline += f'收盘已跌破 {day} 的低点，接下来观察能否收回。'
    else:
        headline += f'收盘还在 {day} 的高低价之间。'

    scenarios = [
        (f'收盘站上 {high}', f'复核做多计划；如果之后收回 {high} 下方，取消突破判断。'),
        (f'收盘跌破 {low}', f'暂停按反弹思路做多；如果之后收回 {low} 上方，再复核支撑。'),
        (f'收盘仍在 {low}–{high}', '方向还没确认，等收盘离开这个区间。'),
    ]
    return dict(headline=headline, evidence=evidence, scenarios=scenarios,
                reference=f'{day}高低价 · 用下一根已完成的正常交易时段日K复核')
