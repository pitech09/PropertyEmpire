"""Project-level HTTP error responses.

These handlers deliberately use a standalone template instead of ``base.html``.
Error pages must remain renderable when a normal view, context processor, or
database-backed layout is the thing that failed.
"""

import logging

from django.http import HttpResponse, JsonResponse
from django.template.loader import get_template


logger = logging.getLogger(__name__)


ERROR_COPY = {
    400: {
        "key": "bad_request",
        "title": "We could not process that request",
        "message": "The request was incomplete or invalid. Please check the details and try again.",
        "action": "Return home",
    },
    403: {
        "key": "forbidden",
        "title": "You do not have access to this page",
        "message": "Your account is not allowed to perform this action or view this resource.",
        "action": "Go to your dashboard",
    },
    404: {
        "key": "not_found",
        "title": "We could not find that page",
        "message": "The link may be outdated, or the page may have moved.",
        "action": "Return home",
    },
    500: {
        "key": "server_error",
        "title": "Something went wrong on our side",
        "message": "The issue has been logged. Please try again in a moment.",
        "action": "Return home",
    },
}


def _is_api_request(request):
    accept = request.headers.get("Accept", "")
    return request.path_info.startswith("/api/") or "application/json" in accept


def _error_response(request, status_code, exception=None, message=None):
    copy = ERROR_COPY[status_code]

    if status_code >= 500:
        logger.error(
            "Unhandled HTTP %s for %s",
            status_code,
            request.get_full_path(),
            exc_info=exception if isinstance(exception, BaseException) else None,
        )

    if _is_api_request(request):
        return JsonResponse(
            {
                "error": {
                    "code": copy["key"],
                    "message": message or copy["message"],
                    "status": status_code,
                }
            },
            status=status_code,
        )

    context = {
        "status_code": status_code,
        "error_code": copy["key"],
        "error_title": copy["title"],
        "error_message": message or copy["message"],
        "error_action": copy["action"],
    }
    if status_code == 403:
        user = getattr(request, "user", None)
        context["error_action_url_name"] = "dashboard" if getattr(user, "is_authenticated", False) else "login"
    else:
        context["error_action_url_name"] = "landing"
    # Do not pass the request to the template renderer. That would execute
    # project context processors, which may be part of the failure itself.
    html = get_template("errors/error.html").render(context)
    return HttpResponse(html, status=status_code)


def bad_request(request, exception=None):
    return _error_response(request, 400, exception)


def permission_denied(request, exception=None):
    return _error_response(request, 403, exception)


def page_not_found(request, exception=None):
    return _error_response(request, 404, exception)


def server_error(request):
    return _error_response(request, 500)


def csrf_failure(request, reason=""):
    """Keep CSRF failures consistent with the rest of the browser UI."""
    return _error_response(
        request,
        403,
        message="Your form session expired or the security check failed. Please go back and submit it again.",
    )
