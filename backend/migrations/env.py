from logging.config import fileConfig
from alembic import context
from sqlalchemy import engine_from_config, pool
from app import app, db

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = db.metadata

def get_url():
    return app.config["SQLALCHEMY_DATABASE_URI"]

def run_migrations_offline():
    context.configure(url=get_url(), target_metadata=target_metadata,
        literal_binds=True, dialect_opts={"paramstyle": "named"},
        compare_type=True)
    with context.begin_transaction():
        context.run_migrations()

def run_migrations_online():
    connectable = db.engine
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata,
            compare_type=True)
        with context.begin_transaction():
            context.run_migrations()

if context.is_offline_mode():
    run_migrations_offline()
else:
    with app.app_context():
        run_migrations_online()
