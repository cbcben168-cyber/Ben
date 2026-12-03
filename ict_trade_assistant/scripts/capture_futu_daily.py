"""One-off quote-only capture. No subscription, scheduler, or trading context."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import logging
import logging.handlers
import os
from pathlib import Path
import time
from unittest.mock import patch

SYMBOLS = ('SPY', 'QQQ', 'IWM', 'SOXX', 'SMH', 'VOO', 'IVV', 'VTI', 'VEA', 'VUG',
           'IEFA', 'VTV', 'SPYM', 'BND', 'VXUS', 'IEMG', 'VGT', 'GLD', 'AGG', 'IWF',
           'IJH', 'VWO', 'XLK')
PAGE_SIZE = 500


class CaptureUnavailable(RuntimeError):
    pass


def check_quota(quote, symbols, ok):
    ret, state = quote.get_global_state()
    if ret != ok or not isinstance(state, dict):
        raise CaptureUnavailable('无法查询 Futu OpenD 行情状态，请检查本地连接。')
    if state.get('qot_logined') not in (True, 1, '1'):
        raise CaptureUnavailable('Futu OpenD 行情未登录，请登录后重试。')
    ret, quota = quote.get_history_kl_quota(get_detail=True)
    if ret != ok or not isinstance(quota, (tuple, list)) or len(quota) != 3:
        raise CaptureUnavailable('无法核实 Futu OpenD 历史 K 线额度。')
    used, remaining, details = quota
    if (type(used) is not int or type(remaining) is not int or min(used, remaining) < 0
            or not isinstance(details, list)
            or any(not isinstance(row, dict) or not isinstance(row.get('code'), str) for row in details)):
        raise CaptureUnavailable('Futu OpenD 返回的历史 K 线额度明细无效。')
    already_counted = {row['code'] for row in details}
    needed = len({'US.' + ticker for ticker in symbols} - already_counted)
    if needed > remaining:
        raise CaptureUnavailable(f'富途历史 K 线额度不足：剩余 {remaining}，本次需要新增 {needed}。未开始下载。')
    print(f'FUTU_QUOTA used={used} remaining={remaining} additional_needed={needed}', flush=True)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def capture(output, start='2026-07-02', end='2026-11-06', symbols=SYMBOLS, progress=None, *, dia_start=None):
    symbols = tuple(dict.fromkeys(symbols))
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    manifest = dict(format='FUTU_DAILY_CAPTURE_V1', files={})
    # Futu otherwise opens a file logger on SDK import. All evidence goes only
    # to the explicitly requested, new isolated output directory.
    with patch.object(logging.handlers, 'TimedRotatingFileHandler',
                      lambda *args, **kwargs: logging.NullHandler()):
        import futu
        from futu import OpenQuoteContext, SysConfig, KLType, Session, AuType, RET_OK
        SysConfig.set_all_thread_daemon(True)
        SysConfig.enable_console_log(False)
        quote = OpenQuoteContext(host='127.0.0.1', port=11111)
        try:
            check_quota(quote, symbols, RET_OK)
            for index, ticker in enumerate(symbols, 1):
                symbol = 'US.' + ticker
                first = dia_start if ticker == 'DIA' and dia_start else start
                payload = dict(format='FUTU_DAILY_V1', provider='FUTU_OPEND', symbol=symbol,
                               sdk_version=futu.__version__, responses={})
                for adjustment in ('QFQ', 'NONE'):
                    request = dict(symbol=symbol, start=first, end=end,
                                   ktype='K_DAY', session='RTH', autype=adjustment,
                                   requested_at_utc=utc_now())
                    records, page, seen_pages, pages = [], None, set(), []
                    while True:
                        ret, frame, next_page = quote.request_history_kline(
                            symbol, start=request['start'], end=request['end'], ktype=KLType.K_DAY,
                            session=Session.RTH, autype=getattr(AuType, adjustment),
                            max_count=PAGE_SIZE, page_req_key=page)
                        if ret != RET_OK:
                            message = str(frame)
                            if ('额度' in message and ('不足' in message or '用完' in message)) or 'quota' in message.lower():
                                raise CaptureUnavailable(f'{symbol} 下载时富途拒绝历史 K 线额度，请重新检查余量。')
                            if '权限' in message or 'permission' in message.lower():
                                raise CaptureUnavailable(f'{symbol} 历史行情权限不足。')
                            raise CaptureUnavailable(f'Futu OpenD 拒绝 {symbol} 的 {adjustment} 日K请求（返回码 {ret}）。')
                        if frame.empty:
                            raise CaptureUnavailable(f'Futu OpenD 未返回 {symbol} 的 {adjustment} 日K。')
                        records.extend(json.loads(frame.to_json(orient='records', double_precision=15)))
                        pages.append(dict(ret=ret, rows=len(frame), has_next=bool(next_page), acquired_at_utc=utc_now()))
                        time.sleep(1.15)
                        if not next_page:
                            break
                        if next_page in seen_pages:
                            raise CaptureUnavailable(f'{symbol} 的 {adjustment} 日K分页重复，已停止。')
                        seen_pages.add(next_page)
                        page = next_page
                    payload['responses'][adjustment] = dict(request=request, acquired_at_utc=utc_now(),
                        page_complete=True, records=records, pages=pages)
                requested = utc_now()
                ret, actions = quote.get_rehab(symbol)
                if ret != RET_OK:
                    raise CaptureUnavailable(f'Futu OpenD 未能返回 {symbol} 的复权事件（返回码 {ret}）。')
                payload['rehab'] = dict(request=dict(symbol=symbol, method='get_rehab', requested_at_utc=requested),
                    acquired_at_utc=utc_now(), records=json.loads(actions.to_json(orient='records', double_precision=15)))
                payload['valuation_date'] = datetime.now().astimezone(
                    __import__('zoneinfo').ZoneInfo('America/New_York')).date().isoformat()
                path = output / (ticker + '.json')
                content = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
                with path.open('xb') as stream:
                    stream.write(content)
                manifest['files'][path.name] = hashlib.sha256(content).hexdigest()
                if progress:
                    progress(index, symbol)
                print(symbol + ' QFQ=' + str(len(payload['responses']['QFQ']['records']))
                      + ' NONE=' + str(len(payload['responses']['NONE']['records']))
                      + ' rehab=' + str(len(actions)), flush=True)
        finally:
            quote.close()
    (output/'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--start', default='2026-07-02')
    parser.add_argument('--end', default='2026-11-06')
    parser.add_argument('--progress', type=Path)
    parser.add_argument('--dia-start', help='Include DIA with its independently verified start date')
    args = parser.parse_args()
    def report(count, symbol):
        if args.progress:
            temp = args.progress.with_suffix('.tmp')
            temp.write_text(json.dumps(dict(phase='获取并核查Futu日K', completed=count,
                                            symbol=symbol), ensure_ascii=False), encoding='utf-8')
            os.replace(temp, args.progress)
    try:
        symbols = SYMBOLS + ('DIA',) if args.dia_start else SYMBOLS
        capture(args.output, args.start, args.end, symbols=symbols, progress=report, dia_start=args.dia_start)
    except CaptureUnavailable as exc:
        (args.output / 'failure.json').write_text(json.dumps({'reason': str(exc)}, ensure_ascii=False),
                                                   encoding='utf-8')
        raise SystemExit(1) from None
