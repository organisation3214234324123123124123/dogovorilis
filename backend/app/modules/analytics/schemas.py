from datetime import date

from pydantic import BaseModel, Field, model_validator


class EventsExportQuery(BaseModel):
    date_from: date | None = Field(
        None, alias="from", description="С какой даты (UTC), включительно"
    )
    date_to: date | None = Field(None, alias="to", description="По какую дату (UTC), включительно")


class MetricsExportQuery(BaseModel):
    period_from: date = Field(
        alias="from", description="Первая дата периода, включительно (ГГГГ-ММ-ДД)"
    )
    period_to: date = Field(
        alias="to", description="Последняя дата периода, включительно (ГГГГ-ММ-ДД)"
    )

    @model_validator(mode="after")
    def check_order(self) -> "MetricsExportQuery":
        if self.period_from > self.period_to:
            raise ValueError("from должен быть не позже to")
        return self
