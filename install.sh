#!/usr/bin/env bash
# QPanel — установка одной командой, без Docker и без клиента YPtun.
#
#   curl -fsSL https://raw.githubusercontent.com/AllIsA1/QPanel/main/install.sh | sudo bash
#
# Скрипт сам спросит адрес панели, порт, логин и пароль — Enter принимает дефолты.
# Вывод установки (pip и пр.) — в /tmp/qpanel-install.log, на экране только прогресс.
set -euo pipefail
LOG=/tmp/qpanel-install.log
: > "$LOG"
trap "echo \"=== $(date -Is) ПРЕРВАНО/ВЫХОД rc=$? строка=$LINENO ===\" >> $LOG" EXIT

# Запуск через curl|bash: скачиваем себя в первый доступный каталог и выполняем.
if [[ -z "${QPANEL_BOOTSTRAP:-}" && ! -f "${BASH_SOURCE[0]:-}" ]]; then
  export QPANEL_BOOTSTRAP=1
  URL="https://raw.githubusercontent.com/AllIsA1/QPanel/main/install.sh?t=$(date +%s)"
  for DL in /tmp/qpanel-install.sh /dev/shm/qpanel-install.sh /var/tmp/qpanel-install.sh "$HOME/.qpanel-install.sh"; do
    echo "[install] качаю себя на $DL …"
    if curl -fsSL --retry 2 -o "$DL" "$URL" 2>/dev/null; then
      echo "[install] запускаю $(wc -l < "$DL") строк"
      exec bash "$DL"
    fi
    echo "[install] не вышло ($DL), пробую следующее"
  done
  echo "[install] ни один каталог не подошёл — запускаю потоком"
  curl -fsSL --retry 3 "$URL" | bash
  exit $?
fi

BRANCH="main"; DIR="/opt/qpanel"
REPO="https://github.com/AllIsA1/QPanel.git"
echo "=== $(date -Is) Старт установки ===" >> "$LOG"

# ---------- прогресс-бар ----------
exec 3>&1
if [[ -w /dev/tty ]]; then exec 3>/dev/tty; fi
BAR_W=40
PREV=0; TICK_PID=""

draw() { # draw ПРОЦЕНТЫ ПОДПИСЬ
  local p=$1 label=$2 filled bar pad i
  (( p > 100 )) && p=100
  filled=$(( BAR_W * p / 100 ))
  bar=""; for ((i=0;i<filled;i++)); do bar+="█"; done
  pad=""; for ((i=filled;i<BAR_W;i++)); do pad+="░"; done
  printf "\r[%s%s] %3d%% %s\033[K" "$bar" "$pad" "$p" "$label" >&3
}

tick() { # tick ДОСТИЖЕНИЕ ПОДПИСЬ — фоновое плавное движение до достижения
  local cap=$1 label=$2
  ( local c=$PREV
    while (( c < cap )); do
      c=$((c + 1)); draw "$c" "$label"
      sleep 0.12
    done ) &
  TICK_PID=$!
}

fail() { # fail ЭТАП — показать ошибку и выйти
  echo; echo "ОШИБКА на этапе: $1" >&3
  echo "Подробности: $LOG" >&3
  [[ -s $LOG ]] && tail -25 "$LOG" >&3
  exit 1
}

step() { # step ПРОЦЕНТЫ ПОДПИСЬ КОМАНДА... — вывод команд только в лог
  local p=$1 label=$2; shift 2
  echo "=== $(date -Is) ШАГ: $label ===" >> "$LOG"
  tick "$(( p > 2 ? p - 2 : 0 ))" "$label"
  set +e
  "$@" >>"$LOG" 2>&1
  local rc=$?
  echo "=== $(date -Is) ИТОГ: rc=$rc ===" >> "$LOG"
  set -e
  wait "$TICK_PID" 2>/dev/null || true
  if (( rc != 0 )); then fail "$label"; fi
  PREV=$p; draw "$p" "$label"
}
# ----------------------------------

ask() { # ask ПЕРЕМЕННАЯ "подсказка" [по умолчанию]
  local __v="$1" __p="$2" __d="${3:-}" __a=""
  if [[ -r /dev/tty ]]; then read -r -p "$__p" __a </dev/tty; else read -r -p "$__p" __a; fi
  [[ -n "$__a" ]] || __a="$__d"
  printf -v "$__v" '%s' "$__a"
}

[[ $EUID == 0 ]] || { echo "Запустите от root: sudo bash …" >&2; exit 1; }
. /etc/os-release
[[ "${ID:-}" == debian || "${ID:-}" == ubuntu ]] || { echo "Требуется Debian или Ubuntu" >&2; exit 1; }

ask HOST "Адрес панели (IP или домен) [0.0.0.0]: " "0.0.0.0"
ask PORT "Порт панели [8081]: " "8081"
ask ADMIN_USER "Логин администратора [admin]: " "admin"
if [[ -r /dev/tty ]]; then read -r -s -p "Пароль администратора [admin]: " ADMIN_PASS </dev/tty; else read -r -s -p "Пароль администратора [admin]: " ADMIN_PASS; fi
echo
[[ -n "$ADMIN_PASS" ]] || ADMIN_PASS="admin"
[[ "$PORT" =~ ^[0-9]{1,5}$ ]] && (( PORT >= 1 && PORT <= 65535 )) || { echo "Некорректный порт: $PORT" >&2; exit 1; }

URL="http://$HOST"
[[ "$PORT" != "80" ]] && URL="$URL:$PORT"

export DEBIAN_FRONTEND=noninteractive

step 45 "Проверка зависимостей…" bash -c '
  need=0
  command -v python3 >/dev/null || need=1
  # --help проходит и без ensurepip, поэтому проверяем реальным созданием venv
  rm -rf /tmp/qpanel-venv-test
  python3 -m venv /tmp/qpanel-venv-test >/dev/null 2>&1 || need=1
  rm -rf /tmp/qpanel-venv-test
  if [[ $need == 1 ]]; then
    apt-get update -qq -o Acquire::ForceIPv4=true || apt-get update -qq
    apt-get install -y -qq python3 python3-venv
  fi
'

step 55 "Загрузка QPanel…" bash -c "
  rm -rf '$DIR.new' '$DIR' /tmp/qpanel.tar.gz
  mkdir -p '$DIR.new'
  # IPv4 принудительно (битый IPv6 = зависание коннекта), таймауты, два зеркала
  timeout 120 curl -4 -fsSL --connect-timeout 15 --max-time 110 --retry 2 \
    'https://codeload.github.com/AllIsA1/QPanel/tar.gz/refs/heads/$BRANCH' -o /tmp/qpanel.tar.gz \
  || timeout 120 curl -4 -fsSL --connect-timeout 15 --max-time 110 --retry 2 \
    'https://github.com/AllIsA1/QPanel/archive/refs/heads/$BRANCH.tar.gz' -o /tmp/qpanel.tar.gz
  tar xzf /tmp/qpanel.tar.gz -C '$DIR.new' --strip-components=1
  mv '$DIR.new' '$DIR'
"

step 80 "Установка Python-пакетов…" bash -c "
  echo \"[\$(date +%T)] venv\"
  [[ -x '$DIR/venv/bin/pip' ]] || { rm -rf '$DIR/venv'; python3 -m venv '$DIR/venv'; }
  echo \"[\$(date +%T)] pip start\"
  '$DIR/venv/bin/pip' install --retries 2 --timeout 30 --progress-bar off -r '$DIR/requirements.txt' \
    || '$DIR/venv/bin/pip' install --retries 2 --timeout 30 --progress-bar off -i https://mirror.yandex.ru/pypi/simple --trusted-host mirror.yandex.ru -r '$DIR/requirements.txt'
  echo \"[\$(date +%T)] pip done\"
"

step 90 "Настройка…" bash -c "
  echo \"[\$(date +%T)] каталоги и env\"
  install -d -m 700 /etc/qpanel /srv/qpanel/data /srv/qpanel/artifacts
  if [[ ! -f /etc/qpanel/panel.env ]]; then
    secret() { od -An -N48 -tx1 /dev/urandom | tr -d ' \n'; }
    ( umask 077; printf 'PANEL_SECRET=%s\nPANEL_SESSION_SECRET=%s\nPANEL_PUBLIC_URL=%s\nPANEL_DB=/srv/qpanel/panel.db\nQPANEL_UPDATE_FILE=/srv/qpanel/update.request\n' \
      \"\$(secret)\" \"\$(secret)\" '$URL' > /etc/qpanel/panel.env )
  fi
  echo \"[\$(date +%T)] администратор\"
  cd '$DIR' && PANEL_DB=/srv/qpanel/panel.db PANEL_ADMIN_PASSWORD='$ADMIN_PASS' '$DIR/venv/bin/python' -m app.cli create-admin '$ADMIN_USER' 2>&1 || true
  if '$DIR/venv/bin/python' -c \"import sqlite3,sys; sys.exit(0 if sqlite3.connect('/srv/qpanel/panel.db').execute('SELECT 1 FROM admins WHERE login=?',('$ADMIN_USER',)).fetchone() else 1)\" 2>/dev/null; then
    echo \"[\$(date +%T)] админ '$ADMIN_USER' создан\"
  else
    echo \"[\$(date +%T)] ОШИБКА: админ '$ADMIN_USER' не создан — см. лог выше\" >&2
  fi
"

step 96 "Запуск сервиса…" bash <<QEOF
cat > /etc/systemd/system/qpanel.service <<EOS
[Unit]
Description=QPanel
After=network.target

[Service]
WorkingDirectory=$DIR
EnvironmentFile=/etc/qpanel/panel.env
ExecStart=$DIR/venv/bin/uvicorn app.web:get_app --factory --host 0.0.0.0 --port $PORT --proxy-headers
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOS
cat > /usr/local/bin/qpanel-update.sh <<'UPD'
#!/usr/bin/env bash
# Обновление из GitHub Releases. Код панели: /opt/qpanel, маркер: /srv/qpanel/update.request.
set -u
API="https://api.github.com/repos/AllIsA1/QPanel/releases/latest"
CODE=/opt/qpanel
MARKER=/srv/qpanel/update.request
ver() { sed 's/^v//' <<<"\$1"; }
newer() { # newer A B — A новее B?
  [[ "\$1" == "\$2" ]] && return 1
  [[ "\$(printf '%s\n%s\n' "\$(ver "\$1")" "\$(ver "\$2")" | sort -V | tail -1)" == "\$(ver "\$1")" ]]
}
while sleep 5; do
  [[ -f \$MARKER ]] || continue
  rm -f \$MARKER
  {
    echo "== \$(date -Is) обновление запрошено =="
    tag=\$(curl -fsSL --retry 2 "\$API" | grep -o '"tag_name": *"[^"]*"' | head -1 | cut -d'"' -f4)
    [[ -z "\$tag" ]] && tag=\$(curl -fsSL "https://github.com/AllIsA1/QPanel/releases.atom" | grep -o 'Repository/[0-9]*/[^<]*' | head -1 | sed 's|Repository/[0-9]*/||')
    cur=\$(cat \$CODE/VERSION 2>/dev/null || echo 0.0.0)
    echo "установлено: \$cur, последний релиз: \${tag:-?}"
    if [[ -z "\$tag" ]]; then echo "GitHub недоступен — пропуск"; exit 0; fi
    if ! newer "\$tag" "\$cur"; then echo "нет новой версии — пропуск"; exit 0; fi
    tmp=\$(mktemp -d)
    if ! curl -fsSL "https://github.com/AllIsA1/QPanel/archive/refs/tags/\$tag.tar.gz" | tar xz -C "\$tmp"; then
      echo "ошибка скачивания \$tag"; rm -rf "\$tmp"; exit 1
    fi
    src="\$tmp/QPanel-\$(ver "\$tag")"
    cp -a "\$src"/. "\$CODE"/
    rm -rf "\$tmp"
    cd "\$CODE" && venv/bin/pip install --quiet -r requirements.txt
    systemctl restart qpanel.service
    echo "== установлено \$tag, панель перезапущена =="
  } >>/var/log/qpanel-update.log 2>&1
done
UPD
chmod +x /usr/local/bin/qpanel-update.sh
cat > /etc/systemd/system/qpanel-updater.service <<'UPDS'
[Unit]
Description=QPanel updater
After=network.target

[Service]
ExecStart=/usr/local/bin/qpanel-update.sh
Restart=always

[Install]
WantedBy=multi-user.target
UPDS
systemctl daemon-reload
systemctl enable qpanel-updater.service qpanel.service
systemctl start --no-block qpanel-updater.service
systemctl start --no-block qpanel.service
sleep 2
systemctl is-active --quiet qpanel.service && echo "qpanel.service активен" || systemctl status qpanel.service --no-pager -l | tail -15
QEOF

draw 100 "Готово"
echo
echo "QPanel запущен: $URL/admin/"
echo "Логин: $ADMIN_USER"
echo "Пароль: $ADMIN_PASS"
echo "Обновление: кнопка «Обновить» на странице «Обзор»"
echo "Синхронизация с YPtun: cd /opt/qpanel && curl -fsSL https://codeload.github.com/yanisplugg/yptun/tar.gz/refs/heads/main | tar xz --strip-components=1"
