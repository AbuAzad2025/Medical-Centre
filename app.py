import os
import sys

# تعيين ترميز UTF-8
if sys.platform.startswith('win'):
    os.system('chcp 65001 > nul')

# Load .env before any config import (same as wsgi.py); without it
# `python app.py` refuses to start even though .env holds SECRET_KEY.
try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from app_factory import create_app, socketio

app = create_app(os.getenv('APP_ENV'))

if __name__ == '__main__':
    env = os.getenv('APP_ENV', 'development')
    host = '0.0.0.0' if env == 'production' else '127.0.0.1'
    port = int(os.getenv('PORT', '8080'))

    socketio.run(app, debug=(env != 'production'), host=host, port=port, use_reloader=False)
