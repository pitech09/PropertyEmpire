# Production deployment

## Required configuration

Set these environment variables in the hosting platform; do not commit a real
`.env` file:

- `DEBUG=false`
- `SECRET_KEY` to a long, randomly generated value
- `BASE_URL` to the public HTTPS URL, without a trailing slash
- `ALLOWED_HOSTS` to the public hostname(s), comma-separated
- `CSRF_TRUSTED_ORIGINS` to the full HTTPS origin(s), comma-separated
- `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, and `DB_PORT`
- `REDIS_URL` to the managed Redis connection URL
- `DEFAULT_FROM_EMAIL`, `EMAIL_HOST`, `EMAIL_PORT`, and SMTP credentials
- `USE_CLOUDINARY_STORAGE=true` plus all three Cloudinary credentials, or
  another persistent media-storage configuration

`DB_SSLMODE=require` is the default. Use a stricter provider-specific value when
the database provider supports it.

## Release steps

From the directory containing `manage.py`:

```bash
python manage.py check --deploy
python manage.py migrate --noinput
python manage.py collectstatic --noinput
gunicorn house.wsgi:application --bind 0.0.0.0:${PORT:-8000}
```

Run migrations as a one-off release job, not on every web-worker boot. Keep the
web process and any Celery worker/beat process separate. Configure a scheduler
for the tasks in `tennants.services.tasks` only after a production broker and
worker process are running.

## Verification boundaries

`check --deploy` verifies Django configuration and security checks. It does not
prove that the database, Redis, SMTP, Cloudinary, SMS, payment rails, or hosting
proxy are reachable. Verify those integrations with provider-safe smoke tests
after deployment, without logging credentials or payment data.
