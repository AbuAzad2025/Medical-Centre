"""
Webhook dispatch service — fires HTTP POST to registered webhooks on platform events.

Features:
- Retry queue with exponential backoff
- Dead letter queue for failed webhooks
- Background processing for non-blocking dispatch
- HMAC-SHA256 signature verification
"""

import hashlib
import hmac
import json
import logging
import socket
import threading
import time
from datetime import UTC, datetime
from queue import Empty, Queue
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse

from sqlalchemy import select

from utils.circuit_breaker import circuit_breaker_call

logger = logging.getLogger(__name__)

EVENT_TENANT_CREATED = 'tenant.created'
EVENT_TENANT_SUSPENDED = 'tenant.suspended'
EVENT_TENANT_ACTIVATED = 'tenant.activated'
EVENT_TENANT_DELETED = 'tenant.deleted'
EVENT_BUNDLE_CHANGED = 'bundle.changed'
EVENT_MODULE_ACTIVATED = 'module.activated'
EVENT_MODULE_DEACTIVATED = 'module.deactivated'
EVENT_HIGH_RESOURCE_USAGE = 'resource.high_usage'

SUPPORTED_EVENTS = frozenset(
    {
        EVENT_TENANT_CREATED,
        EVENT_TENANT_SUSPENDED,
        EVENT_TENANT_ACTIVATED,
        EVENT_TENANT_DELETED,
        EVENT_BUNDLE_CHANGED,
        EVENT_MODULE_ACTIVATED,
        EVENT_MODULE_DEACTIVATED,
        EVENT_HIGH_RESOURCE_USAGE,
    }
)

# Retry configuration
MAX_RETRIES = 3
INITIAL_RETRY_DELAY = 1.0  # seconds
MAX_RETRY_DELAY = 60.0
DEAD_LETTER_THRESHOLD = 5  # total failures before moving to dead letter

# Queues
_dispatch_queue = Queue()
_retry_queue = Queue()
_dead_letter_queue = Queue()

# Thread management
_processing_thread = None
_thread_lock = Lock()
_thread_running = False


def _load_webhooks():
    from app.extensions import db
    from models.system_config import SystemConfig

    cfg = (
        db.session.execute(select(SystemConfig).filter_by(config_key='owner_webhooks'))
        .scalars()
        .first()
    )
    if cfg and cfg.config_value:
        try:
            return json.loads(cfg.config_value)
        except (json.JSONDecodeError, TypeError):
            return []
    return []


def _sign_payload(payload: bytes, secret: str) -> str:
    return hmac.new(secret.encode('utf-8'), payload, hashlib.sha256).hexdigest()


def _resolve_public_addresses(host: str, port: int) -> list[tuple[str, int, int]]:
    """Resolve *host* and return only public addresses, or [] if any is not.

    These are the addresses the connection must use. Resolving again at
    connect time is exactly what makes DNS rebinding possible: the first
    lookup answers a public IP, the second one 169.254.169.254.
    """
    import ipaddress

    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError:
        logger.warning('Webhook rejected: DNS failure for %s', host)
        return []
    addresses = []
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            logger.warning('Webhook rejected: %s resolves to non-public address %s', host, ip)
            return []
        addresses.append((addr, info[0], info[2]))
    return addresses


def _post_pinned(url: str, body: bytes, headers: dict, timeout: float = 10) -> int:
    """POST to *url*, connecting only to the address that was validated.

    ``http.client``'s ``connect()`` is redirected to the pinned IP, so the TLS
    handshake still verifies the certificate against the real hostname (SNI is
    the host, never the IP) while the socket cannot be re-resolved elsewhere.
    Redirects are deliberately not followed: a public URL answering 302 to the
    metadata service would otherwise walk past the guard.
    """
    import http.client
    import ssl

    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise URLError('webhook url must be http(s) with a host')
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    addresses = _resolve_public_addresses(host, port)
    if not addresses:
        raise URLError('non-public or unresolvable webhook target')
    pinned_ip = addresses[0][0]

    path = parsed.path or '/'
    if parsed.query:
        path = f'{path}?{parsed.query}'

    if parsed.scheme == 'https':
        conn = http.client.HTTPSConnection(
            host, port, timeout=timeout, context=ssl.create_default_context()
        )
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)

    def _connect(address, timeout=None, source_address=None):
        return socket.create_connection((pinned_ip, port), timeout, source_address)

    conn._create_connection = _connect
    try:
        conn.request('POST', path, body=body, headers=headers)
        resp = conn.getresponse()
        status = resp.status
        resp.read()
        return status
    finally:
        conn.close()


def _dispatch_single(webhook: dict, event: str, payload: dict, retry_count: int = 0):
    url = webhook.get('url', '').strip()
    if not url:
        return False
    secret = webhook.get('secret', '')
    body = json.dumps(payload, ensure_ascii=False, default=str).encode('utf-8')
    signature = _sign_payload(body, secret) if secret else ''
    headers = {
        'Content-Type': 'application/json',
        'X-Webhook-Event': event,
        'X-Webhook-Signature': signature,
        'User-Agent': 'MedicalSystem-Webhook/1.0',
    }

    def _do_request():
        return _post_pinned(url, body, headers)

    try:
        status = circuit_breaker_call('webhook_dispatch', _do_request)
        logger.info('Webhook %s event=%s status=%s', url, event, status)
        return 200 <= status < 300
    except HTTPError as e:
        logger.warning('Webhook HTTP error %s event=%s status=%s', url, event, e.code)
        return False
    except URLError as e:
        logger.warning('Webhook connection error %s event=%s %s', url, event, e.reason)
        return False
    except Exception:
        logger.exception('Webhook unexpected error %s event=%s', url, event)
        return False


def _enqueue_for_retry(webhook: dict, event: str, payload: dict, retry_count: int):
    """Add webhook to retry queue with backoff delay."""
    delay = min(INITIAL_RETRY_DELAY * (2**retry_count), MAX_RETRY_DELAY)
    retry_item = {
        'webhook': webhook,
        'event': event,
        'payload': payload,
        'retry_count': retry_count,
        'next_retry': time.time() + delay,
        'total_attempts': retry_count + 1,
    }
    _retry_queue.put(retry_item)
    logger.info(
        'Webhook queued for retry %s (attempt %s, delay %.1fs)',
        webhook.get('url'),
        retry_count + 1,
        delay,
    )


def _enqueue_to_dead_letter(webhook: dict, event: str, payload: dict, error: str):
    """Move webhook to dead letter queue after max retries exceeded."""
    dead_item = {
        'webhook': webhook,
        'event': event,
        'payload': payload,
        'error': error,
        'failed_at': datetime.now(UTC).isoformat(),
    }
    _dead_letter_queue.put(dead_item)
    logger.error(
        'Webhook moved to dead letter: %s event=%s error=%s', webhook.get('url'), event, error
    )


def _process_retry_queue():
    """Background thread to process retry queue."""
    while _thread_running:
        try:
            item = _retry_queue.get(timeout=1)
            now = time.time()
            if now < item['next_retry']:
                _retry_queue.put(item)
                time.sleep(1)
                continue

            success = _dispatch_single(item['webhook'], item['event'], item['payload'])
            if success:
                logger.info('Webhook retry succeeded: %s', item['webhook'].get('url'))
            elif item['retry_count'] + 1 >= MAX_RETRIES:
                _enqueue_to_dead_letter(
                    item['webhook'],
                    item['event'],
                    item['payload'],
                    f'Failed after {MAX_RETRIES} attempts',
                )
            else:
                _enqueue_for_retry(
                    item['webhook'], item['event'], item['payload'], item['retry_count'] + 1
                )

            _retry_queue.task_done()
        except Empty:
            continue
        except Exception:
            logger.exception('Error processing retry queue: %s')


def _process_dispatch_queue():
    """Background thread to process main dispatch queue."""
    while _thread_running:
        try:
            item = _dispatch_queue.get(timeout=1)
            webhook = item['webhook']
            event = item['event']
            payload = item['payload']

            success = _dispatch_single(webhook, event, payload)
            if not success:
                _enqueue_for_retry(webhook, event, payload, 0)

            _dispatch_queue.task_done()
        except Empty:
            continue
        except Exception:
            logger.exception('Error processing dispatch queue: %s')


def _start_background_threads():
    """Start background processing threads."""
    global _thread_running, _processing_thread
    with _thread_lock:
        if _thread_running:
            return
        _thread_running = True

        _processing_thread = threading.Thread(target=_process_dispatch_queue, daemon=True)
        _processing_thread.start()

        retry_thread = threading.Thread(target=_process_retry_queue, daemon=True)
        retry_thread.start()

        logger.info('Webhook service background threads started')


def _stop_background_threads():
    """Stop background processing threads."""
    global _thread_running, _processing_thread
    with _thread_lock:
        _thread_running = False
        if _processing_thread:
            _processing_thread.join(timeout=5)
            _processing_thread = None
        logger.info('Webhook service background threads stopped')


def dispatch_webhook(event: str, data: dict | None = None):
    """Fire all webhooks registered for the given event with retry support."""
    if event not in SUPPORTED_EVENTS:
        logger.warning('Unknown webhook event: %s', event)
        return

    webhooks = _load_webhooks()
    if not webhooks:
        return

    payload = {
        'event': event,
        'timestamp': datetime.now(UTC).isoformat(),
        'data': data or {},
    }

    for wh in webhooks:
        wh_events = wh.get('events', '').strip()
        if wh_events and wh_events != '*':
            matched = False
            for e in wh_events.replace(',', ' ').split():
                if e.strip() == event:
                    matched = True
                    break
            if not matched:
                continue

        _dispatch_queue.put({'webhook': wh, 'event': event, 'payload': payload})

    logger.debug('Enqueued %d webhooks for event %s', len(webhooks), event)


def get_queue_stats():
    """Get current queue statistics for monitoring."""
    return {
        'dispatch_queue_size': _dispatch_queue.qsize(),
        'retry_queue_size': _retry_queue.qsize(),
        'dead_letter_queue_size': _dead_letter_queue.qsize(),
    }


def init_webhook_service():
    """Initialize webhook service with background threads."""
    _start_background_threads()
    logger.info('Webhook service initialized')


def shutdown_webhook_service():
    """Shutdown webhook service and background threads."""
    _stop_background_threads()
    logger.info('Webhook service shutdown')
