-- Для тестов 8.1 и 8.2 нужны только эти таблицы. Создаём их в пустой схеме.
CREATE TABLE roles (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name varchar NOT NULL,
    level smallint NOT NULL
);

CREATE TABLE users (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    telegram_id bigint NOT NULL UNIQUE,
    username varchar NOT NULL,
    role_id uuid NOT NULL REFERENCES roles(id),
    banned_to timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE moderation_config (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_type varchar NOT NULL,
    required_approvals_count int NOT NULL CHECK (required_approvals_count > 0),
    priority int
);

CREATE TABLE moderation_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    config_id uuid NOT NULL REFERENCES moderation_config(id),
    entity_id uuid NOT NULL,
    entity_type varchar NOT NULL,
    status smallint NOT NULL CHECK (status IN (1, 2, 3, 4)),
    current_approvals int NOT NULL DEFAULT 0 CHECK (current_approvals >= 0)
);

CREATE TABLE moderation_actions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id uuid NOT NULL REFERENCES moderation_tasks(id),
    moderator_id uuid NOT NULL REFERENCES users(id),
    action smallint NOT NULL CHECK (action IN (1, 2, 3)),
    comment text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE action_logs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid REFERENCES users(id),
    action_type varchar NOT NULL,
    entity_type varchar,
    entity_id uuid,
    details jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX idx_moderation_actions_history
    ON moderation_actions (moderator_id, created_at DESC, id DESC);
CREATE INDEX idx_action_logs_latest_review
    ON action_logs (entity_type, entity_id, action_type, created_at DESC, id DESC);
