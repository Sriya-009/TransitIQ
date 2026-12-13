# Original SKDLS Transport AI source (preserved)

This folder preserves the original uploaded project's source modules and UI components, excluding `.git`, generated builds, logs, virtual environments, caches, and the original `.env` file (which could contain credentials).

Notable retained capabilities include:
- AI/LLM provider, logistics agent, and workflow engine (`backend/ai/`)
- GPS fleet, playback, ETA, heatmap, geofence, inactivity and route-optimization endpoints (`backend/routes/gps.py`, `backend/app.py`)
- Razorpay payment creation/verification, refunds, wallet and analytics (`backend/routes/payments.py`, `backend/services/`)
- Celery/Redis task and workflow modules (`backend/celery_app.py`, `backend/tasks.py`)
- Original React booking, tracking, chat, admin and authentication components (`frontend/src/`)
- Deployment and operations docs (`deployment/`, `AWS_DEPLOYMENT.md`, `deployment.md`)

**Integration status:** this is a source-preservation area, not a second active backend. TransitIQ's active API is in `../backend/`. Legacy modules have not been mounted into the active Flask app because they rely on the original MySQL schema, configuration, and route contracts. Integrate them one capability at a time with migrations and API tests before enabling them.
