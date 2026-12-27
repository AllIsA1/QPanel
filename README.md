# QPanel

Форк [YPtun Panel](https://github.com/yanisplugg/yptun) — мультипротокольная VPN-панель:
Xray и sing-box (VLESS/Reality/XHTTP, Hysteria2, TUIC, WireGuard, AmneziaWG),
узлы, группы, подписки, донат-счётчики, биллинг.

## Установка одной командой

Нужны Debian/Ubuntu с systemd, x64 или arm64. Docker не требуется.
Скрипт сам спросит адрес панели, порт, логин и пароль — Enter принимает дефолты.

```sh
curl -fsSL https://raw.githubusercontent.com/AllIsA1/QPanel/main/install.sh | sudo bash
```

| Вопрос | По умолчанию |
|--------|--------------|
| Адрес панели (IP или домен) | `0.0.0.0` |
| Порт панели | `8081` |
| Логин администратора | `admin` |
| Пароль администратора | `admin` |

Установщик клонирует репозиторий в `/opt/qpanel`, создаёт venv, генерирует
секреты в `/etc/qpanel/panel.env`, создаёт админа и поднимает сервис
`qpanel.service` с автоперезапуском. База — `/srv/qpanel/panel.db`.

## Обновление

Кнопка **«Обновить»** на странице **«Обзор»** в админке: панель пишет запрос,
хост-апдейтер (`qpanel-updater.service`) делает `git pull`, обновляет
зависимости и перезапускает сервис. Лог — `/var/log/qpanel-update.log`.
Вручную:

```sh
cd /opt/qpanel && git pull && venv/bin/pip install -r requirements.txt && systemctl restart qpanel
```

Синхронизация с апстримом YPtun:

```sh
cd /opt/qpanel && git fetch upstream && git merge upstream/main
```

## Структура

- `app/` — панель (FastAPI + SQLite), `agent/` — агент узла.
- `install.sh` — установка одной командой.
