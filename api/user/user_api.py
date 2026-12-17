from autodiscovery_jobs.credits.base import Balance, CreditsAccountError
from flask import Blueprint, current_app, jsonify, request
from utils.auth import get_auth_provider, requires_auth
from utils.auth.credentials import parse_caller_credentials
from utils.credits_backend import (
    asta_credits_start_date,
    backend_is_explicit,
    get_credits_backend,
)

from .models import UserCreditsModel

# Import autodiscovery_jobs when available
try:
    from autodiscovery_jobs import JobConfig, JobManager

    JOBS_AVAILABLE = True
except ImportError:
    JOBS_AVAILABLE = False


def create() -> Blueprint:
    """This function is called by Skiff to create your application's API. You can
    code to initialize things at startup here.
    """
    api = Blueprint("user_api", __name__)

    def get_job_manager() -> JobManager:
        """Get a configured JobManager instance."""
        if not JOBS_AVAILABLE:
            raise RuntimeError("autodiscovery_jobs package not available")

        # Get config from environment or use defaults
        config = JobConfig.from_env()
        return JobManager(config)

    # This tells the machinery that powers Skiff (Kubernetes) that your application
    # is ready to receive traffic. Returning a non 200 response code will prevent the
    # application from receiving live requests.
    @api.route("/")
    def index() -> tuple[str, int]:  # pyright: ignore reportUnusedFunction
        return "", 204

    # API endpoint - returns user info if authenticated (no special permission required)
    @api.route("/me")
    @requires_auth()
    def api_user():  # pyright: ignore reportUnusedFunction
        # Delegate to the active auth provider. For Auth0 this fetches the full
        # profile from /userinfo; other providers derive it from the session.
        try:
            provider = get_auth_provider()
            profile = provider.user_profile(request, request.auth_user)
            return jsonify({"user": profile})
        except Exception as e:
            current_app.logger.error(f"Failed to fetch user info: {str(e)}")
            return jsonify({"error": f"Failed to fetch user info: {str(e)}"}), 500

    @api.route("/me/credits", methods=["GET"])
    @requires_auth()
    def get_viewer_credits():
        """Get the number of credits for the authenticated user.

        ``credits`` is ``null`` when credit tracking is disabled. When the backend
        cannot identify the user, ``credits.account_error`` says why and the
        balance reads as zero. ``account_id`` and ``live_updates_url`` let the UI
        subscribe to balance changes when the backend pushes them.
        """
        user_id = request.user.get("sub")
        backend = get_credits_backend()
        if backend.name == "none":
            return jsonify({"credits": None}), 200

        account_error = None
        try:
            job_manager = get_job_manager()
            auth_token, account_id = parse_caller_credentials(request)
            user_credits = backend.balance(
                userid=user_id,
                auth_token=auth_token,
                config=job_manager.config,
                account_id=account_id,
            )
            if user_credits is None:
                return jsonify({"credits": None}), 200
        except CreditsAccountError as e:
            current_app.logger.warning(f"Credits backend could not identify {user_id}: {e}")
            user_credits = Balance(granted=0, consumed=0, pending=0, available=0)
            account_error = e.user_message
        except Exception as e:
            current_app.logger.error(f"Failed to fetch credits for user {user_id}: {str(e)}")
            return jsonify({"error": f"Failed to fetch credits: {str(e)}"}), 500

        credits = UserCreditsModel(
            granted=user_credits.granted,
            consumed=user_credits.consumed,
            pending=user_credits.pending,
            available=user_credits.available,
            account_id=user_credits.account_id,
            account_error=account_error,
            backend=backend.name,
            backend_explicit=backend_is_explicit(),
            asta_credits_start_date=asta_credits_start_date(),
            experiments_per_credit=backend.experiments_per_credit,
            more_credits_url=backend.more_credits_url,
            live_updates_url=backend.live_updates_url,
        )
        return jsonify({"credits": credits.model_dump()}), 200

    @api.route("/me/datalib", methods=["GET"])
    @requires_auth()
    def get_viewer_datalib():
        """List the data-library directories the authenticated user can select.

        These are the top-level directories that a run can mount read-only
        instead of uploading a dataset: the global library's (``datalib/``,
        ``scope: "global"``) first, then the user's own
        (``users/<uid>/datalib/``, ``scope: "user"``). Each carries the contents
        of its ``README.md`` (truncated) as its description, or ``null``, and a
        tally of its files by extension (``file_types``: ``[{"ext", "count"}]``,
        most common first; ``ext`` is ``""`` for none), over at most a capped
        number of files
        (``file_count_capped`` when there are more).
        """
        user_id = request.user.get("sub")

        try:
            job_manager = get_job_manager()
            dirs = job_manager.list_datalib_dirs(user_id)
            return jsonify(
                {
                    "dirs": [
                        {
                            "name": d.name,
                            "description": d.description,
                            "scope": d.scope,
                            # A list, not an object: jsonify sorts object keys,
                            # which would lose the most-common-first order.
                            "file_types": [
                                {"ext": ext, "count": n} for ext, n in d.file_types.items()
                            ],
                            "file_count": d.file_count,
                            "file_count_capped": d.file_count_capped,
                        }
                        for d in dirs
                    ]
                }
            ), 200
        except Exception as e:
            current_app.logger.error(f"Failed to list data library for user {user_id}: {str(e)}")
            return jsonify({"error": f"Failed to list data library: {str(e)}"}), 500

    return api
