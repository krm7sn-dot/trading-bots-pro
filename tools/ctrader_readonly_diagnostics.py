"""Explicitly gated cTrader Demo market-data diagnostics; never sends trading requests."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time

from unified_bot.ctrader_readonly import (
    CTraderReadOnlyConfig, PERIODS, select_symbol, trendbar_to_ohlcv, validate_bars,
)


def load_env(path: str | Path) -> None:
    for raw in Path(path).expanduser().read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))



def protocol_error_details(payload, config=None):
    """Return safe, structured cTrader protocol error details."""
    def safe(value):
        result = str(value) if value is not None else ""
        if config is not None:
            for secret in (config.client_secret, config.access_token, config.client_id):
                if secret:
                    result = result.replace(secret, "[REDACTED]")
        return result[:500]

    details = {
        "payloadType": type(payload).__name__,
        "errorCode": safe(getattr(payload, "errorCode", getattr(payload, "error_code", ""))),
        "description": safe(getattr(payload, "description", "")),
    }
    maintenance = getattr(payload, "maintenanceEndTimestamp", None)
    if maintenance is not None:
        details["maintenanceEndTimestamp"] = int(maintenance)
    return details


def _is_protocol_error(payload, error_types):
    return bool(error_types) and isinstance(payload, tuple(error_types))


def run_readonly(config, symbols_requested, periods, count):
    # Import Spotware SDK only after the explicit network and environment gates.
    from ctrader_open_api import Client, Protobuf, TcpProtocol, EndPoints
    from ctrader_open_api.messages.OpenApiMessages_pb2 import (
        ProtoOAApplicationAuthReq, ProtoOAApplicationAuthRes,
        ProtoOAAccountAuthReq, ProtoOAAccountAuthRes,
        ProtoOASymbolsListReq, ProtoOASymbolsListRes,
        ProtoOAGetTrendbarsReq, ProtoOAGetTrendbarsRes,
    )
    from ctrader_open_api.messages.OpenApiModelMessages_pb2 import ProtoOATrendbarPeriod
    import importlib

    protocol_error_types = []
    for module_name in (
        "ctrader_open_api.messages.OpenApiMessages_pb2",
        "ctrader_open_api.messages.OpenApiCommonMessages_pb2",
    ):
        try:
            message_module = importlib.import_module(module_name)
        except ImportError:
            continue
        for type_name in ("ProtoOAErrorRes", "ProtoErrorRes"):
            error_type = getattr(message_module, type_name, None)
            if isinstance(error_type, type) and error_type not in protocol_error_types:
                protocol_error_types.append(error_type)
    protocol_error_types = tuple(protocol_error_types)
    from twisted.internet import reactor, defer

    client = Client(EndPoints.PROTOBUF_DEMO_HOST, EndPoints.PROTOBUF_PORT, TcpProtocol)
    results = {"environment": "demo", "read_only": True, "account_id": config.account_id, "symbols": {}}
    finished = {"value": False}

    def stop(_=None):
        if finished["value"]:
            return _
        finished["value"] = True
        try:
            client.stopService()
        finally:
            if reactor.running:
                reactor.callLater(0, reactor.stop)
        return _

    def fail(failure):
        message = failure.getErrorMessage() if hasattr(failure, "getErrorMessage") else str(failure)
        results["error"] = str(message)[:500]
        stop()
        return None

    def send(message):
        return client.send(message, responseTimeoutInSeconds=15)

    def connected(_client):
        app = ProtoOAApplicationAuthReq()
        app.clientId = config.client_id
        app.clientSecret = config.client_secret
        d = send(app)

        def app_authorized(envelope):
            payload = Protobuf.extract(envelope)
            if _is_protocol_error(payload, protocol_error_types):
                raise RuntimeError(json.dumps(protocol_error_details(payload, config), ensure_ascii=False))
            if not isinstance(payload, ProtoOAApplicationAuthRes):
                raise RuntimeError(json.dumps({
                    "payloadType": type(payload).__name__,
                    "description": "Unexpected cTrader application-auth response.",
                }, ensure_ascii=False))
            req = ProtoOAAccountAuthReq()
            req.ctidTraderAccountId = config.account_id
            req.accessToken = config.access_token
            return send(req)

        def account_authorized(envelope):
            payload = Protobuf.extract(envelope)
            if _is_protocol_error(payload, protocol_error_types):
                raise RuntimeError(json.dumps(protocol_error_details(payload, config), ensure_ascii=False))
            if not isinstance(payload, ProtoOAAccountAuthRes):
                raise RuntimeError(json.dumps({
                    "payloadType": type(payload).__name__,
                    "description": "Unexpected cTrader account-auth response.",
                }, ensure_ascii=False))
            req = ProtoOASymbolsListReq()
            req.ctidTraderAccountId = config.account_id
            return send(req)

        def symbols_received(envelope):
            payload = Protobuf.extract(envelope)
            if not isinstance(payload, ProtoOASymbolsListRes):
                raise RuntimeError("Unexpected cTrader symbols response.")
            symbol_map = {name: select_symbol(list(payload.symbol), name) for name in symbols_requested}
            chain = defer.succeed(None)
            for name, item in symbol_map.items():
                results["symbols"][name] = {
                    "broker_symbol": getattr(item, "symbolName", ""),
                    "symbol_id": int(item.symbolId), "timeframes": {},
                }
                digits = int(getattr(item, "digits", 5))
                for period in periods:
                    def fetch_period(_, req_symbol=item, req_name=name, req_period=period, req_digits=digits):
                        req = ProtoOAGetTrendbarsReq()
                        req.ctidTraderAccountId = config.account_id
                        req.symbolId = int(req_symbol.symbolId)
                        req.period = ProtoOATrendbarPeriod.Value(req_period)
                        req.count = int(count)
                        req.toTimestamp = int(time.time() * 1000)
                        period_seconds = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400}[req_period]
                        req.fromTimestamp = int((time.time() - count * period_seconds * 2) * 1000)
                        return send(req).addCallback(
                            lambda response: store_bars(response, req_name, req_period, req_digits)
                        )
                    chain.addCallback(fetch_period)
            chain.addErrback(fail)
            chain.addBoth(lambda value: (stop(), value)[1])
            return chain

        def store_bars(envelope, name, period, digits):
            payload = Protobuf.extract(envelope)
            if not isinstance(payload, ProtoOAGetTrendbarsRes):
                raise RuntimeError(f"Unexpected cTrader trendbar response for {name} {period}.")
            bars = validate_bars(
                [trendbar_to_ohlcv(bar, digits=digits) for bar in payload.trendbar],
                minimum=20 if period == "H4" else min(20, count),
            )
            results["symbols"][name]["timeframes"][period] = {
                "count": len(bars), "latest_candle_utc": bars[-1]["datetime"],
                "latest_close": bars[-1]["close"], "latest_tick_volume": bars[-1]["volume"],
            }
            return envelope

        d.addCallback(app_authorized)
        d.addCallback(account_authorized)
        d.addCallback(symbols_received)
        d.addErrback(fail)

    client.setConnectedCallback(connected)
    client.setDisconnectedCallback(lambda _client, reason: fail(reason) if not finished["value"] else None)
    client.startService()
    reactor.run()
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--live", action="store_true", help="Allow the explicitly requested external read-only connection.")
    parser.add_argument("--confirm-read-only", action="store_true", help="Confirm Demo market-data reads only; no trading.")
    parser.add_argument("--symbols", nargs="+", default=["XAUUSD", "EURUSD"])
    parser.add_argument("--periods", nargs="+", choices=PERIODS, default=list(PERIODS))
    parser.add_argument("--count", type=int, default=60)
    args = parser.parse_args(argv)
    if not (args.live and args.confirm_read_only):
        parser.error("Both --live and --confirm-read-only are required for network access.")
    if args.count < 20 or args.count > 500:
        parser.error("--count must be between 20 and 500.")
    try:
        load_env(args.env_file)
        config = CTraderReadOnlyConfig.from_env()
        result = run_readonly(config, args.symbols, args.periods, args.count)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if "error" not in result else 2
    except Exception as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)[:500]}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
