"""Settings loader selecting development or production configuration via DJANGO_ENV."""
import os

env_name = os.environ.get('DJANGO_ENV', 'development').strip().lower()
if env_name == 'production':
    from .production import *  # noqa: F401,F403
else:
    from .development import *  # noqa: F401,F403
