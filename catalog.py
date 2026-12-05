"""One-time product import; restarting never overwrites admin edits or deletes."""
import logging

from goods import GoodsStore

CATEGORIES = {
    'detective': ('🕵️ Цифровые расследования', 'Интерактивные дела: ссылка на сайт и код доступа после покупки.'),
    'witcher': ('🐺 Ведьмак • книги', 'Русскоязычные материалы для настольной ролевой игры.'),
    'dnd_books': ('📚 D&D • книги', 'Основные книги, справочники и комплекты PDF на русском языке.'),
    'dnd_starter': ('🧭 D&D • стартовый набор', 'Правила, персонажи, приключение и материалы для начала игры.'),
    'models': ('🛠 НРИ • 3D-печать', 'Цифровые модели для самостоятельной 3D-печати. Физические изделия не отправляются.'),
    'originals': ('✒️ Oracle • авторские материалы', 'Приключения и игровые инструменты, созданные для магазина Oracle.'),
}
LEGACY_DEMOS = (
    'Дело №01: Последний звонок', 'Дело №02: Тайна квартиры 407', 'Дело №03: Исчезновение куратора',
    'Генератор персонажа для D&D 5e', 'Ведьмак — Том Хаоса', '100 ваншотов для НРИ',
    'Набор карт для виртуальных настолок', 'Генератор имён и сюжетных зацепок',
    'Легальный игровой ключ', 'Набор цифровых детективных загадок',
)


def import_catalog(db):
    from database import now
    store = GoodsStore()
    with db.connect() as c:
        c.executescript('''
            CREATE TABLE IF NOT EXISTS catalog_imports(
                sku TEXT PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES products(id), imported_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS catalog_migrations(name TEXT PRIMARY KEY, applied_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS catalog_categories(
                category_key TEXT PRIMARY KEY, category_id INTEGER NOT NULL REFERENCES categories(id)
            );
        ''')
        c.execute('BEGIN IMMEDIATE')
        categories = {}
        for index, (key, (name, description)) in enumerate(CATEGORIES.items(), 1):
            mapped = c.execute('SELECT category_id FROM catalog_categories WHERE category_key=?', (key,)).fetchone()
            if mapped:
                categories[key] = mapped[0]
                continue
            c.execute('INSERT OR IGNORE INTO categories(name,description,sort_order,created_at) VALUES(?,?,?,?)',
                      (name, description, index, now()))
            categories[key] = c.execute('SELECT id FROM categories WHERE name=?', (name,)).fetchone()[0]
            c.execute('INSERT INTO catalog_categories VALUES(?,?)', (key, categories[key]))
        if not c.execute("SELECT 1 FROM catalog_migrations WHERE name='real_catalog_v2'").fetchone():
            placeholders = ','.join('?' for _ in LEGACY_DEMOS)
            c.execute(f'''UPDATE products SET deleted=1,active=0,updated_at=?
                WHERE name IN ({placeholders}) AND COALESCE(delivery_value,'')=''
                AND NOT EXISTS(SELECT 1 FROM purchases WHERE product_id=products.id)''', (now(), *LEGACY_DEMOS))
            legacy_categories = ('🕵️ Онлайн-квесты','🎲 НРИ','🎨 Творчество','🎮 Игры и DLC','🧩 Пазлы и головоломки')
            for name in legacy_categories:
                c.execute('''UPDATE categories SET active=0 WHERE name=?
                    AND NOT EXISTS(SELECT 1 FROM products WHERE category_id=categories.id AND deleted=0)''', (name,))
            c.execute('INSERT INTO catalog_migrations VALUES(?,?)', ('real_catalog_v2', now()))
        for product in store.manifest.get('products', []):
            sku = product['sku']
            if c.execute('SELECT 1 FROM catalog_imports WHERE sku=?', (sku,)).fetchone():
                continue
            price = product['price']
            if type(price) is not int or not 200 <= price <= 2000 or price % 50:
                raise ValueError('Catalog prices must be round and between 200 and 2000 RUB')
            if not store.ready(sku, verify_hash=True):
                logging.getLogger(__name__).warning('Goods missing or invalid for SKU %s; product not imported', sku)
                continue
            delivery = store.delivery(sku)
            dtype = 'link' if delivery.get('text') else 'file'
            # Keep codes and URLs for purchased content out of the public source repository.
            value = delivery['text'] if dtype == 'link' else 'local:' + sku
            cur = c.execute('''INSERT INTO products(category_id,name,description,price,delivery_type,delivery_value,active,created_at,updated_at)
                VALUES(?,?,?,?,?,?,1,?,?)''',
                (categories[product['category']], product['name'], product['description'], price, dtype, value, now(), now()))
            c.execute('INSERT INTO catalog_imports VALUES(?,?,?)', (sku, cur.lastrowid, now()))
