"""Additional Telegram admin screens; registered before the catch-all handler."""
import sqlite3
from html import escape

from aiogram import F
from aiogram.types import InlineKeyboardButton as Button, InlineKeyboardMarkup as Keyboard


def register_admin_tools(router, db, is_admin, Search, CategoryEdit, refresh_order):
    def kb(rows):
        return Keyboard(inline_keyboard=rows)

    def back():
        return [Button(text='⬅️ Админка', callback_data='adm:home')]

    async def allowed(c):
        if not is_admin(c.from_user.id):
            await c.answer('Нет доступа', show_alert=True)
            return False
        return True

    @router.callback_query(F.data.startswith('adm:deleteask:'))
    async def delete_ask(c):
        if not await allowed(c):
            return
        pid = int(c.data.rsplit(':', 1)[1])
        product = db.get_product(pid)
        if not product:
            return await c.answer('Товар не найден', show_alert=True)
        await c.message.edit_text('Удалить товар «' + escape(product['name']) + '»? Он исчезнет из каталога и списка товаров. История продаж сохранится.',
            reply_markup=kb([[Button(text='🗑 Да, удалить', callback_data=f'adm:deleteyes:{pid}')],
                             [Button(text='Отмена', callback_data=f'adm:product:{pid}')]]))
        await c.answer()

    @router.callback_query(F.data.startswith('adm:deleteyes:'))
    async def delete_yes(c):
        if not await allowed(c):
            return
        pid = int(c.data.rsplit(':', 1)[1])
        db.delete_product(pid)
        db.add_action(c.from_user.id, 'admin_product_delete', str(pid))
        await c.message.edit_text('✅ Товар удалён. История покупок сохранена.', reply_markup=kb([
            [Button(text='Товары', callback_data='adm:products:0')], back()]))
        await c.answer()

    @router.callback_query(F.data == 'adm:search')
    async def search_start(c, state):
        if not await allowed(c):
            return
        await state.clear()
        await state.set_state(Search.query)
        await c.message.edit_text('Введите числовой Telegram ID или точный @username пользователя. Отмена: /cancel')
        await c.answer()

    @router.message(Search.query)
    async def search_result(m, state):
        if not is_admin(m.from_user.id):
            return
        users = db.find_users((m.text or '').strip())
        if not users:
            return await m.answer('Пользователь не найден. Он должен хотя бы один раз открыть бота. Повторите поиск или /cancel.')
        await state.clear()
        rows = [[Button(text=f'{u["telegram_id"]} @{u["username"] or "—"}', callback_data=f'adm:user:{u["telegram_id"]}')] for u in users]
        await m.answer('Результаты поиска:', reply_markup=kb(rows + [back()]))

    @router.callback_query(F.data.startswith('adm:editcategory:'))
    async def category_start(c, state):
        if not await allowed(c):
            return
        _, _, field, cid = c.data.split(':')
        if field not in {'name', 'description'} or not db.get_category(int(cid)):
            return await c.answer('Категория не найдена', show_alert=True)
        await state.clear()
        await state.set_state(CategoryEdit.value)
        await state.update_data(cid=int(cid), field=field)
        await c.message.edit_text('Введите новое название (до 100 символов):' if field == 'name' else 'Введите новое описание (до 500 символов):')
        await c.answer()

    @router.message(CategoryEdit.value)
    async def category_value(m, state):
        if not is_admin(m.from_user.id):
            return
        data = await state.get_data()
        value = (m.text or '').strip()
        limit = 100 if data['field'] == 'name' else 500
        if not value or len(value) > limit:
            return await m.answer(f'Нужно от 1 до {limit} символов.')
        category = db.get_category(data['cid'])
        if not category:
            await state.clear()
            return await m.answer('Категория не найдена.')
        try:
            db.update_category(category['id'], value if data['field'] == 'name' else category['name'],
                               value if data['field'] == 'description' else category['description'])
        except sqlite3.IntegrityError:
            return await m.answer('Название уже занято. Введите другое.')
        db.add_action(m.from_user.id, 'admin_category_edit', str(category['id']))
        await state.clear()
        await m.answer('✅ Категория обновлена.', reply_markup=kb([[Button(text='Категории', callback_data='adm:categories')], back()]))

    @router.callback_query(F.data.startswith('adm:period:'))
    async def period(c):
        if not await allowed(c):
            return
        days = int(c.data.rsplit(':', 1)[1])
        if days not in {1, 7, 30}:
            return await c.answer('Нет такого периода')
        stats = db.period_stats(days)
        await c.message.edit_text(f'📊 Последние {days} сут. (скользящий период)\n\n'
            f'Новых пользователей: {stats["users"]}\nАктивных пользователей: {stats["active"]}\n'
            f'Покупок: {stats["purchases"]}\nПродажи: {stats["revenue"]:.2f} ₽',
            reply_markup=kb([[Button(text='Вся статистика', callback_data='adm:stats')], back()]))
        await c.answer()

    @router.callback_query(F.data.startswith('adm:log:') | F.data.startswith('adm:ulog:'))
    async def logs(c):
        if not await allowed(c):
            return
        parts = c.data.split(':')
        kind = parts[2]
        uid = int(parts[3]) if parts[1] == 'ulog' else None
        page = max(0, int(parts[-1]))
        offset = page * 8
        title = {'actions': 'Действия', 'purchases': 'Покупки', 'payments': 'Платежи RollyPay', 'messages': 'Сообщения'}.get(kind)
        if not title:
            return await c.answer('Неизвестный журнал')
        if kind == 'actions':
            items = db.recent_actions(9, offset, uid)
        elif kind == 'purchases':
            items = db.recent_purchases(9, offset, uid)
        elif kind == 'payments':
            items = db.recent_orders(9, offset, uid)
        else:
            if uid is None:
                return await c.answer('Выберите пользователя')
            items = db.messages(uid, offset + 9)[offset:]
        text = [f'<b>{title}</b> · страница {page+1}', 'Время: UTC', '']
        rows = []
        for item in items[:8]:
            when = item['created_at'][:19].replace('T', ' ')
            text.append(f'{when} · ID <code>{item["telegram_id"]}</code>')
            if kind == 'actions':
                text.append(escape(item['action_type']) + ': ' + escape((item['details'] or '')[:160]))
            elif kind == 'purchases':
                text.append(f'#{item["id"]} · {escape(item["name"][:70])} · {item["price"]:.2f} ₽')
            elif kind == 'payments':
                text.append(f'{item["amount_cents"]/100:.2f} ₽ · {escape(item["status"])}' + (' · ТЕСТ' if item['is_test'] else ''))
                text.append(f'<code>{item["order_id"]}</code>')
                if item['payment_id']:
                    rows.append([Button(text=f'🔄 Проверить {item["order_id"][:8]}', callback_data='adm:paycheck:' + item['order_id'])])
            else:
                text.append(escape((item['text'] or f'[{item["content_type"]}]')[:180]))
            text.append('')
        if not items:
            text.append('Записей пока нет.')
        prefix = f'adm:ulog:{kind}:{uid}' if uid is not None else f'adm:log:{kind}'
        nav = []
        if page:
            nav.append(Button(text='◀️', callback_data=f'{prefix}:{page-1}'))
        if len(items) > 8:
            nav.append(Button(text='▶️', callback_data=f'{prefix}:{page+1}'))
        if nav:
            rows.append(nav)
        if uid is not None:
            rows.append([Button(text='К пользователю', callback_data=f'adm:user:{uid}')])
        rows.append(back())
        await c.message.edit_text('\n'.join(text), reply_markup=kb(rows))
        await c.answer()

    @router.callback_query(F.data.startswith('adm:paycheck:'))
    async def admin_check(c):
        if not await allowed(c):
            return
        order = db.get_order(c.data.rsplit(':', 1)[1])
        if not order or not order['payment_id']:
            return await c.answer('Счёт пока не создан', show_alert=True)
        await c.answer('Проверяем…')
        from rollypay import RollyPayError
        try:
            result = await refresh_order(order)
            await c.message.answer('Статус: ' + result['status'] + (' · ТЕСТ' if result['is_test'] else ''))
        except (RollyPayError, ValueError):
            await c.message.answer('Проверка временно недоступна. Повторите позже.')
