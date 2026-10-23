$env:DATABASE_URL = "sqlite+pysqlite:///./tmp/console_demo.db"
$env:REDIS_URL = "redis://localhost:6379/0"
$env:APP_ENVIRONMENT = "test"
$env:CREDENTIAL_PEPPER = "console-demo-pepper-value-000000"
$env:GUEST_TOKEN_ENCRYPTION_KEY = "Z3Vlc3QtdG9rZW4tZW5jcnlwdGlvbi1rZXktMzJieXQ="
$env:WEBHOOK_SECRET_ENCRYPTION_KEY = "d2ViaG9vay1zZWNyZXQtZW5jcnlwdGlvbi1rZXktMzJi"
$env:METRICS_TOKEN = "console-demo-metrics"
$env:FLASK_APP = "rideops:create_app"
python -m flask --app rideops:create_app db-upgrade
python -m flask --app rideops:create_app create-demo
python -m flask --app rideops:create_app run --port 5055
