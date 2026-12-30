# AGENTS.md — заметки для агента

## Проект
QPanel — форк YPtun Panel (апстрим: github.com/yanisplugg/yptun, в локальном репо — remote `upstream`).
Облегчённая версия: только панель (`app/`) и агент (`agent/`), без Docker и без YPtun-клиента.

## Git и релизы
- Рабочая копия: `/home/alex/QPanel`, ветка `main`.
- Identity: `AllIsA1 <allisa1@users.noreply.github.com>`; `origin` = github.com/AllIsA1/QPanel.
- Версия — единственный источник правды `VERSION`; релиз = тег `vX.Y.Z` + `gh release create`.
- Слияния апстрима: сохранять наши фичи, не заменять их кодом апстрима;
  конфликты руками в `app/extra.py` и `app/protocols.py`.

## Деплой на сервере (85.193.92.78)
- Код: `/opt/qpanel` (git clone ветки main), venv `/opt/qpanel/venv`.
- Данные: `/srv/qpanel` (`panel.db`, `artifacts/`, маркер `update.request`), конфиг `/etc/qpanel/panel.env`.
- systemd: `qpanel.service` (uvicorn `app.web:get_app`) и `qpanel-updater.service`
  (`/usr/local/bin/qpanel-update.sh`: ждёт маркер, ставит новый тег из GitHub Releases;
  при лимите API фолбэк на atom-ленту `releases.atom`).
- Кнопка «Обновить панель» на «Обзоре»: панель сама ставит последний тег через detached
  `app/host_update.py` (скачать архив → перезаписать файлы → pip install → systemctl restart).

## Локальная разработка
- venv: `/tmp/opencode/qpanel-venv` (requirements установлены).
- Смоук: `/tmp/opencode/qpanel-venv/bin/python -c "import sys; sys.path.insert(0,'.'); from app.web import create_app; create_app('/tmp/x.db')"`.

## Грабли
- Агент-рецепты (`agent/recipes.py`) — источник правды о серверных параметрах; панельные ссылки
  (`app/protocols.py`) должны зеркалить их дефолты. Пример (VLESS): TCP+REALITY без явных параметров
  → `flow=xtls-rprx-vision`, `sni=www.microsoft.com` (иначе клиенты молча рвут соединение).
- Любое исправление — с bump `VERSION` и тегом.