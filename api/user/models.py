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
    experiments_per_credit: int
    more_credits_url: str | None
    live_updates_url: str | None
