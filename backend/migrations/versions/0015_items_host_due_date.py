"""Исходный срок пункта host_due_date: база границы BR-6 (60 дней) для переносов исполнителя (Б-6).

Бэкфилл приближённый: точный исходный срок для пунктов, уже перенесённых исполнителем, есть в
журнале только как data.due_from. Боевых данных пока нет, восстановление не требуется.

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("items", sa.Column("host_due_date", sa.Date(), nullable=True))
    op.execute("UPDATE items SET host_due_date = due_date WHERE status <> 'draft'")


def downgrade() -> None:
    op.drop_column("items", "host_due_date")
