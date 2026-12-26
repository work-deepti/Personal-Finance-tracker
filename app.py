"""Vercel application adapter for the desktop tracker's routes and business logic."""
import contextvars
import json
import os
import secrets
import urllib.error
import urllib.request

from flask import Flask, Response, jsonify, redirect, request, send_from_directory

import tracker

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 4_200_000
COOKIE = "__Host-investment-session"
SESSION_SECONDS = 12 * 60 * 60
store = contextvars.ContextVar("portfolio_store")
fields = {tracker.DB: "holdings", tracker.SNAP: "history", tracker.CACHE2Y: "chart_cache"}
tracker.MAX_FILE = 3 * 1024 * 1024


# These two identify the project and are meant to be public. They give no access by themselves: the database
# only answers the functions in schema.sql, for a signed-in session.
SUPABASE_URL = os.environ.get("SUPABASE_URL") or "https://nqlyfhnsuhthbsjnlwde.supabase.co"
SUPABASE_KEY = os.environ.get("SUPABASE_PUBLISHABLE_KEY") or "sb_publishable_XKMOYwhRD9KhSEPwZvf5gA_fOJHljuQ"


class StorageError(Exception):
    pass


def supabase(path, body, access_token=None):
    headers = {"apikey": SUPABASE_KEY, "Content-Type": "application/json"}
    if access_token:
        headers["Authorization"] = "Bearer " + access_token
    call = urllib.request.Request(SUPABASE_URL.rstrip("/") + path, data=json.dumps(body).encode(),
                                  headers=headers, method="POST")
    with urllib.request.urlopen(call, timeout=8) as response:
        return json.loads(response.read() or b"null")


def rpc(name, access_token=None, **arguments):
    try:
        return supabase("/rest/v1/rpc/" + name, arguments, access_token)
    except (OSError, ValueError) as error:
        raise StorageError(f"{name}: {error}") from error


def load_portfolio():
    """The signed-in account's data, or None."""
    token = request.cookies.get(COOKIE, "")
    if not 40 <= len(token) <= 100:
        return None
    return rpc("tracker_load", token=token)


class Portfolio:
    """One request's view of the data. Changes are kept until the request succeeds, then saved together."""
    def __init__(self, data):
        self.data = data
        self.changes = {}

    def save(self):
        return not self.changes or rpc("tracker_save", token=request.cookies[COOKIE],
                                       version=self.data["version"], changes=self.changes)


def read(path, default):
    return store.get().data.get(fields[path], default)


def write(path, data, indent=None):
    portfolio = store.get()
    portfolio.data[fields[path]] = portfolio.changes[fields[path]] = data


tracker.read = read
tracker.write = write


class WebHandler(tracker.Handler):
    def __init__(self, path):
        self.path = path

    def allowed(self, write):
        # The Flask dispatcher authenticates and checks write origins.
        return True

    def mutate(self, operation):
        try:
            operation()
        except OverflowError as error:
            self.send(413, {"error": str(error)})
        except (ValueError, KeyError) as error:
            self.send(400, {"error": str(error)})

    def body(self):
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object")
        return value

    def send(self, code, body, ctype="application/json", filename=None):
        self.response = (Response(body, status=code, content_type=ctype)
                         if isinstance(body, bytes) else (jsonify(body), code))
        if filename:
            self.response.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
        return self.response


def same_origin():
    expected = os.environ.get("APP_ORIGIN", "").strip().rstrip("/") or "https://" + request.host
    return request.headers.get("Origin") == expected


@app.after_request
def response_headers(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.errorhandler(413)
def too_large(_):
    return jsonify(error="Request is too large. Import files must be 3 MB or smaller."), 413


@app.errorhandler(StorageError)
def storage_error(error):
    app.logger.error("Portfolio storage failed: %s", error)
    return jsonify(error="Portfolio storage is temporarily unavailable. Try again in a minute."), 503


@app.get("/signin")
def signin_page():
    return send_from_directory(tracker.HERE, "signin.html")


def verify_password(email, password):
    """Supabase checks the password and returns a short-lived access token."""
    return supabase("/auth/v1/token?grant_type=password", {"email": email, "password": password})["access_token"]


@app.post("/signin")
def signin():
    if not same_origin() or not request.is_json:
        return jsonify(error="Sign in from the tracker page."), 403
    data = request.get_json(silent=True)
    email = data.get("email", "") if isinstance(data, dict) else ""
    password = data.get("password", "") if isinstance(data, dict) else ""
    if not isinstance(email, str) or not isinstance(password, str) or not (0 < len(email) <= 254 and 0 < len(password) <= 1024):
        return jsonify(error="Enter your email address and password."), 400
    try:
        access_token = verify_password(email.strip(), password)
    except urllib.error.HTTPError as error:
        if error.code == 429:
            return jsonify(error="Too many sign-in attempts. Try again later."), 429
        if error.code in (400, 401, 403):
            return jsonify(error="Sign-in failed. Check your email and password."), 401
        return jsonify(error="Sign-in is temporarily unavailable."), 503
    except (OSError, ValueError, KeyError):
        return jsonify(error="Sign-in is temporarily unavailable."), 503
    token = secrets.token_urlsafe(32)
    previous = request.cookies.get(COOKIE)
    if previous:
        rpc("tracker_sign_out", token=previous)
    rpc("tracker_sign_in", access_token, token=token)
    response = jsonify(ok=True)
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        secure=True, samesite="Lax", path="/")
    return response


@app.post("/signout")
def signout():
    if not same_origin():
        return jsonify(error="Sign out from the tracker page."), 403
    token = request.cookies.get(COOKIE)
    if token:
        rpc("tracker_sign_out", token=token)
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="Lax")
    return response


@app.get("/")
def index():
    if load_portfolio() is None:
        return redirect("/signin")
    return send_from_directory(tracker.HERE, "index.html")


@app.get("/portfolio.js")
@app.get("/favicon.ico")
def assets():
    filename = "portfolio.js" if request.path == "/portfolio.js" else "tracker.ico"
    return send_from_directory(tracker.HERE, filename)


@app.route("/api/<path:route>", methods=["GET", "POST", "PUT", "DELETE"])
def api(route):
    method = "GET" if request.method == "HEAD" else request.method
    editing = method != "GET"
    if editing and (not same_origin() or not request.is_json):
        return jsonify(error="Request must come from the tracker page."), 403
    path = request.path
    if request.query_string:
        path += "?" + request.query_string.decode("latin-1")
    for _ in range(4):
        data = load_portfolio()
        if data is None:
            return jsonify(error="Sign in to continue."), 401
        if route == "quit":
            return jsonify(error="Use Sign out to leave the online tracker."), 404
        handler, portfolio = WebHandler(path), Portfolio(data)
        context = store.set(portfolio)
        try:
            getattr(handler, "do_" + method)()
        finally:
            store.reset(context)
        response = app.make_response(handler.response)
        if response.status_code >= 400:
            return response
        if not editing:              # reading only ever stores a chart cache, which may be skipped
            try:
                portfolio.save()
            except StorageError:
                pass
            return response
        if portfolio.save():
            return response
        # Another tab saved in between: run the request again on the new data.
    return jsonify(error="The portfolio is being changed elsewhere. Try again."), 409
