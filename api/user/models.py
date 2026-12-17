from pydantic import BaseModel


class UserCreditsModel(BaseModel):
    """Balance, pricing, and account details returned by the viewer credits API."""

    granted: int
    consumed: int
    pending: int
    available: int
    account_id: str | None
    account_error: str | None
    backend: str
    # True when CREDITS_BACKEND chose the backend; false when CREDITS_ENABLED did.
    backend_explicit: bool
    # YYYY-MM-DD the deployment starts using Asta credits, from ASTA_CREDITS_START_DATE.
    asta_credits_start_date: str | None
    experiments_per_credit: int
    more_credits_url: str | None
    live_updates_url: str | None
