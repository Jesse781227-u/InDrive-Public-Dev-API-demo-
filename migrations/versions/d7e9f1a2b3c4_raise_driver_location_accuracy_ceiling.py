"""raise driver location accuracy acceptance ceiling

Revision ID: d7e9f1a2b3c4
Revises: c6e81a7b4d20
"""
from alembic import op


revision = "d7e9f1a2b3c4"
down_revision = "c6e81a7b4d20"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.drop_constraint("ck_ride_location_update_accuracy", type_="check")
        batch.create_check_constraint(
            "ck_ride_location_update_accuracy",
            "accuracy_meters > 0 AND accuracy_meters <= 500",
        )


def downgrade():
    with op.batch_alter_table("ride_location_updates") as batch:
        batch.drop_constraint("ck_ride_location_update_accuracy", type_="check")
        batch.create_check_constraint(
            "ck_ride_location_update_accuracy",
            "accuracy_meters > 0 AND accuracy_meters <= 100",
        )
