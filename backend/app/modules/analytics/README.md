# Аналитика: выгрузка событий и метрик PRD (FR-51)

Модуль отдаёт служебному доступу два файла CSV. Сырые события - `GET /api/v1/admin/export/events.csv`
(без изменений). Рассчитанные продуктовые метрики - `GET /api/v1/admin/export/metrics.csv`
(описано ниже, spec-3).

## Выгрузка метрик

```bash
curl -H "X-Admin-Token: $ADMIN_TOKEN" \
  "https://<хост>/api/v1/admin/export/metrics.csv?from=2026-11-01&to=2026-11-07" \
  -o metrics_2026-11-01_2026-11-07.csv
```

- `from` и `to` - даты `ГГГГ-ММ-ДД`, оба включительно, обязательны. `from` позже `to`, пропущенный
  или неверный параметр - `422 VALIDATION_ERROR`. Будущие даты допустимы.
- Доступ - только заголовок `X-Admin-Token` (значение `ADMIN_TOKEN`). Сессия ведущего не подходит:
  `401 UNAUTHORIZED`. Пустой `ADMIN_TOKEN` выключает `/admin`.
- Ответ: `Content-Type: text/csv; charset=utf-8`,
  `Content-Disposition: attachment; filename="metrics_<from>_<to>.csv"`.
- Расчёт выполняется целиком до ответа. Число SQL-запросов не зависит от числа серий, файл
  побайтно повторяется при неизменных данных.

## Метрики

Реестр `REGISTRY` в `metrics.py` задаёт состав и порядок. Формулы - из PRD («Аналитика» → «Расчёт
метрик»), без изменений. Ниже - источник, дата отнесения (локальная дата по поясу серии), окно и
единица.

| id | Источник | Дата отнесения | Окно наблюдения | Единица |
| :--- | :--- | :--- | :--- | :--- |
| `north_star_on_time` | `items` (due_date, status, done_at), пояс серии | `due_date` | срок прошёл; пункт со сроком сегодня и позже - pending | ratio |
| `items_with_gaps_before_closure` | `analytics_events`: `gap_detected`, `summary_sent` | локальная дата `summary_sent` | нет | ratio |
| `items_without_gaps_at_send` | `summary_sent` (`items_total`, `items_with_open_gaps`) | локальная дата `summary_sent` | нет | ratio |
| `accepted_in_meeting` | `item_events`: первая `SENT`, `REASSIGNED`; `meetings`, `meeting_participants` | локальная дата `meetings.started_at` | встреча разослана | ratio |
| `confirmed_by_link_2wd` | `item_events`: первая `SENT`; `analytics_events`: `link_answered` | локальная дата `sent_at` | 2 рабочих дня | ratio |
| `closure_duration_median` | `analytics_events`: `closure_opened`, `summary_sent` | локальная дата `summary_sent` | нет | seconds |
| `meetings_with_closure` | `analytics_events`: `meeting_started`, `summary_sent`; `meetings` | локальная дата `meeting_started` | идущая встреча - pending | ratio |
| `host_retention_4w` | `analytics_events`: `meeting_started`, `summary_sent` (по `user_id`) | первая встреча ведущего | 28 суток от первой встречи | ratio |
| `reschedules_per_item` | `item_events`: первая `SENT`, `RESCHEDULED`, `UPDATED` с `due_date` в `fields` | локальная дата `sent_at` | 30 суток от `sent_at` | per_item |
| `disputed_after_accept_2wd` | `item_events`: первая `SENT`; `analytics_events`: `link_answered` | локальная дата `meetings.started_at` | 2 рабочих дня от `sent_at` | ratio |

Строки по сериям есть для всех метрик, кроме `host_retention_4w` (ведущий считается на уровне
продукта). Серия попадает в файл, если в одной из метрик у неё `denominator` или `pending` больше
нуля.

Рабочие дни считает `app/core/business_days.py::add_business_days` (пн-пт, без праздников). Окно
«2 рабочих дня» закрыто, когда сегодня позже даты `add_business_days(локальная дата отправки, 2)`.
Окна в сутках (№8, №9) считаются от точного момента. Пункты первой отправки определяются по
минимальному `id` строки `SENT` (строка пишется один раз).

Для журнальных метрик исполнитель на момент отправки берётся так: если у пункта есть строка
`REASSIGNED`, то `data.assignee_from` её первой строки (значение `'None'` означает «исполнителя не
было»); иначе текущий `items.assignee_person_id`.

## Статусы

| status | Когда |
| :--- | :--- |
| `retention_expired` | начало периода старше срока хранения данных (см. ниже); числа пустые |
| `ok` | `denominator` больше 0 |
| `observation_incomplete` | `denominator` равен 0, а `pending` больше 0 |
| `no_data` | `denominator` и `pending` равны 0 |

Деления на ноль нет: при нулевом знаменателе `value` пустой. Для №6 «знаменатель» - число встреч в
медиане.

## Формат CSV

Файл «длинный»: одна строка на метрику и область. Колонки в этом порядке:
`metric_id, scope, series_id, period_from, period_to, numerator, denominator, value, unit, pending, status`.

- Сначала 10 строк `scope=product` в порядке таблицы, затем строки `scope=series` по возрастанию
  `series_id` (как строки), внутри серии - в порядке метрик без `host_retention_4w`.
- Названия серий, имена и e-mail в файле не выводятся, только UUID серии.
- Доли (`ratio`) - от 0 до 1, четыре знака (`0.8333`). Секунды (№6) - один знак (`360.0`). Переносы
  на пункт (№9) - четыре знака. `numerator`, `denominator`, `pending` - целые.
- Пустая ячейка, а не `0`, `NaN` или `null`, если значения нет.
- Проценты и целевые значения PRD (≥ 70%, > 15% и др.) в файл не выводятся: это ориентиры без
  базовой линии.
- Кодировка UTF-8 без BOM, разделитель запятая, перевод строки `\n`, как у `events.csv`.

## Часовой пояс

Момент (timestamptz) относится к дате по `series.timezone` (IANA), как сроки пунктов и рабочие дни.
Если серии уже нет (`series_id` пуст после удаления серии), используется UTC. Такое событие входит
в общий итог, но не в строки серий.

`events.csv` работает иначе: его даты фильтруются по UTC. Это сделано намеренно: метрики
отвечают на вопросы о сроках пунктов и рабочих днях, поэтому используют пояс серии.

## Сроки хранения

Константы живут в `retention.py` и используются и чисткой (`tasks.py`), и метриками.

- `item_events` хранится 365 суток (`YEAR`), чистка в 03:00 UTC. Журнальные метрики №4, №5, №9, №10
  при `from` раньше «сегодня по UTC минус 364 суток» получают `retention_expired`.
- `analytics_events` хранится 730 суток (`ANALYTICS_TTL`). Метрики №2, №3, №6, №7, №8 при `from`
  раньше «сегодня по UTC минус 729 суток» получают `retention_expired`.
- Метрика №1 считается по `items`, её срок свой: пункты живут, пока серия активна и год после
  архивации. Проверка срока для неё не делается.

## Ограничения

- **Метрика №1 и архив.** По периоду, в котором серии архивированы больше года назад, числа №1
  будут неполными: пункты уже удалены, проверки срока нет.
- **REPEATABLE READ не используется.** Все запросы идут в одной транзакции без явного уровня
  изоляции: в тестах фикстура держит внешнюю транзакцию, и `SET TRANSACTION ISOLATION LEVEL` должен
  стоять до первого запроса. Поэтому при параллельной записи числа разных метрик одного
  вызова могут относиться к разным моментам.
- **№7 и удалённые встречи.** `meeting_started` удалённой встречи попадает в знаменатель, но не в
  числитель: `summary_sent` этой встречи теряет `meeting_id` (ON DELETE SET NULL), и связать его
  не с чем. Такая встреча считается незакрытой.
- **Одиннадцатая метрика.** `gap_dismissed` (доля отклонённых подсказок, порог 30%) в этот модуль
  не входит. Её формулу и реестр добавляет задача по нейросети (блок 2 «Поиск размытых
  формулировок»); для неё нужна одна строка в `REGISTRY` и один тест.
