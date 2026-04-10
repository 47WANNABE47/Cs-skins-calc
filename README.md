# CS2 Trade-Up Analyzer

Trade-up calculator and price scanner for CS2.

## Railway Deploy

Hosted start command:

```bash
python deploy.py
```

Recommended Railway variables:

```text
CS_TRADEUP_DATA_DIR=/data/.cs_tradeup_data
CS_TRADEUP_CACHE_DIR=/data/.cs_tradeup_cache
CS_TRADEUP_METADATA_PATH=/data/skins_metadata.csv
CS_TRADEUP_AUTO_REFRESH_ENABLED=true
CS_TRADEUP_AUTO_REFRESH_TARGET_COVERAGE_PERCENT=90
```

Recommended build command:

```bash
pip install -r requirements.txt
```

If Railway keeps trying to run `Processing ./.` during build, switch the service to use the included `Dockerfile`. That bypasses Railway's automatic Python package build and uses the exact deployment steps in this repo.
