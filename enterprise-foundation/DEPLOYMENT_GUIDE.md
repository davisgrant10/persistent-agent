# Deployment Guide
Dev only in Phase 1. Production deployment requires explicit approval.
```
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env   # fill in keys, then export them
pytest -q && python evals/run_evals.py
python run_api.py      # http://127.0.0.1:8000/docs
```
Privileged endpoints need header `x-admin-token` equal to `ENTERPRISE_ADMIN_TOKEN`. Upload eval dataset: `python evals/run_evals.py --upload`.
