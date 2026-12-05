"""Validation shared by preset and custom RollyPay top-ups."""
import os
import re

from rollypay import money_cents

MIN_TOPUP_CENTS = int(os.getenv('MIN_TOPUP_RUB', '100')) * 100
MAX_TOPUP_CENTS = int(os.getenv('MAX_TOPUP_RUB', '100000')) * 100
if not 0 < MIN_TOPUP_CENTS <= MAX_TOPUP_CENTS <= 10000000:
    raise ValueError('Top-up limits must satisfy 0 < MIN_TOPUP_RUB <= MAX_TOPUP_RUB <= 100000')


def parse_topup_amount(text):
    raw = (text or '').strip().replace(' ', '').replace('\u00a0', '')
    if not re.fullmatch(r'[0-9]{1,6}(?:[.,][0-9]{1,2})?', raw):
        raise ValueError('Введите сумму цифрами, например 750 или 1250,50.')
    cents = money_cents(raw.replace(',', '.'))
    if not MIN_TOPUP_CENTS <= cents <= MAX_TOPUP_CENTS:
        raise ValueError(f'Допустимая сумма: от {MIN_TOPUP_CENTS/100:g} до {MAX_TOPUP_CENTS/100:g} ₽.')
    return cents
