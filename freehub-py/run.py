"""Run Freehub.

    python run.py                 # development server on http://localhost:3000
    python run.py --production    # waitress server (set SECRET_KEY, DATABASE_URL, SITE_URL)
"""
import os
import sys

from freehub import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "3000"))
    host = os.environ.get("HOST", "127.0.0.1")
    if "--production" in sys.argv:
        if app.config["SECRET_KEY"] == "dev-only-change-me":
            sys.exit("Set SECRET_KEY before running in production.")
        from waitress import serve
        serve(app, host=host, port=port, threads=8)
    else:
        app.run(host=host, port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
