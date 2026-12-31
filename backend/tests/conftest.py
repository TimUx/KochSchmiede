import os

# app.config requires these at import time; no test touches a real database.
os.environ.setdefault("DATABASE_URL", "sqlite://")
os.environ.setdefault("SECRET_KEY", "unit-test-secret-key-with-at-least-32-chars")
os.environ.setdefault("OLLAMA_AUTO_PULL", "false")
