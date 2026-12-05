"""RollyPay API integration. No Telegram profile data is sent to the provider."""
import hashlib
import hmac
import os
import uuid
from decimal import Decimal, InvalidOperation
from urllib.parse import quote, urlsplit

import aiohttp


def money_cents(value):
    try:
        value = Decimal(str(value))
        if not value.is_finite() or value < 0 or value * 100 != (value * 100).to_integral_value():
            raise ValueError('Invalid amount')
        return int(value * 100)
    except (InvalidOperation, TypeError):
        raise ValueError('Invalid amount') from None


class RollyPayError(Exception):
    pass


def payment_is_test(data):
    # Actual GET responses can omit `test` and return environment="sandbox".
    flag = data.get('test')
    environment = data.get('environment')
    if flag is not None and type(flag) is not bool:
        raise ValueError('Invalid test flag')
    if environment is not None and environment not in {'sandbox', 'prod', 'production', 'live'}:
        raise ValueError('Unknown payment environment')
    if flag is not None and environment is not None and flag != (environment == 'sandbox'):
        raise ValueError('Contradictory payment environment')
    return flag if flag is not None else environment == 'sandbox'


class RollyPay:
    def __init__(self):
        self.api_key = os.getenv('ROLLYPAY_API_KEY', '')
        self.secret = os.getenv('ROLLYPAY_SIGNING_SECRET', '')
        self.terminal = os.getenv('ROLLYPAY_TERMINAL_ID', '477518fa-2e8a-4811-bc2c-164ffb5b0b3d')
        self.base = 'https://rollypay.io'
        self.test = os.getenv('ROLLYPAY_TEST_MODE', 'false').lower() == 'true'

    @property
    def configured(self):
        return bool(self.api_key and self.secret)

    def verify(self, body, timestamp, signature):
        if not self.secret or not timestamp or not signature:
            return False
        expected = hmac.new(self.secret.encode(), timestamp.encode() + b'.' + body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)

    async def request(self, method, path, payload=None):
        if not self.configured:
            raise RollyPayError('RollyPay не настроен')
        headers = {'X-API-Key': self.api_key, 'X-Nonce': str(uuid.uuid4())}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as session:
                async with session.request(method, self.base + path, headers=headers, json=payload) as response:
                    if response.status >= 400:
                        raise RollyPayError(f'RollyPay: HTTP {response.status}')
                    data = await response.json()
                    if not isinstance(data, dict):
                        raise RollyPayError('Некорректный ответ RollyPay')
                    return data
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            raise RollyPayError('RollyPay временно недоступен. Повторите проверку позже.') from exc

    async def create(self, order):
        payload = {
            'amount': f'{order["amount_cents"] / 100:.2f}',
            'payment_currency': 'RUB',
            'terminal_id': self.terminal,
            'order_id': order['order_id'],
            'description': 'Пополнение баланса Oracle_ShopBot',
            'test': bool(order['is_test']),
        }
        # customer_id, Telegram ID, username, phone, email and metadata are deliberately omitted.
        data = await self.request('POST', '/api/v1/payments', payload)
        url = urlsplit(data.get('pay_url', ''))
        if url.scheme != 'https' or not url.hostname or url.username or url.password:
            raise RollyPayError('Провайдер не вернул безопасную ссылку оплаты')
        if not isinstance(data.get('payment_id'), str) or not data['payment_id']:
            raise RollyPayError('Провайдер не вернул ID платежа')
        if data.get('order_id') != order['order_id'] or money_cents(data.get('amount')) != order['amount_cents'] or data.get('payment_currency') != 'RUB':
            raise RollyPayError('Параметры созданного платежа не совпали с заказом')
        if payment_is_test(data) != bool(order['is_test']):
            raise RollyPayError('Режим созданного платежа не совпал с заказом')
        return data

    async def get(self, payment_id):
        return await self.request('GET', '/api/v1/payments/' + quote(payment_id, safe=''))
