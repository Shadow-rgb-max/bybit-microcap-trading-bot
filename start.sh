#!/usr/bin/env bash
# Запуск и мониторинг бота «Пережатая толпа» + веб-интерфейс (Next.js)
# Использование:
#   chmod +x start.sh
#   ./start.sh          — старт обоих процессов с автоперезапуском
#   ./start.sh bot      — только Python-бот
#   ./start.sh web      — только Next.js
#   ./start.sh stop     — остановить всё
#   ./start.sh status   — статус
#   ./start.sh logs     — хвост логов
#   ./start.sh build    — npm run build (для production)
#   ./start.sh follow   — live-логи

set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
BOT_DIR="$ROOT/bot"
LOG_DIR="$ROOT/logs"
PID_DIR="$ROOT/run"
BOT_PID="$PID_DIR/bot.pid"
WEB_PID="$PID_DIR/web.pid"
BOT_LOG="$LOG_DIR/bot.log"
WEB_LOG="$LOG_DIR/web.log"

mkdir -p "$LOG_DIR" "$PID_DIR"

RED='\033[0;31m'
GREEN='\033[0;32m'
YEL='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[$(date '+%H:%M:%S')]${NC} $*"; }
warn() { echo -e "${YEL}[$(date '+%H:%M:%S')]${NC} $*"; }
err()  { echo -e "${RED}[$(date '+%H:%M:%S')]${NC} $*"; }

is_running() {
  local pidfile="$1"
  if [[ -f "$pidfile" ]]; then
    local pid
    pid=$(cat "$pidfile" 2>/dev/null || true)
    if [[ -n "${pid:-}" ]] && kill -0 "$pid" 2>/dev/null; then
      return 0
    fi
  fi
  return 1
}

# Валидная production-сборка: есть .next/BUILD_ID
has_prod_build() {
  [[ -f "$ROOT/.next/BUILD_ID" ]]
}

stop_one() {
  local name="$1" pidfile="$2"
  if is_running "$pidfile"; then
    local pid
    pid=$(cat "$pidfile")
    log "Останавливаю $name (pid $pid)…"
    # убиваем дерево процессов supervisor'а
    pkill -P "$pid" 2>/dev/null || true
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.25
    done
    if kill -0 "$pid" 2>/dev/null; then
      warn "Принудительно убиваю $name…"
      pkill -9 -P "$pid" 2>/dev/null || true
      kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$pidfile"
    log "$name остановлен"
  else
    rm -f "$pidfile"
    warn "$name не был запущен"
  fi
}

start_bot() {
  if is_running "$BOT_PID"; then
    warn "Бот уже запущен (pid $(cat "$BOT_PID"))"
    return 0
  fi
  log "Запуск Python-бота…"
  (
    cd "$BOT_DIR"
    while true; do
      echo "===== bot start $(date -Iseconds) =====" >> "$BOT_LOG"
      python3 -u main.py >> "$BOT_LOG" 2>&1 || true
      echo "===== bot exit $? at $(date -Iseconds), restart in 5s =====" >> "$BOT_LOG"
      sleep 5
    done
  ) &
  echo $! > "$BOT_PID"
  sleep 1
  if is_running "$BOT_PID"; then
    log "Бот запущен (supervisor pid $(cat "$BOT_PID")), лог: $BOT_LOG"
  else
    err "Не удалось запустить бота — смотри $BOT_LOG"
    return 1
  fi
}

start_web() {
  if is_running "$WEB_PID"; then
    warn "Web уже запущен (pid $(cat "$WEB_PID"))"
    return 0
  fi
  log "Запуск Next.js…"
  (
    cd "$ROOT"
    if [[ ! -d node_modules ]]; then
      echo "===== npm install $(date -Iseconds) =====" >> "$WEB_LOG"
      npm install >> "$WEB_LOG" 2>&1 || true
    fi
    while true; do
      echo "===== web start $(date -Iseconds) =====" >> "$WEB_LOG"
      if has_prod_build; then
        echo "mode: production (next start)" >> "$WEB_LOG"
        npm run start >> "$WEB_LOG" 2>&1 || true
      else
        echo "mode: development (next dev) — нет .next/BUILD_ID" >> "$WEB_LOG"
        npm run dev >> "$WEB_LOG" 2>&1 || true
      fi
      echo "===== web exit $? at $(date -Iseconds), restart in 5s =====" >> "$WEB_LOG"
      sleep 5
    done
  ) &
  echo $! > "$WEB_PID"
  sleep 2
  if is_running "$WEB_PID"; then
    log "Web запущен (supervisor pid $(cat "$WEB_PID")), лог: $WEB_LOG"
    if has_prod_build; then
      log "Режим: production | http://localhost:3000"
    else
      log "Режим: development (dev) | http://localhost:3000"
      warn "Для production: ./start.sh build && ./start.sh restart"
    fi
  else
    err "Не удалось запустить web — смотри $WEB_LOG"
    return 1
  fi
}

do_build() {
  log "Сборка Next.js (npm run build)…"
  cd "$ROOT"
  if [[ ! -d node_modules ]]; then
    npm install
  fi
  npm run build
  if has_prod_build; then
    log "Сборка OK (.next/BUILD_ID есть)"
  else
    err "Сборка завершилась, но BUILD_ID не найден"
    return 1
  fi
}

status() {
  echo "=== Статус ==="
  if is_running "$BOT_PID"; then
    echo -e "  Бот:  ${GREEN}RUNNING${NC}  pid=$(cat "$BOT_PID")  log=$BOT_LOG"
  else
    echo -e "  Бот:  ${RED}STOPPED${NC}"
  fi
  if is_running "$WEB_PID"; then
    echo -e "  Web:  ${GREEN}RUNNING${NC}  pid=$(cat "$WEB_PID")  log=$WEB_LOG"
    if has_prod_build; then
      echo "  Web mode: production"
    else
      echo "  Web mode: development (нет .next/BUILD_ID)"
    fi
  else
    echo -e "  Web:  ${RED}STOPPED${NC}"
  fi
}

cmd="${1:-all}"

case "$cmd" in
  all|start)
    start_bot
    start_web
    status
    ;;
  bot)
    start_bot
    status
    ;;
  web)
    start_web
    status
    ;;
  stop)
    stop_one "bot" "$BOT_PID"
    stop_one "web" "$WEB_PID"
    status
    ;;
  restart)
    stop_one "bot" "$BOT_PID"
    stop_one "web" "$WEB_PID"
    start_bot
    start_web
    status
    ;;
  build)
    do_build
    ;;
  status)
    status
    ;;
  logs)
    echo "=== bot.log (last 40) ==="
    tail -n 40 "$BOT_LOG" 2>/dev/null || echo "(пусто)"
    echo ""
    echo "=== web.log (last 40) ==="
    tail -n 40 "$WEB_LOG" 2>/dev/null || echo "(пусто)"
    ;;
  follow|tail)
    tail -F "$BOT_LOG" "$WEB_LOG"
    ;;
  *)
    echo "Использование: $0 {start|bot|web|stop|restart|build|status|logs|follow}"
    exit 1
    ;;
esac
