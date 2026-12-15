"""Credits held for runs in an external service, and their settlement.

``base`` defines the backend interface the API selects from, ``asta`` the Asta
credits backend, and ``settlement`` the hold index and the scheduled sweep
(``scripts/settle_credits.py``). Backends that need only the API, such as the
legacy GCS-derived credits, stay in the API.
"""
