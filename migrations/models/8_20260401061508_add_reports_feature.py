from tortoise import BaseDBAsyncClient

RUN_IN_TRANSACTION = True


async def upgrade(db: BaseDBAsyncClient) -> str:
    return """
        CREATE TABLE IF NOT EXISTS "report" (
    "id" SERIAL NOT NULL PRIMARY KEY,
    "target_type" VARCHAR(4) NOT NULL,
    "reason" VARCHAR(50) NOT NULL,
    "detail" TEXT NOT NULL,
    "chat_snapshot" JSONB,
    "status" VARCHAR(9) NOT NULL DEFAULT 'open',
    "moderator_note" TEXT,
    "resolved_at" TIMESTAMPTZ,
    "created_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "updated_at" TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "map_id" INT REFERENCES "map" ("id") ON DELETE CASCADE,
    "reported_user_id" INT REFERENCES "user" ("id") ON DELETE CASCADE,
    "reporter_id" INT NOT NULL REFERENCES "user" ("id") ON DELETE CASCADE,
    "resolved_by_id" INT REFERENCES "user" ("id") ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS "idx_report_target__d372f9" ON "report" ("target_type");
CREATE INDEX IF NOT EXISTS "idx_report_reason_cb9ae0" ON "report" ("reason");
CREATE INDEX IF NOT EXISTS "idx_report_status_10c48e" ON "report" ("status");
CREATE INDEX IF NOT EXISTS "idx_report_created_65b803" ON "report" ("created_at");
CREATE INDEX IF NOT EXISTS "idx_report_reporte_26f79a" ON "report" ("reporter_id");
CREATE INDEX IF NOT EXISTS "idx_report_reporte_a47f79" ON "report" ("reporter_id", "status");
CREATE INDEX IF NOT EXISTS "idx_report_target__66c54d" ON "report" ("target_type", "status");
COMMENT ON COLUMN "report"."target_type" IS 'MAP: map\nUSER: user\nCHAT: chat';
COMMENT ON COLUMN "report"."status" IS 'OPEN: open\nREVIEWING: reviewing\nRESOLVED: resolved\nREJECTED: rejected';
        """


async def downgrade(db: BaseDBAsyncClient) -> str:
    return """
        DROP TABLE IF EXISTS "report";"""


MODELS_STATE = (
    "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"
    "Glgfz5UXPJFeTAOjv5tJEEWb++ZzT6//A04qzEo="
)
