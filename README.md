# FastConnect SpeedTest v0.3

Интерактивная консольная утилита диагностики VPN-нод.

## Запуск одной командой

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/main/run.sh)
```

Enter выбирает полный тест: все ноды, прямое подключение (DIRECT), три замера, загрузка 10 МБ, отдача 20 МБ, таймаут 15 секунд. Введите ссылку подписки скрытым вводом один раз за сеанс.

- Полный тест: стандартный тест всех нод.
- Быстрый тест: один замер на направление для всех нод.
- Прямое подключение (DIRECT): только канал VPS, без подписки и скачивания Mihomo.
- Пользовательский тест: выбор нод по номерам через запятую (Enter = все), размеры, число раундов, таймаут, включение проверки прямого подключения. Не меняет стандартные профили.
- История тестирования: просмотр предыдущих стандартно названных CSV в текущем каталоге.
- Выход: завершение программы.

## CLI

```bash
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/main/run.sh) --rounds 1
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/main/run.sh) --direct-only
bash <(curl -fsSL https://raw.githubusercontent.com/mrslaveg/fastconnect-speedtest/main/run.sh) --filter Austria --timeout 30
```

Поддерживаются прежние --rounds, --download-mb, --upload-mb, --output, --proxy-port, --api-port, --mihomo и новые --direct-only, --filter (подстрока имени), --timeout, --no-baseline, --menu.

## Отчёты

Уникальный CSV с именем хоста и временем UTC, рядом CSV отдельных измерений с суффиксом _measurements. Итоговая таблица сортируется по скорости загрузки. Завершённые ноды сохраняются после каждой ноды, отдельные замеры — после каждого запроса. При явном --output файл может быть заменён.

## Требования и безопасность

Linux AMD64/ARM64, Bash, curl, Python 3, PyYAML, gzip. При необходимости загрузчик устанавливает системные пакеты apt/dnf (root/sudo). Mihomo загружается только при VPN-тесте из официального MetaCubeX GitHub Release, SHA256 сверяется с digest GitHub. При отсутствии digest загрузка прерывается. Порты 17890/19090 должны быть свободны, слушатели только localhost. Системные службы, маршрутизация и firewall не перенастраиваются. Используйте доверенную полную Mihomo YAML-подписку с inline proxies. Не публикуйте приватные CSV и подписки.

DIRECT не исключает уже существующий системный VPN или прозрачный прокси. Измерения через Cloudflare зависят от маршрута, нагрузки и размера передачи; частичный успешный Download от 1 MB учитывается как в v0.2. Номинальный трафик полного теста — 90 МБ на ноду и прямое подключение без накладных расходов.

## Тесты

```bash
python3 -m unittest -v test_speedtest.py
bash -n run.sh
bash -n mihomo.sh
```

Версия v0.2 доступна в истории Git (коммит `03b397361720294c41d66574f30e756d06cd2ab8`). Имена CLI-параметров и поля CSV сохранены на английском для совместимости.
