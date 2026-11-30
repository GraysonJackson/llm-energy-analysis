"""Use one Shelly RPC connection for the browser-study sampling window."""

import json
import logging
import math
import time
from contextlib import closing, nullcontext

from power_monitor import PowerMonitor


logger = logging.getLogger(__name__)


class WebSocketMeter(PowerMonitor):
    def __init__(self, ip_address, polling_interval=1.0, timeout=5):
        super().__init__(ip_address, polling_interval, timeout)
        try:
            import websocket
        except ImportError as exc:
            raise RuntimeError('Install websocket-client from requirements.txt before using the browser meter') from exc
        self.websocket = websocket
        self.connection = None
        self.request_id = 0
        self.sample_timeout = min(float(timeout), float(polling_interval) * 1.5)
        self.missed = 0

    def close(self):
        if self.connection is not None:
            self.connection.shutdown()
            self.connection = None

    def get_current_power(self):
        deadline = time.monotonic() + self.sample_timeout

        def remaining():
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise TimeoutError('Shelly sample timed out')
            return seconds

        try:
            if self.connection is None:
                url = self.base_url.replace('http://', 'ws://', 1) + '/rpc'
                self.connection = self.websocket.create_connection(url, timeout=remaining(), redirect_limit=0,
                                                                    http_no_proxy=[self.ip_address])
            self.request_id += 1
            self.connection.settimeout(remaining())
            self.connection.send(json.dumps({'id': self.request_id, 'src': 'llm-browser-meter',
                                             'method': 'Switch.GetStatus', 'params': {'id': 0}}))
            while True:
                self.connection.settimeout(remaining())
                frame = json.loads(self.connection.recv())
                if frame.get('id') == self.request_id:
                    break
            value = frame['result']['apower']
            watts = float(value)
            if isinstance(value, bool) or not math.isfinite(watts) or watts < 0:
                raise ValueError('Invalid Shelly power reading')
            if self.missed:
                logger.info('Shelly WebSocket recovered after %s missed readings', self.missed)
                self.missed = 0
            return watts
        except (OSError, ValueError, AttributeError, KeyError, TypeError, self.websocket.WebSocketException) as exc:
            # Late replies carry an older RPC ID and are discarded on the next poll.
            if not isinstance(exc, (TimeoutError, self.websocket.WebSocketTimeoutException)):
                self.close()
            self.missed += 1
            if self.missed == 1:
                logger.warning('Shelly WebSocket reading unavailable (%s)', type(exc).__name__)
            return None


def browser_meter(settings, transport):
    if transport == 'websocket':
        return closing(WebSocketMeter.from_config(settings))
    return nullcontext(PowerMonitor.from_config(settings))
