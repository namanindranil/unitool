"""Business rules. Services know nothing about HTTP requests: routers, workers and command-line tools all call them.
They raise ServiceError subclasses (or FastAPI's HTTPException for now) with user-facing messages."""
