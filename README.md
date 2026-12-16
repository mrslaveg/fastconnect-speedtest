# FastConnect SpeedTest v0.3-dev

Интерактивная консольная утилита диагностики VPN-нод. Это тестовая ветка; стабильная v0.2 остаётся в main.

## Запуск тестовой версии

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/develop/v0.3/run.sh)
```

Enter выбирает Full: все ноды, DIRECT baseline, три замера, Download 10 MB, Upload 20 MB, таймаут 15 секунд. Введите ссылку подписки скрытым вводом один раз за сеанс.

- Full: стандартный тест всех нод.
- Quick: один замер на направление для всех нод.
- DIRECT: только канал VPS, без подписки и скачивания Mihomo.
- Custom: выбор нод по номерам через запятую (Enter = все), размеры, число раундов, таймаут, включение baseline. Не меняет Full/Quick.
- History: просмотр предыдущих стандартно названных CSV в текущем каталоге.
- Exit: выход.

## CLI

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/develop/v0.3/run.sh) --rounds 1
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/develop/v0.3/run.sh) --direct-only
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/develop/v0.3/run.sh) --filter Austria --timeout 30
```

Поддерживаются прежние --rounds, --download-mb, --upload-mb, --output, --proxy-port, --api-port, --mihomo и новые --direct-only, --filter (подстрока имени), --timeout, --no-baseline, --menu.

## Отчёты

Уникальный CSV с hostname и UTC timestamp, рядом CSV отдельных измерений с суффиксом _measurements. Итоговая таблица сортируется по Download. Завершённые ноды сохраняются после каждой ноды, отдельные замеры — после каждого запроса. При явном --output файл может быть заменён.

## Требования и безопасность

Linux AMD64/ARM64, Bash, curl, Python 3, PyYAML, gzip. При необходимости загрузчик устанавливает системные пакеты apt/dnf (root/sudo). Mihomo загружается только при VPN-тесте из официального MetaCubeX GitHub Release, SHA256 сверяется с digest GitHub. При отсутствии digest загрузка прерывается. Порты 17890/19090 должны быть свободны, слушатели только localhost. Системные службы, маршрутизация и firewall не перенастраиваются. Используйте доверенную полную Mihomo YAML-подписку с inline proxies. Не публикуйте приватные CSV и подписки.

DIRECT не исключает уже существующий системный VPN или прозрачный прокси. Измерения через Cloudflare зависят от маршрута, нагрузки и размера передачи; частичный успешный Download от 1 MB учитывается как в v0.2. Номинальный трафик Full — 90 MB на ноду и baseline без накладных расходов.

## Тесты

```bash
python3 -m unittest -v test_speedtest.py
bash -n run.sh mihomo.sh
```
