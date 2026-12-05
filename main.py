import asyncio
import json
import logging
import os
from dotenv import load_dotenv
load_dotenv()
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
import uvicorn
from bot import run_bot, db, rp, notify_payment
from rollypay import RollyPayError

log = logging.getLogger(__name__)
app = FastAPI()


@app.get('/')
async def root():
    return {'ok': True, 'service': 'oracle-store-bot'}


@app.get('/health')
async def health():
    return {'ok': True}


@app.post('/webhooks/rollypay')
async def rollypay_webhook(request: Request, background: BackgroundTasks):
    if not rp.configured:
        raise HTTPException(503, 'Payments are not configured')
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 65536:
            raise HTTPException(413, 'Payload too large')
    body = bytes(body)
    if not rp.verify(body, request.headers.get('x-timestamp', ''), request.headers.get('x-signature', '')):
        raise HTTPException(403, 'Invalid signature')
    try:
        event = json.loads(body)
        if not isinstance(event, dict):
            raise ValueError()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, 'Invalid JSON') from None
    if not (str(event.get('event_type', '')).startswith('payment.') or event.get('event_type') == 'refund_request.completed'):
        return {'ok': True, 'ignored': True}
    order = db.get_order(event.get('order_id')) if isinstance(event.get('order_id'), str) else None
    if not order:
        return {'ok': True, 'ignored': True}
    pid = event.get('payment_id')
    if not isinstance(pid, str) or not pid or (order['payment_id'] and order['payment_id'] != pid):
        raise HTTPException(409, 'Payment ID mismatch')
    try:
        # Current API state prevents delayed callbacks from overwriting a refund.
        snapshot = await rp.get(pid)
        if snapshot.get('order_id') != order['order_id'] or snapshot.get('payment_id') != pid:
            raise ValueError('Payment identity mismatch')
        result = db.apply_payment(snapshot)
    except RollyPayError:
        raise HTTPException(503, 'Provider unavailable; retry callback') from None
    except (ValueError, TypeError):
        log.warning('Rejected mismatched payment for order %s', order['order_id'])
        raise HTTPException(409, 'Payment parameters mismatch') from None
    if result['changed']:
        background.add_task(notify_payment, result)
    return {'ok': True}


async def web():
    config = uvicorn.Config(app, host=os.getenv('HOST', '0.0.0.0'), port=int(os.getenv('PORT', '3000')), log_level='info')
    await uvicorn.Server(config).serve()


async def main():
    await asyncio.gather(run_bot(), web())


if __name__ == '__main__':
    asyncio.run(main())
