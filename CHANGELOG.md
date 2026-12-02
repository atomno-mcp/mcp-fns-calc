# Changelog

Формат — [Keep a Changelog](https://keepachangelog.com/ru/1.0.0/),
версионирование — [SemVer](https://semver.org/lang/ru/).

## [0.1.9] — 2026-12-02

### Fixed

- `calc_vat` начисляет и выделяет НДС по основной ставке 22% с 1 января 2026 года. Ранее поддерживаемые явно заданные ставки сохранены.
- Сумма без налога и НДС сходятся с итогом после округления до копеек.
- Для расчёта без ставки или без указания состава суммы инструмент просит уточнение. Встроенный `get_rates` показывает дату перехода и ссылку на ФНС.
- Описание серверного справочника поясняет смысл `fetched_at` и границы фильтра по видам ставок.

## [0.1.8] — 2026-11-23

### Fixed

- Обновлён публичный адрес автора пакета.

## [0.1.7] — 2026-09-02

### Added

- В ответе `check_disqualified` — источник реестра, точное время нашего обращения и отдельно дата самого реестра (если он её не публикует, так и написано; сегодняшнюю дату вместо даты реестра не подставляем) плюс оговорка про однофамильца, когда есть совпадение. Старые поля не менялись.

## [0.1.6] — 2026-07-15

### Changed
- Расширены docstring'и MCP-тулзов (TDQS/Glama Quality): `calc_penalty`, `calc_vat`,
  `calc_usn`, `get_rates` — when to use, parameters, returns, limitations, examples.

## [0.1.0] — 2026-07-04

### Added
- Офлайн-калькуляторы РФ (без ключа): `calc_vat`, `calc_usn`, `calc_insurance_ip`,
  `calc_ndfl` (прогрессивная шкала 2025+), `calc_patent`, `calc_penalty` — с формулой
  и ссылкой на статью НК РФ, расчёт через `Decimal`.
- `get_rates` — офлайн-снапшот ставок/лимитов (фиксвзносы ИП 2024–2027, шкала НДФЛ,
  лимиты УСН) + опция `fresh` для свежих данных с hosted (тариф Pro).
- Live-проверки через hosted-API (тариф Pro): `check_selfemployed`, `check_ip_status`,
  `check_disqualified`, `check_account_block`, `check_tax_arrears`.
- CLI argparse: `--help`, `--version`, `--transport`, `--host`, `--port`, `--log-level`.
- Дисклеймер и ссылка на первоисточник в каждом ответе.

[0.1.9]: https://github.com/atomno-mcp/mcp-fns-calc/releases/tag/v0.1.9
[0.1.8]: https://github.com/atomno-mcp/mcp-fns-calc/releases/tag/v0.1.8
