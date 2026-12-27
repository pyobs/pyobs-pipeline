import logging

from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import Resolver404, resolve
from pyobs_auth.bearer import BearerError, authenticate_bearer
from pyobs_auth.settings import keycloak_configured

_logger = logging.getLogger(__name__)

# What a Keycloak access token may call: reading for the app, nothing that starts, stops or configures
# anything. By URL name, so the list does not depend on how the paths are written.
BEARER_ALLOWED_URL_NAMES = frozenset({"api_periods", "api_period", "api_period_log"})
API_PREFIX = "/api/"
# Public: tells a client whether this is a pipeline it can talk to, and how.
PUBLIC_API_PATH = "/api/app/"


def _json_error(message: str, status: int) -> JsonResponse:
    response = JsonResponse({"error": message}, status=status)
    if status == 401:
        response["WWW-Authenticate"] = "Bearer"
    return response


class BearerAuthMiddleware:
    """Keycloak access tokens in ``Authorization: Bearer`` for the app, instead of a session.

    Runs after AuthenticationMiddleware, before LoginRequiredMiddleware. A request with a bearer header
    is decided here and never falls back to the session or a login redirect: a refused token is a 401 or
    403 in JSON. Without the header nothing changes. The same as in pyobs-web-admin.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        scheme = request.headers.get("Authorization", "").split(" ", 1)[0].lower()
        if scheme != "bearer" or request.path_info == PUBLIC_API_PATH:
            return self.get_response(request)
        if not keycloak_configured():
            return _json_error("Token login is not configured", 401)

        try:
            result = authenticate_bearer(request.headers.get("Authorization"))
        except BearerError as e:
            _logger.warning("Bearer token refused (%s): %s", e.status, e)
            return _json_error(str(e), e.status)
        except Exception:
            # e.g. Keycloak not reachable and its keys not cached yet
            _logger.exception("Could not check a bearer token")
            return _json_error("Could not check the token, try again later", 503)
        if result is None:
            # a Bearer header that is not one of ours: still no session fallback
            return _json_error("Invalid token", 401)

        try:
            url_name = resolve(request.path_info).url_name
        except Resolver404:
            url_name = None
        if url_name not in BEARER_ALLOWED_URL_NAMES:
            return _json_error("Not available with a token", 403)

        request.user = result[0]
        request._bearer_authenticated = True
        return self.get_response(request)


class LoginRequiredMiddleware:
    """Two independent logins share this gate: the shared admin/password account (a plain
    session["authenticated"] flag - also, since reduction.views.login_view, a real
    django.contrib.auth login) and Keycloak (a real django.contrib.auth User, via request.user -
    AuthenticationMiddleware must run before this)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(request, "_bearer_authenticated", False) or request.path_info == PUBLIC_API_PATH:
            return self.get_response(request)
        authenticated = request.session.get("authenticated") or request.user.is_authenticated
        if not authenticated:
            exempt = request.path_info.startswith("/login/") or request.path_info.startswith(
                "/accounts/keycloak/"
            )
            if request.path_info.startswith(API_PREFIX):
                # a client that expects JSON can't do anything with the login page
                return _json_error("Login required", 401)
            if not exempt:
                return redirect(f"/login/?next={request.path_info}")
        return self.get_response(request)
