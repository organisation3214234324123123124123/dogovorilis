"""Сроки хранения данных (BR-20). Один источник для чистки и для выгрузки метрик.

Чистка (analytics/tasks.py) удаляет строки по этим срокам, метрики (analytics/metrics.py)
помечают retention_expired, если период начинается раньше, чем хранятся данные для расчёта.
Правка срока здесь меняет оба места сразу.
"""

from datetime import timedelta

DAY = timedelta(days=1)
# item_events, llm_calls, архивные пункты и участники (год после архивации)
YEAR = timedelta(days=365)
# analytics_events
ANALYTICS_TTL = timedelta(days=730)
# ссылки подтверждения (после истечения, с запасом)
LINK_GRACE = timedelta(days=30)
# тексты уведомлений
PAYLOAD_TTL = timedelta(days=90)
# журнал событий панели встречи
MEETING_EVENTS_TTL = timedelta(days=30)

# Метрики на журнале item_events (№4, №5, №9, №10): период не старше 364 суток от сегодня (UTC).
JOURNAL_LOOKBACK = YEAR - DAY
# Метрики на analytics_events (№2, №3, №6, №7, №8): период не старше 729 суток от сегодня (UTC).
EVENTS_LOOKBACK = ANALYTICS_TTL - DAY
